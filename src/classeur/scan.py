"""Parcours du bac à sable et index SQLite incrémental.

Chaque fichier est identifié par son empreinte SHA-256 : un fichier déjà lu, même
déplacé ou renommé depuis, n'est ni relu ni réanalysé. L'index vit dans
`<bac à sable>/.classeur/index.db`.

Sont ignorés et laissés en place : les fichiers et dossiers cachés, les liens
symboliques, les fichiers d'identifiants, et les dossiers à traiter comme un tout
(paquets macOS `.app`, bibliothèques Photos et Lightroom, et toute arborescence qui
contient du code, à n'importe quelle profondeur : la déplacer en morceaux casserait
ses chemins relatifs). Un script en vrac qui cite un fichier voisin reste aussi en
place, avec ce voisin.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import multiprocessing
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from classeur import extract as extract_mod
from classeur.extract import Extraction, extract
from classeur.filetypes import CODE_EXTENSIONS, Kind, detect, extension_mismatch
from classeur.safety import MARKER, STATE_DIR, looks_secret, state_dir

ATOMIC_DIR_SUFFIXES = (".app", ".photoslibrary", ".lrdata", ".fcpbundle", ".logicx", ".xcodeproj")
ATOMIC_DIR_NAMES = {"node_modules", "__pycache__", "venv", ".venv"}
# Fichiers qui signent un projet de code, même sans un seul fichier source à côté
ATOMIC_DIR_MARKERS = (
    ".git", "package.json", "pyproject.toml", "setup.py", "requirements.txt", "Pipfile",
    "environment.yml", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "Gemfile",
    "composer.json", "Makefile", "CMakeLists.txt", "Dockerfile", "tsconfig.json",
    "Package.swift", "pubspec.yaml",
)  # fmt: skip
ATOMIC_FILE_SUFFIXES = (".lrcat",)
SCRIPT_HEAD_BYTES = 64 * 1024  # assez pour voir les imports et les fichiers qu'un script ouvre
# Fichiers qui pointent vers leurs voisins par des chemins relatifs : scripts et pages web
LINKING_EXTENSIONS = (*CODE_EXTENSIONS, ".html", ".htm")
# Le dossier qu'un navigateur crée à côté d'une page enregistrée (« page.html » + « page_files »)
SAVED_PAGE_SUFFIXES = ("_files", "-Dateien", "_fichiers")
# Lecture en parallèle, dans des processus (chacun son pdfium et son OCR : Vision ne va pas plus
# vite avec des fils, mais 4,5 fois plus vite avec 8 processus). Mesures sur Mac M4 Max :
# - au-delà de 8 lecteurs, presque plus de gain ; un lecteur monte à 400 Mo avec Vision chargé,
#   d'où un lecteur pour deux cœurs au plus (4 sur un MacBook Air) ;
# - chaque lecteur paie le démarrage de son OCR (0,6 s pour Vision) : en dessous d'une centaine
#   de fichiers, un seul processus, déjà chaud, va aussi vite.
READERS_MAX = 8
PARALLEL_MIN_FILES = 96
FILES_PER_READER = 24
# Fichiers confiés d'avance à chaque lecteur : assez pour qu'il ne chôme pas, peu pour qu'en
# quittant l'appli on n'attende pas la lecture de toute la file (Python finit ce qui est confié).
QUEUED_PER_READER = 2


@dataclass
class Record:
    path: str  # relatif au bac à sable
    sha256: str
    size: int
    kind: str
    ext_mismatch: bool
    extraction: dict[str, Any]
    fiche: dict[str, Any] | None
    fiche_backend: str | None

    @property
    def name(self) -> str:
        return Path(self.path).name


class Index:
    def __init__(self, root: Path):
        self.root = root
        self.db = sqlite3.connect(state_dir(root) / "index.db")
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            """create table if not exists files (
                path text primary key,
                sha256 text not null,
                size integer,
                kind text,
                ext_mismatch integer,
                extraction text,
                fiche text,
                fiche_backend text
            )"""
        )
        self.db.execute("create index if not exists files_sha on files(sha256)")

    def by_sha(self, sha256: str) -> sqlite3.Row | None:
        return self.db.execute(
            "select * from files where sha256 = ? and extraction is not null limit 1", (sha256,)
        ).fetchone()

    def upsert(self, record: Record) -> None:
        self.db.execute(
            "insert or replace into files values (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.path,
                record.sha256,
                record.size,
                record.kind,
                int(record.ext_mismatch),
                json.dumps(record.extraction, ensure_ascii=False),
                json.dumps(record.fiche, ensure_ascii=False) if record.fiche else None,
                record.fiche_backend,
            ),
        )

    def keep_only(self, paths: set[str]) -> None:
        """Oublie les chemins qui n'existent plus."""
        for (path,) in self.db.execute("select path from files").fetchall():
            if path not in paths:
                self.db.execute("delete from files where path = ?", (path,))

    def records(self) -> list[Record]:
        rows = self.db.execute("select * from files order by path").fetchall()
        return [_record(row) for row in rows]

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()


