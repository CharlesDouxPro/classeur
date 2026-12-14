"""L'espace de travail : le dossier rangé que classeur suit, son état et ce qui y change.

`Workspace.check()` compare l'état du dossier à celui de la vérification d'avant, enregistré dans
`.classeur/espace.db`, et en tire les changements : fichier ajouté, remplacé (même chemin, autre
contenu), renommé ou déplacé (même contenu ailleurs), supprimé, dossier renommé ou déplacé. On ne
croit pas les événements du système (ils regroupent, se perdent, ne relient pas un renommage) : ils
disent seulement quand revérifier (app/live.py).

Une vérification ne relit presque rien : le cœur natif parcourt le dossier et reprend l'empreinte
de chaque fichier dont l'état (taille, dates, inode) n'a pas bougé, même s'il a changé de chemin.
Rien n'est jamais déplacé ni modifié ici : on regarde.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections import defaultdict
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple

import classeur_core

from classeur import scan as scan_mod
from classeur.safety import STATE_DIR, state_dir

logger = logging.getLogger(__name__)

STORE = "espace.db"
MAX_CHANGES = 200  # le journal garde les derniers changements
TREE_CHANGES = 20  # les fichiers touchés par ces derniers changements sont marqués dans l'arbre
FILE_CHANGES = frozenset({"added", "replaced", "renamed", "moved"})
RULES_KEY = scan_mod.SECRET_RULES_KEY
FOLDER_KEY = "folder"


class WorkspaceMissing(Exception):
    """Le dossier suivi n'est plus là (disque débranché, dossier renommé ou supprimé)."""


class FileState(NamedTuple):
    size: int
    mtime_ns: int
    ctime_ns: int
    inode: int
    dev: int
    sha256: str
    settled: bool  # état sûr à reprendre la fois suivante (scan._kept) ; sinon le fichier est relu


@dataclass(frozen=True)
class Change:
    kind: str  # followed | added | replaced | renamed | moved | removed | folder_renamed | folder_moved | tidied
    path: str = ""  # où c'est maintenant (où c'était, pour un fichier supprimé)
    was: str | None = None
    count: int = 1  # fichiers concernés
    at: float = 0.0  # time.time() de la vérification
    offline: bool = False  # arrivé pendant que classeur était fermé

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Workspace:
    """Le dossier suivi, son dernier état connu et le journal de ses changements."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._store = _Store(root)
        self._identity = _identity(root)
        files, changes, trusted = self._store.load(self._identity)
        self._files: dict[str, FileState] | None = files
        self._changes: tuple[Change, ...] = changes
        self._trusted = trusted
        self._ignored = 0
        self._caught_up = False

    @property
    def files(self) -> Mapping[str, FileState]:
        return MappingProxyType(self._files or {})

    @property
    def ignored(self) -> int:
        """Éléments que classeur laisse en place : projets de code, identifiants, pages web…"""
        return self._ignored

    @property
    def changes(self) -> tuple[Change, ...]:
        return self._changes

    def check(self, *, summary: bool = False) -> list[Change]:
        """Revérifie le dossier ; rend les changements depuis la fois d'avant (aussi gardés dans
        `changes`). *summary* : un rangement fait par classeur, résumé en un seul changement.

        Lève `WorkspaceMissing` si le dossier n'est plus là : l'état connu est gardé tel quel.
        """
        if not self.root.is_dir():
            raise WorkspaceMissing(f"Le dossier suivi n'est plus là : {self.root}")
        identity = _identity(self.root)
        if self._identity is None:  # absent au lancement (disque pas encore branché) : son état est là
            self._files, self._changes, self._trusted = self._store.load(identity)
            self._identity = identity
        before = self._files if identity == self._identity else None  # autre dossier au même chemin
        after, ignored = _take(self.root, before or {}, self._trusted and before is not None)
        changes = _changes(before, after, summary, offline=before is not None and not self._caught_up)
        self._store.save(before, after, changes, identity)
        self._files, self._ignored, self._identity, self._trusted = after, ignored, identity, True
        self._changes = (*self._changes, *changes)[-MAX_CHANGES:] if before is not None else tuple(changes)
        self._caught_up = True
        return changes

    def counts(self) -> tuple[int, int]:
        """(fichiers, dossiers du premier niveau)."""
        files = self._files or {}
        return len(files), len({path.split("/", 1)[0] for path in files if "/" in path})

    def tree(self) -> dict[str, Any]:
        """Le dossier tel qu'il est, au format de l'arbre du plan (`draft.tree`) : la page le dessine
        avec les mêmes vues. Les fichiers touchés par les derniers changements portent `change`."""
        files = self._files or {}
        recent = {
            change.path: change.kind
            for change in self._changes[-TREE_CHANGES:]
            if change.kind in FILE_CHANGES and change.path in files
        }
        root = _node("")
        nodes = {"": root}
        for i, path in enumerate(sorted(files, key=str.lower)):
            folder, _, name = path.rpartition("/")
            entry = {"id": i, "name": name, "was": path, "moved": False, "kind": "", "change": recent.get(path)}
            _folder_node(nodes, folder)["files"].append(entry)
        _sort(root)
        count, folders = self.counts()
        return {"root": self.root.name, "tree": root, "files": count, "folders": folders}


# --------------------------------------------------------------------------
# Prendre l'état du dossier
# --------------------------------------------------------------------------


def _take(root: Path, before: Mapping[str, FileState], trusted: bool) -> tuple[dict[str, FileState], int]:
    """L'état de chaque fichier que classeur range (le parcours de `scan`), et le nombre d'éléments
    laissés en place. *trusted* : les fichiers déjà flairés avec la règle actuelle ne le sont pas
    à nouveau s'ils n'ont pas bougé."""
    settled = {path: state[:6] for path, state in before.items() if state.settled}
    known = [state[:5] for state in settled.values()] if trusted else None
    started = time.time_ns()
    files, ignored, sniffed = classeur_core.walk(root, known)
    relatives = scan_mod._relatives(files, root)
    stamps = classeur_core.stat_and_hash(files, scan_mod.hints(relatives, sniffed, settled))
    after = {
        relative: FileState(*stamp, settled=scan_mod._kept(pre, stamp, started) is not None)
        for relative, pre, stamp in zip(relatives, sniffed, stamps, strict=True)
    }
    return after, len(ignored)


# --------------------------------------------------------------------------
# Ce qui a changé
# --------------------------------------------------------------------------


def _changes(
    before: Mapping[str, FileState] | None, after: Mapping[str, FileState], summary: bool, offline: bool
) -> list[Change]:
    at = time.time()
    if before is None:
        return [Change("followed", count=len(after), at=at)]
    changes = diff(before, after)
    if summary and changes:
        changes = [Change("tidied", count=sum(c.count for c in changes))]
    return [replace(change, at=at, offline=offline) for change in changes]


def diff(before: Mapping[str, FileState], after: Mapping[str, FileState]) -> list[Change]:
    """Les changements entre deux états du dossier. Un contenu qui disparaît d'un chemin et
    réapparaît ailleurs est un déplacement ; tout un dossier déplacé est un seul changement."""
    gone = {path: state for path, state in before.items() if path not in after}
    born = {path: state for path, state in after.items() if path not in before}
    common = sorted(before.keys() & after.keys())
    changes = [Change("replaced", path) for path in common if before[path].sha256 != after[path].sha256]
    moves = _pair(gone, born)
    folders, handled = _folder_moves(moves, before, after) if moves else ([], set())
    changes += folders
    for old, new in sorted(moves.items(), key=lambda move: move[1]):
        if old not in handled:
            changes.append(Change("renamed" if _parent(old) == _parent(new) else "moved", new, old))
    moved_to = set(moves.values())
    changes += [Change("added", path) for path in sorted(born) if path not in moved_to]
    changes += [Change("removed", path) for path in sorted(gone) if path not in moves]
    return changes


def _pair(gone: Mapping[str, FileState], born: Mapping[str, FileState]) -> dict[str, str]:
    """{ancien chemin: nouveau} des contenus partis d'un chemin et arrivés à un autre : de préférence
    le même fichier (même inode), sinon le même nom, sinon le premier dans l'ordre."""
    candidates: dict[str, list[str]] = defaultdict(list)
    for path in sorted(gone):
        candidates[gone[path].sha256].append(path)
    moves: dict[str, str] = {}
    for new in sorted(born):
        state = born[new]
        olds = candidates.get(state.sha256)
        if not olds:
            continue
        same_file = [old for old in olds if state.inode != 0 and _same_file(gone[old], state)]
        same_name = [old for old in olds if _name(old) == _name(new)]
        old = (same_file or same_name or olds)[0]
        olds.remove(old)
        moves[old] = new
    return moves


