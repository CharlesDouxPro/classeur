"""Plan de rangement, application et annulation.

Rien n'est déplacé sans plan : `build` calcule les déplacements et les enregistre
dans `.classeur/plan.json`, `apply` les exécute un par un en écrivant chaque
opération dans un journal (`.classeur/journal-<date>.jsonl`), et `undo` rejoue le
dernier journal à l'envers. `import_files` fait entrer dans le dossier les fichiers
d'un autre dossier du même disque (« Ajouter un dossier… »), avec le même journal.

Avant chaque déplacement, la source et la destination sont vérifiées (dans le bon
dossier, même SHA-256 que dans le plan, destination libre). Un déplacement est un
`os.rename` : jamais de copie puis suppression, jamais d'écrasement.

Le journal est écrit **avant** chaque étape, puis `fsync` : un arrêt brutal (appli
tuée, ordinateur éteint) laisse au pire une étape écrite mais pas faite, que
l'annulation ignore (elle regarde où sont vraiment les fichiers). Le journal finit
par « done » ; `unfinished` repère celui qui s'est arrêté en route.
"""

from __future__ import annotations

import json
import logging
import os
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from classeur.organize import Placement
from classeur.safety import (
    STATE_DIR,
    UnsafePathError,
    ensure_inside,
    require_app_sandbox,
    require_folder,
    require_sandbox,
    state_dir,
)
from classeur.scan import Record, sha256_of

JOURNAL_VERSION = 2  # depuis la 2 : une ligne « begin » en tête et « done » à la fin
OTHER_DISK = (
    "Ce dossier est sur un autre disque que ton classeur : copie d'abord ses fichiers sur ce disque, "
    "puis ajoute la copie."
)
OVERLAP = "Ce dossier est dans ton classeur (ou le contient) : choisis un dossier à côté."
SOURCE_CHANGED = (
    "Le dossier d'origine {source} n'est plus là ou n'est plus le même : "
    "rien n'a été remis en place. Remets-le à sa place, puis relance l'annulation."
)
UNFINISHED = (
    "Un rangement précédent s'est arrêté en route dans ce dossier : clique d'abord sur "
    "« Annuler le dernier rangement » pour tout remettre comme avant."
)
APPEARED = "{path} est apparu pendant le rangement : rien n'est écrasé, tout est remis comme avant."
PLACE_TAKEN = "sa place d'origine est prise"
GONE = "n'est plus là où classeur l'avait mis"

logger = logging.getLogger(__name__)


@dataclass
class Move:
    src: str
    dst: str
    sha256: str
    doc_type: str


@dataclass
class Plan:
    root: str
    created_at: str
    moves: list[Move]
    source: str = ""  # arrivants : leur dossier d'origine, auquel les `src` sont relatifs

    def save(self, root: Path) -> Path:
        path = state_dir(root) / "plan.json"
        data: dict[str, Any] = {"root": self.root, "created_at": self.created_at}
        if self.source:
            data["source"] = self.source
        data["moves"] = [asdict(m) for m in self.moves]
        temporary = path.with_suffix(".tmp")  # écrit d'un coup : jamais un plan à moitié écrit
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
        return path

    @classmethod
    def load(cls, root: Path) -> Plan:
        path = root / STATE_DIR / "plan.json"
        if not path.is_file():
            raise FileNotFoundError("Aucun plan : lance d'abord `classeur plan`.")
        data = json.loads(path.read_text(encoding="utf-8"))
        moves = [Move(**m) for m in data["moves"]]
        return cls(data["root"], data["created_at"], moves, str(data.get("source", "")))


@dataclass
class ApplyReport:
    moved: int
    skipped: list[str]
    journal: Path | None


@dataclass(frozen=True)
class UndoReport:
    restored: int
    journal: Path | None  # None : rien à annuler
    left: tuple[str, ...] = ()  # fichiers restés où ils sont, et pourquoi ; le journal est alors gardé