def walk(root: Path) -> tuple[list[Path], list[Path]]:
    """(fichiers à analyser, éléments ignorés et laissés en place)."""
    files: list[Path] = []
    ignored: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirs: list[Path] = []
        for d in sorted(dirnames):
            path = here / d
            if d.startswith(".") or d == STATE_DIR:
                continue
            if path.is_symlink() or is_atomic_dir(path):
                ignored.append(path)
                continue
            dirs.append(path)
        candidates: list[Path] = []
        for name in sorted(filenames):
            path = here / name
            if name.startswith(".") or name == MARKER:
                continue
            if path.is_symlink() or name.endswith(ATOMIC_FILE_SUFFIXES) or looks_secret(path):
                ignored.append(path)  # laissé en place, jamais lu ni indexé
                continue
            candidates.append(path)
        tied = tied_to_scripts(candidates, dirs)
        ignored.extend(p for p in [*dirs, *candidates] if p in tied)
        dirnames[:] = [p.name for p in dirs if p not in tied]
        files.extend(p for p in candidates if p not in tied)
    return files, ignored


def tied_to_scripts(files: list[Path], dirs: list[Path] | None = None) -> set[Path]:
    """Les scripts qui citent un fichier ou un sous-dossier voisin, et ces voisins :
    ils restent ensemble, en place.

    `pd.read_csv("ventes.csv")`, `open("data/mesures.csv")`, `import outils`,
    `from './api'` : déplacer l'un sans l'autre casserait le script.
    """
    neighbours = [*files, *(dirs or [])]
    tied = _saved_pages(files, dirs or [])
    for script in (p for p in files if p.suffix.lower() in LINKING_EXTENSIONS):
        text = _script_head(script)
        used = {p for p in neighbours if p != script and _mentions(text, p)}
        if used or _climbs(text):  # « ../ » : il vise ce qui l'entoure, il ne bouge pas
            tied |= used | {script}
    return tied


def _saved_pages(files: list[Path], dirs: list[Path]) -> set[Path]:
    """« page.html » et son dossier « page_files », même si le lien est loin dans la page."""
    pages = {p.stem: p for p in files if p.suffix.lower() in (".html", ".htm")}
    tied: set[Path] = set()
    for d in dirs:
        stem = next((d.name.removesuffix(s) for s in SAVED_PAGE_SUFFIXES if d.name.endswith(s)), None)
        if stem in pages:
            tied |= {d, pages[stem]}
    return tied


def _script_head(script: Path) -> str:
    try:
        with open(script, "rb") as f:
            return f.read(SCRIPT_HEAD_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return ""


def _mentions(text: str, path: Path) -> bool:
    if path.is_dir():
        name = re.escape(path.name)
        # "data/x.csv", "./api", "../data", os.path.join("data", ...), import outils (paquet) ;
        # pas "~/Downloads/" ni "/home/x/data/", qui sont des chemins absolus
        pattern = rf"(['\"]|\./){name}(/|['\"])|^\s*(from|import)\s+{name}\b"
        return re.search(pattern, text, re.M) is not None
    if path.name in text:
        return True
    stem = re.escape(path.stem)
    suffix = path.suffix.lower()
    if suffix == ".py":
        return re.search(rf"^\s*(from|import)\s+{stem}\b", text, re.M) is not None
    if suffix in (".js", ".mjs", ".ts", ".tsx", ".jsx"):
        return re.search(rf"['\"]\./{stem}(\.\w+)?['\"]", text) is not None
    return False


def scan(
    root: Path,
    understand: Callable[[list[Record]], list[dict[str, Any]]] | None = None,
    backend_name: str | None = None,
    progress: Callable[[str], None] | None = None,
    force: bool = False,
) -> tuple[list[Record], list[Path]]:
    """Indexe le bac à sable *root* et rend (enregistrements, éléments ignorés).

    *understand* reçoit les enregistrements sans fiche (ou dont la fiche vient d'un
    autre backend, ou tous avec *force*) et rend leurs fiches, dans l'ordre.
    """
    index = Index(root)
    files, ignored = walk(root)
    slots: list[Record | None] = []
    unread: list[tuple[int, Path, str]] = []  # (place dans slots, chemin, empreinte)
    for path in files:
        relative = path.relative_to(root).as_posix()  # « sous/fichier.pdf », même sous Windows
        sha = _sha256(path)
        known = index.by_sha(sha)
        reused = _record(known) if known is not None else None
        if reused is not None and reused.extraction.get("version") == extract_mod.EXTRACTOR_VERSION:
            reused.path = relative
            slots.append(reused)
        else:
            unread.append((len(slots), path, sha))
            slots.append(None)

    paths = [path for _, path, _ in unread]
    for i, read in _read_all(paths, root, progress):
        slot, path, sha = unread[i]
        slots[slot] = Record(
            path=path.relative_to(root).as_posix(),
            sha256=sha,
            size=read.size,
            kind=read.kind,
            ext_mismatch=read.ext_mismatch,
            extraction=read.extraction.to_dict(),  # version de l'extracteur : celle de ce processus
            fiche=None,
            fiche_backend=None,
        )
    records = [record for record in slots if record is not None]

    if understand is not None:
        todo = [
            r for r in records if force or r.fiche is None or r.fiche_backend != backend_name
        ]
        if todo:
            for record, fiche in zip(todo, understand(todo), strict=True):
                record.fiche = fiche
                record.fiche_backend = backend_name

    for record in records:
        index.upsert(record)
    index.keep_only({r.path for r in records})
    index.close()
    return records, ignored


@dataclass(frozen=True)
class _Read:
    """Ce qu'un processus de lecture rend pour un fichier."""

    kind: str
    ext_mismatch: bool
    size: int
    extraction: Extraction


def _read(path: Path) -> _Read:
    kind = detect(path)
    extraction = extract(path, kind)
    return _Read(kind.value, extension_mismatch(path, kind), path.stat().st_size, extraction)


def _read_all(
    paths: list[Path], root: Path, progress: Callable[[str], None] | None
) -> Iterator[tuple[int, _Read]]:
    """Lit *paths* et rend (rang, lecture), dans l'ordre où les lectures finissent."""
    readers = _readers(len(paths))
    if readers <= 1:
        for i, path in enumerate(paths):
            if progress:
                progress(path.relative_to(root).as_posix())
            yield i, _read(path)
        return
    # « spawn » partout : un fork d'un processus qui a des fils (serveur, tâche) peut se bloquer
    context = multiprocessing.get_context("spawn")
    waiting = iter(enumerate(paths))
    queued: dict[Future[_Read], int] = {}
    with ProcessPoolExecutor(max_workers=readers, mp_context=context) as pool:
        while True:
            for i, path in itertools.islice(waiting, readers * QUEUED_PER_READER - len(queued)):
                queued[pool.submit(_read, path)] = i
            if not queued:
                return
            done, _ = wait(queued, return_when=FIRST_COMPLETED)
            for future in done:
                i = queued.pop(future)
                if progress:
                    progress(paths[i].relative_to(root).as_posix())
                yield i, future.result()


def _readers(count: int) -> int:
    if count < PARALLEL_MIN_FILES:
        return 1
    return max(1, min(READERS_MAX, (os.cpu_count() or 2) // 2, count // FILES_PER_READER))


def load_records(root: Path) -> list[Record]:
    index = Index(root)
    try:
        return index.records()
    finally:
        index.close()


def sha256_of(path: Path) -> str:
    return _sha256(path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_atomic_dir(path: Path) -> bool:
    """Vrai pour un dossier à garder entier : paquet macOS, bibliothèque, projet de code."""
    if path.name in ATOMIC_DIR_NAMES or path.name.endswith(ATOMIC_DIR_SUFFIXES):
        return True
    return is_code_tree(path)


def is_code_tree(path: Path) -> bool:
    """La racine d'une arborescence de code, à garder entière : un fichier de projet à sa
    racine, ou un script d'un sous-dossier qui cite un élément de cette racine
    (`data/mesures.csv`, `import outils`) ou y remonte (`../`).

    Un dossier qui contient seulement, plus bas, un projet ou des scripts autonomes n'en est
    pas une : le parcours y descend et ne fige que ce qui doit l'être.
    """
    try:
        children = [c for c in path.iterdir() if not c.name.startswith(".") or c.name == ".git"]
    except OSError:
        return True  # illisible : on n'y touche pas
    names = {c.name for c in children}
    if names & (set(ATOMIC_DIR_MARKERS) | ATOMIC_DIR_NAMES):
        return True
    for script, depth in _scripts_below(path):
        if depth == 0:
            continue  # ses liens avec ses voisins : gardés fichier par fichier (tied_to_scripts)
        text = _script_head(script)
        if _climbs(text) >= depth:
            return True
        if any(c != script and _mentions(text, c) for c in children):
            return True
    return False


def _scripts_below(path: Path) -> Iterator[tuple[Path, int]]:
    """Les scripts sous *path*, avec leur profondeur (0 : directement dans *path*)."""
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ATOMIC_DIR_NAMES]
        depth = len(here.relative_to(path).parts)
        for name in filenames:
            if name.lower().endswith(LINKING_EXTENSIONS):
                yield here / name, depth


def _climbs(text: str) -> int:
    """Le plus grand nombre de « ../ » enchaînés dans le script."""
    return max((len(m) // 3 for m in re.findall(r"(?:\.\./)+", text)), default=0)


def _record(row: sqlite3.Row) -> Record:
    return Record(
        path=row["path"],
        sha256=row["sha256"],
        size=row["size"],
        kind=row["kind"] or Kind.UNKNOWN.value,
        ext_mismatch=bool(row["ext_mismatch"]),
        extraction=json.loads(row["extraction"]) if row["extraction"] else {},
        fiche=json.loads(row["fiche"]) if row["fiche"] else None,
        fiche_backend=row["fiche_backend"],
    )