def _same_file(a: FileState, b: FileState) -> bool:
    return (a.dev, a.inode) == (b.dev, b.inode)


def _folder_moves(
    moves: Mapping[str, str], before: Mapping[str, FileState], after: Mapping[str, FileState]
) -> tuple[list[Change], set[str]]:
    """Les dossiers partis en entier au même nouvel endroit (renommés ou déplacés), et leurs fichiers."""
    before_dirs = _dirs(before)
    vanished = before_dirs - _dirs(after)
    under: dict[str, list[str]] = defaultdict(list)
    for path in before:
        for folder in _ancestors(path):
            if folder in vanished:
                under[folder].append(path)
    changes: list[Change] = []
    handled: set[str] = set()
    for folder in sorted(vanished, key=lambda d: (d.count("/"), d)):
        files = under[folder]
        if not files or any(path in handled or path not in moves for path in files):
            continue
        targets = {_target(moves[path], path[len(folder) + 1 :]) for path in files}
        target = targets.pop() if len(targets) == 1 else None
        if target is None or target in before_dirs:
            continue
        kind = "folder_renamed" if _parent(folder) == _parent(target) else "folder_moved"
        changes.append(Change(kind, target, folder, count=len(files)))
        handled.update(files)
    return changes, handled


def _target(new: str, tail: str) -> str | None:
    """Le dossier où *tail* est arrivé (« B » pour « B/x.pdf » et « x.pdf »), ou rien."""
    return new[: -len(tail) - 1] if new.endswith("/" + tail) and len(new) > len(tail) + 1 else None


def _dirs(files: Mapping[str, FileState]) -> set[str]:
    return {folder for path in files for folder in _ancestors(path)}


def _ancestors(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[: depth + 1]) for depth in range(len(parts))]


def _parent(path: str) -> str:
    return path.rpartition("/")[0]


def _name(path: str) -> str:
    return path.rpartition("/")[2]


# --------------------------------------------------------------------------
# L'arbre
# --------------------------------------------------------------------------


def _node(path: str) -> dict[str, Any]:
    return {"name": _name(path), "path": path, "files": [], "folders": []}


def _folder_node(nodes: dict[str, dict[str, Any]], path: str) -> dict[str, Any]:
    node = nodes.get(path)
    if node is None:
        node = nodes[path] = _node(path)
        _folder_node(nodes, _parent(path))["folders"].append(node)
    return node


def _sort(node: dict[str, Any]) -> None:
    """Fichiers et dossiers par nom, sans tenir compte des majuscules (comme l'arbre du plan)."""
    node["files"].sort(key=lambda file: file["name"].lower())
    node["folders"].sort(key=lambda folder: folder["name"].lower())
    for child in node["folders"]:
        _sort(child)


# --------------------------------------------------------------------------
# L'état enregistré : .classeur/espace.db
# --------------------------------------------------------------------------