def build(root: Path, records: list[Record], placements: list[Placement]) -> Plan:
    moves = []
    for record, placement in zip(records, placements, strict=True):
        # Chemins en « / » sur tous les systèmes (Windows les accepte), comme Record.path
        dst = f"{placement.folder}/{placement.name}" if placement.folder else placement.name
        if dst != record.path:
            moves.append(
                Move(
                    src=record.path,
                    dst=dst,
                    sha256=record.sha256,
                    doc_type=(record.fiche or {}).get("doc_type", ""),
                )
            )
    return Plan(root=str(root), created_at=datetime.now().isoformat(timespec="seconds"), moves=moves)


def _guard(root: Path, real_folder: bool, demo: Path | None = None) -> Path:
    """Bac à sable seulement, sauf si l'appelant autorise un vrai dossier (l'appli, après confirmation).

    *demo* : le bac de démonstration de l'appli, accepté à cet endroit exact même dans un dossier système.
    """
    if demo is not None and Path(root).expanduser().resolve() == Path(demo).expanduser().resolve():
        return require_app_sandbox(root, demo)
    return require_folder(root) if real_folder else require_sandbox(root)


# --------------------------------------------------------------------------
# Le journal
# --------------------------------------------------------------------------


class _Journal:
    """Le journal d'un rangement, une ligne JSON par étape, chacune écrite et `fsync` avant d'être faite."""

    def __init__(self, root: Path, kind: str, **header: Any) -> None:
        # À la microseconde, et "x" refuse d'écraser : un journal n'en remplace jamais un autre
        self.stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.path = state_dir(root) / f"journal-{self.stamp}.jsonl"
        self._file = open(self.path, "x", encoding="utf-8")  # noqa: SIM115 (fermé par `_journal`)
        try:
            self.write({"op": "begin", "version": JOURNAL_VERSION, "kind": kind, **header})
        except BaseException:  # rien n'a bougé : pas de journal vide, pris ensuite pour inachevé
            self._file.close()
            self.path.unlink(missing_ok=True)
            raise

    def write(self, entry: dict[str, Any]) -> None:
        self._file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self, *, done: bool) -> None:
        try:
            if done:
                self.write({"op": "done"})
        finally:
            self._file.close()


@contextmanager
def _journal(root: Path, kind: str, **header: Any) -> Iterator[_Journal]:
    """Le journal, marqué « done » seulement si tout s'est déroulé sans erreur."""
    journal = _Journal(root, kind, **header)
    try:
        yield journal
    except BaseException:
        journal.close(done=False)
        raise
    journal.close(done=True)


def _read_journal(path: Path) -> list[dict[str, Any]]:
    """Les étapes d'un journal ; une dernière ligne coupée par un arrêt brutal est ignorée."""
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            break  # seule la dernière ligne peut être coupée : rien d'écrit après elle
    return entries


def _journals(root: Path) -> list[Path]:
    return sorted((root / STATE_DIR).glob("journal-*.jsonl"))


def unfinished(root: Path) -> Path | None:
    """Le dernier journal de *root*, s'il s'est arrêté en route ; None sinon.

    Les journaux d'avant `JOURNAL_VERSION` 2 n'ont pas de fin marquée : jamais pris pour inachevés.
    """
    journals = _journals(root)
    if not journals:
        return None
    entries = _read_journal(journals[-1])
    if not entries:
        return journals[-1]  # créé, puis arrêt avant la première ligne
    head, last = entries[0], entries[-1]
    if head.get("op") != "begin" or int(head.get("version", 0)) < JOURNAL_VERSION:
        return None
    return None if last.get("op") == "done" else journals[-1]


# --------------------------------------------------------------------------
# Ranger dans le dossier
# --------------------------------------------------------------------------


def apply(root: Path, plan: Plan, *, real_folder: bool = False, demo: Path | None = None) -> ApplyReport:
    root = _guard(root, real_folder, demo)
    if Path(plan.root) != root:
        raise ValueError(f"Ce plan a été fait pour {plan.root}, pas pour {root}.")
    if plan.source:
        raise ValueError("Ce plan fait entrer des fichiers d'un autre dossier : `import_files`.")
    _refuse_if_unfinished(root)
    checked, skipped = _checked_moves(root, plan.moves)
    if not checked:
        return ApplyReport(0, skipped, None)
    try:
        journal = _move_all(root, checked)
    except Exception:
        _roll_back(root, real_folder, demo)
        raise
    return ApplyReport(len(checked), skipped, journal)


