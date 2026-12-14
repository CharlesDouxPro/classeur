"""Faire entrer de nouveaux fichiers dans le classeur suivi : chacun rejoint le dossier de ses semblables.

Le classeur et les arrivants passent ensemble dans le même regroupement que l'analyse
(`organize.organize`, sur des vecteurs comparables). Ensuite, pour chaque groupe :

- s'il contient des fichiers déjà rangés, ses arrivants vont dans le dossier où se trouvent
  la plupart d'entre eux (le classeur tel qu'il est, pas tel que classeur l'aurait rangé) ;
- sinon, c'est un groupe nouveau : ses arrivants vont dans le dossier proposé, nommé comme à
  l'analyse (s'il existe déjà, ils le rejoignent).

Rien de ce qui est déjà rangé ne bouge, et un arrivant identique (même SHA-256) à un fichier
du classeur reste où il est : `twin` dit lequel.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from classeur.organize import Placement
from classeur.scan import Record


@dataclass(frozen=True)
class Arrival:
    folder: str  # dossier du classeur où il entre, "" pour la racine
    name: str  # nom proposé (rendu unique ensuite, par le brouillon)
    twin: str | None = None  # chemin d'un fichier identique déjà rangé : l'arrivant reste où il est


def place(present: list[Record], arrivals: list[Record], placements: list[Placement]) -> list[Arrival]:
    """La place de chaque arrivant, dans l'ordre de *arrivals*.

    *placements* : ce que `organize` propose pour *present* puis *arrivals*, dans cet ordre.
    """
    if len(placements) != len(present) + len(arrivals):
        raise ValueError("Il faut une place proposée par fichier, classeur puis arrivants.")
    twins: dict[str, str] = {}
    homes: dict[str, Counter[str]] = defaultdict(Counter)  # groupe -> dossiers actuels de ses membres
    for record, placement in zip(present, placements, strict=False):
        twins.setdefault(record.sha256, record.path)
        homes[placement.folder.lower()][_parent(record.path)] += 1
    placed = []
    for record, placement in zip(arrivals, placements[len(present) :], strict=True):
        twin = twins.get(record.sha256)
        if twin is not None:
            placed.append(Arrival(_parent(record.path), PurePosixPath(record.path).name, twin))
            continue
        neighbours = homes.get(placement.folder.lower())
        folder = neighbours.most_common(1)[0][0] if neighbours else placement.folder
        placed.append(Arrival(folder, placement.name))
    return placed


def _parent(path: str) -> str:
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent
