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

Le parcours et les empreintes sont faits par le cœur natif `classeur_core` (Rust, dossier
`core/`) : un seul passage en parallèle, et l'empreinte d'un fichier qui n'a pas bougé depuis le
dernier passage (même taille, mêmes dates, même inode) est reprise sans relire le fichier.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import multiprocessing
import os
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import classeur_core

from classeur import extract as extract_mod
from classeur.extract import Extraction, extract
from classeur.filetypes import Kind, detect, extension_mismatch
from classeur.safety import state_dir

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
# L'état d'un fichier à son dernier passage, gardé dans l'index à côté de son empreinte
STAMP_COLUMNS = ("mtime_ns", "ctime_ns", "inode", "dev")
# (taille, mtime_ns, ctime_ns, inode, appareil, sha256), comme `classeur_core.stat_and_hash`
Stamped = tuple[int, int, int, int, int, str]
# L'index retient avec quelle règle les contenus ont été flairés (identifiants) : avec la même, un
# fichier analysé qui n'a pas changé n'est pas rouvert par le parcours
SECRET_RULES_KEY = "secret_content_rules"
# Un état plus récent que ça au début du passage n'est pas retenu : sur un disque aux dates
# grossières (FAT : 2 s), une modification dans la même seconde garderait le même état
RACY_WINDOW_NS = 2_000_000_000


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
        self.db.execute("create table if not exists meta (key text primary key, value text)")
        present = {row["name"] for row in self.db.execute("pragma table_info(files)")}
        for column in STAMP_COLUMNS:  # index d'une version précédente : colonnes ajoutées, vides
            if column not in present:
                self.db.execute(f"alter table files add column {column} integer")

    def rows(self) -> list[sqlite3.Row]:
        return self.db.execute("select * from files").fetchall()

    def meta(self, key: str) -> str | None:
        row = self.db.execute("select value from meta where key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("insert or replace into meta (key, value) values (?, ?)", (key, value))

    def upsert(self, record: Record, stamped: Stamped | None = None) -> None:
        mtime_ns, ctime_ns, inode, dev = stamped[1:5] if stamped else (None, None, None, None)
        self.db.execute(
            "insert or replace into files (path, sha256, size, kind, ext_mismatch, extraction, fiche,"
            " fiche_backend, mtime_ns, ctime_ns, inode, dev) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.path,
                record.sha256,
                record.size,
                record.kind,
                int(record.ext_mismatch),
                json.dumps(record.extraction, ensure_ascii=False),
                json.dumps(record.fiche, ensure_ascii=False) if record.fiche else None,
                record.fiche_backend,
                mtime_ns,
                ctime_ns,
                inode,
                dev,
            ),
        )

    def forget(self, paths: Iterable[str]) -> None:
        """Oublie les chemins qui n'existent plus."""
        self.db.executemany("delete from files where path = ?", ((path,) for path in paths))

    def records(self) -> list[Record]:
        rows = self.db.execute("select * from files order by path").fetchall()
        return [_record(row) for row in rows]

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()