def _checked_moves(root: Path, moves: list[Move]) -> tuple[list[tuple[Path, Path]], list[str]]:
    """Les déplacements prêts (source, destination) et, pour les autres, pourquoi ils restent.

    Les destinations sont comparées comme le disque les voit (majuscules et forme Unicode
    ignorées sur APFS et NTFS) : deux fichiers ne visent jamais la même place.
    """
    candidates: list[tuple[Path, Path]] = []
    skipped: list[str] = []
    destinations: set[str] = set()
    for move in moves:
        src = ensure_inside(root, root / move.src)
        dst = ensure_inside(root, root / move.dst)
        if (root / move.src).is_symlink() or not src.is_file():
            skipped.append(f"{move.src} : n'existe plus")
        elif sha256_of(src) != move.sha256:
            skipped.append(f"{move.src} : modifié depuis le plan")
        elif _place(dst) in destinations:
            skipped.append(f"{move.src} : destination en double {move.dst}")
        else:
            destinations.add(_place(dst))
            candidates.append((src, dst))
    # Une destination déjà prise ne l'est par aucun fichier qui part : on ne l'écraserait pas
    leaving = {_place(src) for src, _ in candidates}
    checked = []
    for src, dst in candidates:
        if dst.exists() and _place(dst) not in leaving:
            skipped.append(f"{src.relative_to(root)} : {dst.relative_to(root)} existe déjà")
        else:
            checked.append((src, dst))
    return checked, skipped


def _place(path: Path) -> str:
    """Un emplacement tel que le disque le compare : sans majuscules ni forme Unicode propres."""
    return unicodedata.normalize("NFC", os.path.normcase(str(path))).casefold()


def _move_all(root: Path, checked: list[tuple[Path, Path]]) -> Path:
    """Les déplacements, chacun écrit au journal avant d'être fait ; rend le journal.

    Les sources partent d'abord vers des noms temporaires : un fichier peut prendre la place
    d'un autre (a -> b, b -> c) sans collision.
    """
    with _journal(root, "plan") as journal:

        def log(op: str, **paths: Path) -> None:
            journal.write({"op": op, **{k: v.relative_to(root).as_posix() for k, v in paths.items()}})

        staged: list[tuple[Path, Path]] = []
        for i, (src, dst) in enumerate(checked):
            temp = src.with_name(f".classeur-tmp-{journal.stamp}-{i}")
            log("move", src=src, dst=temp)
            os.rename(src, temp)
            staged.append((temp, dst))
        for temp, dst in staged:
            for parent in reversed(dst.relative_to(root).parents[:-1]):
                folder = root / parent
                if not folder.exists():
                    log("mkdir", path=folder)
                    folder.mkdir()
            if dst.exists():  # arrivé depuis la vérification : on n'écrase jamais
                raise FileExistsError(APPEARED.format(path=dst.relative_to(root).as_posix()))
            log("move", src=temp, dst=dst)
            os.rename(temp, dst)
        for folder in _emptied_dirs(root, [src for src, _ in checked]):
            log("rmdir", path=folder)
            folder.rmdir()
    return journal.path


def _refuse_if_unfinished(root: Path) -> None:
    if unfinished(root) is not None:
        raise ValueError(UNFINISHED)


def _roll_back(root: Path, real_folder: bool, demo: Path | None) -> None:
    """Après une erreur en route : défait tout de suite ce que dit le journal. Si cela échoue
    aussi, le journal reste inachevé, et l'appli le défera à son prochain lancement."""
    try:
        undo(root, real_folder=real_folder, demo=demo)
    except Exception:  # l'erreur d'origine compte plus : elle part quand même
        logger.exception("Rangement de %s impossible à défaire tout de suite", root)


# --------------------------------------------------------------------------
# Faire entrer les fichiers d'un autre dossier
# --------------------------------------------------------------------------


