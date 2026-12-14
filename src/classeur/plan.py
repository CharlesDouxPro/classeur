"""Plan de rangement, application et annulation.

Rien n'est déplacé sans plan : `build` calcule les déplacements et les enregistre
dans `.classeur/plan.json`, `apply` les exécute un par un en écrivant chaque
opération dans un journal (`.classeur/journal-<date>.jsonl`), et `undo` rejoue le
dernier journal à l'envers.

Avant chaque déplacement, `apply` vérifie que la source et la destination sont
dans le bac à sable, que le fichier n'a pas changé depuis le plan (même SHA-256)
et que la destination est libre. Un déplacement est un `os.rename` : jamais de
copie puis suppression.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from classeur.organize import Placement
from classeur.safety import (
    STATE_DIR,
    ensure_inside,
    require_app_sandbox,
    require_folder,
    require_sandbox,
    state_dir,
)
from classeur.scan import Record, sha256_of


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

    def save(self, root: Path) -> Path:
        path = state_dir(root) / "plan.json"
        data = {"root": self.root, "created_at": self.created_at, "moves": [asdict(m) for m in self.moves]}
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
        return cls(data["root"], data["created_at"], [Move(**m) for m in data["moves"]])


@dataclass
class ApplyReport:
    moved: int
    skipped: list[str]
    journal: Path | None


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


def apply(root: Path, plan: Plan, *, real_folder: bool = False, demo: Path | None = None) -> ApplyReport:
    root = _guard(root, real_folder, demo)
    if Path(plan.root) != root:
        raise ValueError(f"Ce plan a été fait pour {plan.root}, pas pour {root}.")

    # Les sources d'abord vers des noms temporaires : un fichier peut prendre la place
    # d'un autre (a -> b, b -> c) sans collision.
    checked: list[tuple[Path, Path]] = []
    skipped: list[str] = []
    destinations: set[Path] = set()
    for move in plan.moves:
        src = ensure_inside(root, root / move.src)
        dst = ensure_inside(root, root / move.dst)
        if not src.is_file():
            skipped.append(f"{move.src} : n'existe plus")
        elif sha256_of(src) != move.sha256:
            skipped.append(f"{move.src} : modifié depuis le plan")
        elif dst in destinations:
            skipped.append(f"{move.src} : destination en double {move.dst}")
        else:
            destinations.add(dst)
            checked.append((src, dst))
    sources = {src for src, _ in checked}
    for src, dst in list(checked):
        if dst.exists() and dst not in sources:
            skipped.append(f"{src.relative_to(root)} : {dst.relative_to(root)} existe déjà")
            checked.remove((src, dst))
    if not checked:
        return ApplyReport(0, skipped, None)

    # À la microseconde, et "x" refuse d'écraser : un journal n'en remplace jamais un autre
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    journal_path = state_dir(root) / f"journal-{stamp}.jsonl"
    with open(journal_path, "x", encoding="utf-8") as journal:

        def log(op: str, **paths: Path) -> None:
            entry = {"op": op, **{k: v.relative_to(root).as_posix() for k, v in paths.items()}}
            journal.write(json.dumps(entry, ensure_ascii=False) + "\n")
            journal.flush()
            os.fsync(journal.fileno())

        staged: list[tuple[Path, Path]] = []
        for i, (src, dst) in enumerate(checked):
            temp = src.with_name(f".classeur-tmp-{stamp}-{i}")
            os.rename(src, temp)
            log("move", src=src, dst=temp)
            staged.append((temp, dst))
        for temp, dst in staged:
            for parent in reversed(dst.relative_to(root).parents[:-1]):
                folder = root / parent
                if not folder.exists():
                    folder.mkdir()
                    log("mkdir", path=folder)
            os.rename(temp, dst)
            log("move", src=temp, dst=dst)
        for folder in _emptied_dirs(root, [src for src, _ in checked]):
            folder.rmdir()
            log("rmdir", path=folder)
    return ApplyReport(len(checked), skipped, journal_path)


def undo(root: Path, *, real_folder: bool = False, demo: Path | None = None) -> tuple[int, Path | None]:
    """Annule le dernier rangement appliqué. Rend (fichiers remis en place, journal)."""
    root = _guard(root, real_folder, demo)
    journals = sorted((root / STATE_DIR).glob("journal-*.jsonl"))
    if not journals:
        return 0, None
    journal_path = journals[-1]
    entries = [json.loads(line) for line in journal_path.read_text(encoding="utf-8").splitlines()]
    restored = 0
    for entry in reversed(entries):
        if entry["op"] == "move":
            src = ensure_inside(root, root / entry["src"])
            dst = ensure_inside(root, root / entry["dst"])
            if dst.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                os.rename(dst, src)
                restored += not src.name.startswith(".classeur-tmp-")
        elif entry["op"] == "mkdir":
            folder = ensure_inside(root, root / entry["path"])
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        elif entry["op"] == "rmdir":
            ensure_inside(root, root / entry["path"]).mkdir(parents=True, exist_ok=True)
    journal_path.rename(journal_path.with_suffix(".undone"))
    return restored, journal_path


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