def _identity(root: Path) -> str | None:
    """Ce qui distingue ce dossier d'une copie, ou d'un autre au même chemin : (appareil, inode)."""
    try:
        stat = root.stat()
    except OSError:
        return None
    return f"{stat.st_dev}:{stat.st_ino}"


class _Store:
    """L'état du dossier à la dernière vérification et le journal, dans `.classeur/espace.db`.

    Une copie du dossier emporte ce fichier : il ne vaut que pour le dossier qui l'a écrit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / STATE_DIR / STORE

    def load(self, identity: str | None) -> tuple[dict[str, FileState] | None, tuple[Change, ...], bool]:
        """(état, journal, flairés avec la règle actuelle), ou rien si ce dossier n'a jamais été suivi."""
        if identity is None or not self.path.is_file():
            return None, (), False
        try:
            with closing(sqlite3.connect(self.path)) as db:
                meta = dict(db.execute("select key, value from meta").fetchall())
                if meta.get(FOLDER_KEY) != identity:
                    return None, (), False
                files = {row[0]: FileState(*row[1:7], bool(row[7])) for row in db.execute(_SELECT_FILES)}
                changes = tuple(
                    Change(kind, path, was, count, at, bool(offline))
                    for kind, path, was, count, at, offline in db.execute(_SELECT_CHANGES)
                )
        except sqlite3.Error as error:
            logger.warning("État de l'espace de travail illisible (%s) : il repart de zéro", error)
            return None, (), False
        return files, changes, meta.get(RULES_KEY) == classeur_core.SECRET_CONTENT_RULES

    def save(
        self,
        before: Mapping[str, FileState] | None,
        after: Mapping[str, FileState],
        changes: list[Change],
        identity: str | None,
    ) -> None:
        """Écrit ce qui a changé depuis *before* (tout, si *before* est vide), en une transaction."""
        written = [(path, *state) for path, state in after.items() if before is None or before.get(path) != state]
        removed = [(path,) for path in before or {} if path not in after]
        try:
            state_dir(self.root)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.executescript(_SCHEMA)
                if before is None:
                    db.execute("delete from files")
                    db.execute("delete from changes")
                db.executemany(_UPSERT_FILE, written)
                db.executemany("delete from files where path = ?", removed)
                rows = [(c.kind, c.path, c.was, c.count, c.at, int(c.offline)) for c in changes]
                db.executemany(_INSERT_CHANGE, rows)
                db.execute(_TRIM_CHANGES, (MAX_CHANGES,))
                db.executemany(
                    "insert or replace into meta (key, value) values (?, ?)",
                    [(FOLDER_KEY, identity), (RULES_KEY, classeur_core.SECRET_CONTENT_RULES)],
                )
        except sqlite3.Error as error:
            raise OSError(f"Impossible d'enregistrer l'état de l'espace de travail : {error}") from error


_SCHEMA = """
create table if not exists files (
    path text primary key, size integer, mtime_ns integer, ctime_ns integer,
    inode integer, dev integer, sha256 text, settled integer
);
create table if not exists changes (
    id integer primary key autoincrement, kind text, path text, was text,
    count integer, at real, offline integer
);
create table if not exists meta (key text primary key, value text);
"""
_SELECT_FILES = "select path, size, mtime_ns, ctime_ns, inode, dev, sha256, settled from files"
_SELECT_CHANGES = "select kind, path, was, count, at, offline from changes order by id"
_UPSERT_FILE = (
    "insert or replace into files (path, size, mtime_ns, ctime_ns, inode, dev, sha256, settled)"
    " values (?, ?, ?, ?, ?, ?, ?, ?)"
)
_INSERT_CHANGE = "insert into changes (kind, path, was, count, at, offline) values (?, ?, ?, ?, ?, ?)"
_TRIM_CHANGES = "delete from changes where id not in (select id from changes order by id desc limit ?)"