def import_files(root: Path, plan: Plan, *, real_folder: bool = False, demo: Path | None = None) -> ApplyReport:
    """Fait entrer dans *root* les fichiers du dossier `plan.source` (même disque : `os.rename`).

    Les dossiers d'origine restent, même vides ; l'annulation y remet chaque fichier.
    """
    root = _guard(root, real_folder, demo)
    if Path(plan.root) != root:
        raise ValueError(f"Ce plan a été fait pour {plan.root}, pas pour {root}.")
    if not plan.source:
        raise ValueError("Ce plan ne fait entrer aucun fichier : `apply`.")
    source = _guard(Path(plan.source), real_folder, demo)
    check_arrivals_folder(source, root)
    _refuse_if_unfinished(root)
    checked, skipped = _checked_arrivals(root, source, plan.moves)
    if not checked:
        return ApplyReport(0, skipped, None)
    try:
        moved, journal = _import_all(root, source, checked, skipped)
    except Exception:
        _roll_back(root, real_folder, demo)
        raise
    return ApplyReport(moved, skipped, journal)


def _import_all(root: Path, source: Path, checked: list[tuple[Path, Path]], skipped: list[str]) -> tuple[int, Path]:
    """Les arrivants, chacun écrit au journal avant d'entrer ; rend (entrés, journal).
    Un arrivant dont la place a été prise entre-temps reste dehors (ajouté à *skipped*)."""
    identity = source.stat()
    header = {"source": str(source), "source_dev": identity.st_dev, "source_inode": identity.st_ino}
    moved = 0
    with _journal(root, "import", **header) as journal:
        for src, dst in checked:
            for parent in reversed(dst.relative_to(root).parents[:-1]):
                folder = root / parent
                if not folder.exists():
                    journal.write({"op": "mkdir", "path": parent.as_posix()})
                    folder.mkdir()
            came_from, goes_to = src.relative_to(source).as_posix(), dst.relative_to(root).as_posix()
            if dst.exists():  # arrivé entre-temps : on n'écrase jamais
                skipped.append(f"{came_from} : {goes_to} existe déjà")
                continue
            journal.write({"op": "import", "from": came_from, "dst": goes_to})
            os.rename(src, dst)
            moved += 1
    return moved, journal.path


def _checked_arrivals(root: Path, source: Path, moves: list[Move]) -> tuple[list[tuple[Path, Path]], list[str]]:
    """Les arrivants prêts à entrer (source, destination) et, pour les autres, pourquoi ils restent."""
    device = _device(root)
    checked: list[tuple[Path, Path]] = []
    skipped: list[str] = []
    destinations: set[str] = set()
    for move in moves:
        src = ensure_inside(source, source / move.src)
        dst = ensure_inside(root, root / move.dst)
        if (source / move.src).is_symlink() or not src.is_file():
            skipped.append(f"{move.src} : n'existe plus")
        elif _device(src) != device:
            skipped.append(f"{move.src} : sur un autre disque")
        elif sha256_of(src) != move.sha256:
            skipped.append(f"{move.src} : modifié depuis le plan")
        elif _place(dst) in destinations:
            skipped.append(f"{move.src} : destination en double {move.dst}")
        elif dst.exists():
            skipped.append(f"{move.src} : {move.dst} existe déjà")
        else:
            destinations.add(_place(dst))
            checked.append((src, dst))
    return checked, skipped


def check_arrivals_folder(source: Path, root: Path) -> None:
    """ValueError si *source* ne peut pas entrer dans *root* : l'un contient l'autre, ou autre disque.

    Comparé par appareil et inode : juste même quand le disque ignore les majuscules ou avec un lien.
    """
    if _contains(root, source) or _contains(source, root):
        raise ValueError(OVERLAP)
    if _device(source) != _device(root):
        raise ValueError(OTHER_DISK)


def _device(path: Path) -> int:
    """Le disque (volume) de *path* : `os.rename` ne passe pas d'un disque à l'autre."""
    return path.stat().st_dev


def _contains(outer: Path, inner: Path) -> bool:
    """*inner* est *outer* ou se trouve dedans."""
    wanted = outer.stat()
    for folder in (inner, *inner.parents):
        try:
            found = folder.stat()
        except OSError:
            continue
        if (found.st_dev, found.st_ino) == (wanted.st_dev, wanted.st_ino):
            return True
    return False