def walk(
    root: Path, known: list[tuple[int, int, int, int, int]] | None = None
) -> tuple[list[Path], list[Path]]:
    """(fichiers à analyser, éléments ignorés et laissés en place), dans l'ordre du dossier.

    *known* : l'état (taille, mtime_ns, ctime_ns, inode, appareil) de fichiers déjà analysés avec
    la règle actuelle ; ceux qui n'ont pas changé ne sont pas rouverts pour y flairer des identifiants.
    """
    files, ignored, _ = classeur_core.walk(root, known)
    return files, ignored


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
    rows = index.rows()
    by_path = {row["path"]: row for row in rows}
    trusted = index.meta(SECRET_RULES_KEY) == classeur_core.SECRET_CONTENT_RULES
    known = [stamped[:5] for row in rows if (stamped := _stamp(row))] if trusted else None
    started = time.time_ns()
    files, ignored, sniffed = classeur_core.walk(root, known)
    relatives = _relatives(files, root)
    known_states = {path: state for path, row in by_path.items() if (state := _stamp(row))}
    stamps = classeur_core.stat_and_hash(files, hints(relatives, sniffed, known_states))
    kept = [_kept(before, now, started) for before, now in zip(sniffed, stamps, strict=True)]

    slots, unread, changed = _reuse(relatives, stamps, kept, rows)
    paths = [files[i] for _, i in unread]
    for n, read in _read_all(paths, root, progress):
        slot, i = unread[n]
        slots[slot] = Record(
            path=relatives[i],
            sha256=stamps[i][5],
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
                changed.add(record.path)

    stamp_of = dict(zip(relatives, kept, strict=True))
    for record in records:
        if record.path in changed:  # un dossier intact ne réécrit rien
            index.upsert(record, stamp_of[record.path])
    index.forget(by_path.keys() - {record.path for record in records})
    # chaque fichier de l'index vient d'être flairé, ou l'a été avec cette règle sans changer depuis
    index.set_meta(SECRET_RULES_KEY, classeur_core.SECRET_CONTENT_RULES)
    index.close()
    return records, ignored


def _relatives(files: list[Path], root: Path) -> list[str]:
    """Les chemins de *files* relatifs à *root*, avec des « / » même sous Windows (« sous/f.pdf »).

    Par tranche de texte : `Path.relative_to` coûte 30 µs par fichier, 0,3 s pour 10 000.
    """
    prefix = os.path.join(str(root), "")
    relatives = []
    for path in files:
        text = str(path)
        relatives.append(text[len(prefix) :] if text.startswith(prefix) else str(path.relative_to(root)))
    return relatives if os.sep == "/" else [relative.replace(os.sep, "/") for relative in relatives]


def hints(
    relatives: list[str], sniffed: list[tuple[int, int, int, int, int] | None], known: Mapping[str, Stamped]
) -> list[Stamped | None]:
    """L'état connu de chaque fichier, que `stat_and_hash` reprend s'il est encore exact : celui de
    son chemin, sinon celui du même inode sur le même disque. Un dossier renommé ou déplacé ne touche
    pas ses fichiers : leur empreinte se reprend sans les relire.

    *sniffed* : l'état que le parcours a pris de chaque fichier. Jamais d'inode 0 (Windows, ou
    système de fichiers sans inode) : il ne désigne aucun fichier en particulier.
    """
    by_inode = {(state[4], state[3]): state for state in known.values() if state[3] != 0}
    found: list[Stamped | None] = []
    for relative, now in zip(relatives, sniffed, strict=True):
        state = known.get(relative)
        if now is not None and now[3] != 0 and (state is None or tuple(state[:5]) != tuple(now)):
            state = by_inode.get((now[4], now[3]), state)
        found.append(state)
    return found


def _kept(sniffed: tuple[int, int, int, int, int] | None, hashed: Stamped, started: int) -> Stamped | None:
    """L'état à retenir dans l'index : celui que le parcours a pris avant de flairer le fichier,
    s'il n'a pas bougé jusqu'à l'empreinte et n'est pas trop récent ; sinon rien, et le fichier
    sera relu et flairé au prochain passage."""
    if sniffed is None or tuple(hashed[:5]) != tuple(sniffed):
        return None  # changé pendant le passage
    if max(hashed[1], hashed[2]) >= started - RACY_WINDOW_NS:
        return None
    return hashed


def _reuse(
    relatives: list[str], stamps: list[Stamped], kept: list[Stamped | None], rows: list[sqlite3.Row]
) -> tuple[list[Record | None], list[tuple[int, int]], set[str]]:
    """Reprend de l'index ce qui est déjà lu : (enregistrements à leur place, None pour ceux à lire ;
    (place, rang dans *relatives*) de ceux à lire ; chemins à réécrire dans l'index). *kept* : les
    états à retenir (`_kept`)."""
    by_path = {row["path"]: row for row in rows}
    by_sha: dict[str, sqlite3.Row] = {}
    for row in rows:
        if row["extraction"] is not None:
            by_sha.setdefault(row["sha256"], row)
    slots: list[Record | None] = []
    unread: list[tuple[int, int]] = []
    changed: set[str] = set()
    for i, (relative, stamped) in enumerate(zip(relatives, stamps, strict=True)):
        reused = _known(relative, stamped[5], by_path, by_sha)
        if reused is None:
            unread.append((len(slots), i))
            changed.add(relative)
        elif reused.path != relative or _stamp(by_path.get(relative)) != kept[i]:
            changed.add(relative)  # déplacé, ou même contenu sous un autre état
        if reused is not None:
            reused.path = relative
        slots.append(reused)
    return slots, unread, changed


def _known(
    relative: str, sha: str, by_path: dict[str, sqlite3.Row], by_sha: dict[str, sqlite3.Row]
) -> Record | None:
    """L'enregistrement d'un contenu déjà lu, à jour : à ce chemin d'abord, sinon ailleurs (fichier
    déplacé, renommé ou en double). Son chemin est celui de la ligne d'origine."""
    here = by_path.get(relative)
    for row in (here if here is not None and here["sha256"] == sha else None, by_sha.get(sha)):
        if row is not None and row["extraction"] is not None:
            record = _record(row)
            if record.extraction.get("version") == extract_mod.EXTRACTOR_VERSION:
                return record
    return None


def _stamp(row: sqlite3.Row | None) -> Stamped | None:
    """Ce que l'index sait de l'état d'un fichier : rien pour un fichier nouveau ou un index d'avant."""
    if row is None or row["mtime_ns"] is None:
        return None
    return (row["size"], row["mtime_ns"], row["ctime_ns"], row["inode"], row["dev"], row["sha256"])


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


def read_with_workers(paths: list[Path], workers: int) -> int:
    """Lit *paths* dans *workers* processus à part, comme une grosse analyse ; rend le nombre de
    fichiers lus. Sert à vérifier que l'appli empaquetée sait lancer ses lecteurs (app/selfcheck.py)."""
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        return sum(1 for _ in pool.map(_read, paths))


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