# --------------------------------------------------------------------------
# Annuler
# --------------------------------------------------------------------------


def undo(root: Path, *, real_folder: bool = False, demo: Path | None = None) -> UndoReport:
    """Annule le dernier rangement appliqué.

    Un fichier qui ne peut pas revenir (sa place est prise, ou il a bougé depuis) reste où il
    est, dans `left` ; le journal est alors gardé : l'annulation se relance une fois la place libre.
    """
    root = _guard(root, real_folder, demo)
    journals = _journals(root)
    if not journals:
        return UndoReport(0, None)
    journal_path = journals[-1]
    entries = [entry for entry in _read_journal(journal_path) if isinstance(entry, dict)]
    head = entries[0] if entries and entries[0].get("op") == "begin" else {}
    if head.get("kind") == "import":
        restored, left = _undo_import(root, entries, head, real_folder, demo)
    else:
        restored, left = _undo_moves(root, entries)
    if not left:
        journal_path.rename(journal_path.with_suffix(".undone"))
    return UndoReport(restored, journal_path, tuple(left))


def _undo_moves(root: Path, entries: list[dict[str, Any]]) -> tuple[int, list[str]]:
    restored, left = 0, []
    for entry in reversed(entries):
        op = entry.get("op")
        if op == "move":
            src = ensure_inside(root, root / entry["src"])
            dst = ensure_inside(root, root / entry["dst"])
            temporary = src.name.startswith(".classeur-tmp-")
            if dst.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                os.rename(dst, src)
                restored += not temporary
            elif not temporary and dst.exists():
                left.append(f"{entry['dst']} : {PLACE_TAKEN}")
            elif not temporary and not src.exists():
                left.append(f"{entry['src']} : {GONE}")
            # sinon : déplacement jamais fait (écrit au journal juste avant un arrêt), ou déjà défait
        elif op == "mkdir":
            _remove_if_empty(ensure_inside(root, root / entry["path"]))
        elif op == "rmdir":
            ensure_inside(root, root / entry["path"]).mkdir(parents=True, exist_ok=True)
    return restored, left


def _undo_import(
    root: Path, entries: list[dict[str, Any]], head: dict[str, Any], real_folder: bool, demo: Path | None
) -> tuple[int, list[str]]:
    """Remet chaque arrivant dans son dossier d'origine, s'il est toujours le même (appareil, inode)."""
    source = Path(str(head.get("source", "")))
    problem = ValueError(SOURCE_CHANGED.format(source=source))
    try:
        source = _guard(source, real_folder, demo)
        found = source.stat()
    except (OSError, UnsafePathError) as error:
        raise problem from error
    if (found.st_dev, found.st_ino) != (head.get("source_dev"), head.get("source_inode")):
        raise problem
    restored, left = 0, []
    for entry in reversed(entries):
        op = entry.get("op")
        if op == "import":
            dst = ensure_inside(root, root / entry["dst"])
            back = ensure_inside(source, source / entry["from"])  # jamais hors du dossier d'origine
            if dst.is_file() and not back.exists():
                back.parent.mkdir(parents=True, exist_ok=True)
                os.rename(dst, back)
                restored += 1
            elif dst.is_file():
                left.append(f"{entry['dst']} : {PLACE_TAKEN}")
            elif not back.exists():
                left.append(f"{entry['dst']} : {GONE}")
            # sinon : jamais entré (écrit au journal juste avant un arrêt), ou déjà remis
        elif op == "mkdir":
            _remove_if_empty(ensure_inside(root, root / entry["path"]))
    return restored, left


def _remove_if_empty(folder: Path) -> None:
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def _emptied_dirs(root: Path, sources: list[Path]) -> list[Path]:
    """Dossiers que le rangement a vidés, du plus profond au moins profond.

    Seuls les dossiers d'où un fichier est parti sont candidats : un dossier déjà
    vide avant le rangement reste en place.
    """
    candidates = {parent for src in sources for parent in src.parents if parent.is_relative_to(root)}
    candidates.discard(root)
    emptied: list[Path] = []
    for folder in sorted(candidates, key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir() and all(child in emptied for child in folder.iterdir()):
            emptied.append(folder)
    return emptied
