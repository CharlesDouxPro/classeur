"""Le brouillon du plan : ce qu'on retouche entre l'analyse et le rangement.

Chaque retouche vient d'un glisser-déposer, du menu « Déplacer vers… » ou de l'agent, et
passe par le même chemin : `parse_edit` valide sa forme (liste fermée d'opérations),
`apply_edit` la vérifie sur le brouillon et rend un **nouveau** brouillon, sans jamais
modifier l'ancien (l'historique d'annulation les garde tels quels). `to_plan` en tire le
plan que `plan.apply` exécutera, avec ses propres contrôles : rien ne touche le disque ici.

Les noms restent sûrs : chaque dossier passe par `organize.sanitize`, sans dossier caché
ni « .. », au plus `MAX_DEPTH` niveaux ; deux fichiers n'ont jamais le même nom dans un
dossier ; un renommage ne change jamais l'extension ; un fichier laissé à sa place ne
bouge ni ne change de nom.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from classeur.organize import (
    NAME_STYLES,
    NameParts,
    Placement,
    common_entities,
    compose,
    name_parts,
    sanitize,
    unique_name,
)
from classeur.plan import Move, Plan
from classeur.scan import Record

logger = logging.getLogger(__name__)

STYLES = NAME_STYLES
MAX_DEPTH = 4
MAX_FILES_PER_EDIT = 10_000
MAX_NAME_TEXT = 120
MAX_PATH_TEXT = 400
# Renommer demande une licence ; déplacer, laisser et regrouper sont gratuits
PAID_OPS = frozenset({"renommer_dossier", "renommer_fichier", "style_noms"})


class DraftError(ValueError):
    """Une retouche refusée, avec un message à montrer tel quel."""


@dataclass(frozen=True)
class Entry:
    id: int
    src: str  # chemin actuel, relatif à la racine, en « / »
    sha256: str
    kind: str
    doc_type: str
    folder: str  # dossier cible, "" pour la racine
    name: str  # nom cible, extension comprise
    parts: NameParts
    custom: str | None = None  # nom choisi à la main : le style ne le change plus
    kept: bool = False  # laissé à sa place

    @property
    def target(self) -> str:
        return f"{self.folder}/{self.name}" if self.folder else self.name


@dataclass(frozen=True)
class Draft:
    root: str
    entries: tuple[Entry, ...]
    style: str = "complet"


# --------------------------------------------------------------------------
# Les retouches possibles : une liste fermée
# --------------------------------------------------------------------------


class _Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


FileId = Annotated[int, Field(ge=0, strict=True)]
FileIds = Annotated[list[FileId], Field(min_length=1, max_length=MAX_FILES_PER_EDIT)]
FolderPath = Annotated[str, Field(max_length=MAX_PATH_TEXT)]
FolderName = Annotated[str, Field(min_length=1, max_length=MAX_PATH_TEXT)]
NewName = Annotated[str, Field(min_length=1, max_length=MAX_NAME_TEXT)]
Style = Literal["complet", "court", "sans_date", "date_a_la_fin", "original"]


class Deplacer(_Edit):
    op: Literal["deplacer"]
    fichiers: FileIds
    dossier: FolderPath


class Laisser(_Edit):
    op: Literal["laisser"]
    fichiers: FileIds


class Regrouper(_Edit):
    op: Literal["regrouper"]
    source: FolderName
    cible: FolderPath


class DeplacerDossier(_Edit):
    op: Literal["deplacer_dossier"]
    dossier: FolderName
    dans: FolderPath


class RenommerDossier(_Edit):
    op: Literal["renommer_dossier"]
    dossier: FolderName
    nom: NewName


class RenommerFichier(_Edit):
    op: Literal["renommer_fichier"]
    fichier: FileId
    nom: NewName


class StyleNoms(_Edit):
    op: Literal["style_noms"]
    style: Style


Edit = Annotated[
    Deplacer | Laisser | Regrouper | DeplacerDossier | RenommerDossier | RenommerFichier | StyleNoms,
    Field(discriminator="op"),
]
EDIT = TypeAdapter(Edit)


def parse_edit(raw: Any) -> Edit:
    """La retouche validée ; DraftError si elle n'est pas dans la liste ou mal formée."""
    if not isinstance(raw, dict):
        raise DraftError("Modification illisible.")
    try:
        return EDIT.validate_python(raw)
    except ValidationError as error:
        logger.info("Retouche refusée : %s", error.errors(include_url=False, include_input=False))
        raise DraftError("Cette modification n'est pas possible.") from error


def apply_edit(draft: Draft, edit: Edit) -> Draft:
    """Le nouveau brouillon après *edit* ; DraftError si elle ne s'applique pas ici."""
    match edit:
        case Deplacer():
            return _move(draft, edit.fichiers, edit.dossier)
        case Laisser():
            return _keep(draft, edit.fichiers)
        case Regrouper():
            return _merge(draft, edit.source, edit.cible)
        case DeplacerDossier():
            return _nest(draft, edit.dossier, edit.dans)
        case RenommerDossier():
            return _rename_folder(draft, edit.dossier, edit.nom)
        case RenommerFichier():
            return _rename_file(draft, edit.fichier, edit.nom)
        case StyleNoms():
            return settle(replace(draft, style=edit.style))
    raise DraftError("Cette modification n'est pas possible.")  # pragma: no cover


# --------------------------------------------------------------------------
# Construire, exporter, afficher
# --------------------------------------------------------------------------


def from_analysis(root: Path, records: list[Record], placements: list[Placement]) -> Draft:
    """Le brouillon de départ : exactement le plan proposé par l'analyse."""
    common = common_entities(records)
    entries = tuple(
        Entry(
            id=i,
            src=record.path,
            sha256=record.sha256,
            kind=str(record.kind),
            doc_type=(record.fiche or {}).get("doc_type", ""),
            folder=placement.folder,
            name=placement.name,
            parts=name_parts(record, common),
        )
        for i, (record, placement) in enumerate(zip(records, placements, strict=True))
    )
    return Draft(root=str(root), entries=entries)


def to_plan(draft: Draft) -> Plan:
    moves = [
        Move(src=e.src, dst=e.target, sha256=e.sha256, doc_type=e.doc_type)
        for e in draft.entries
        if not e.kept and e.target != e.src
    ]
    return Plan(root=draft.root, created_at=datetime.now().isoformat(timespec="seconds"), moves=moves)


def tree(draft: Draft) -> dict[str, Any]:
    """Le rangement proposé, dossier par dossier, avec les identifiants pour le retoucher."""
    placed = [e for e in draft.entries if not e.kept]
    root = _node("", placed)
    return {
        "root": Path(draft.root).name,
        "tree": root,
        "files": len(draft.entries),
        "moves": sum(1 for e in placed if e.target != e.src),
        "folders": len(root["folders"]),
        "kept": [{"id": e.id, "name": PurePosixPath(e.src).name, "was": e.src} for e in draft.entries if e.kept],
        "style": draft.style,
    }


def folders(draft: Draft) -> list[tuple[str, int]]:
    """Chaque dossier du plan et son nombre de fichiers (sous-dossiers compris)."""
    counts: dict[str, int] = {}
    for entry in draft.entries:
        if entry.kept or not entry.folder:
            continue
        parts = entry.folder.split("/")
        for depth in range(1, len(parts) + 1):
            path = "/".join(parts[:depth])
            counts[path] = counts.get(path, 0) + 1
    return sorted(counts.items(), key=lambda item: item[0].lower())


def _node(prefix: str, entries: list[Entry]) -> dict[str, Any]:
    here = sorted((e for e in entries if e.folder == prefix), key=lambda e: e.name.lower())
    children = sorted({_child(prefix, e.folder) for e in entries if _strictly_below(e.folder, prefix)}, key=str.lower)
    below = {child: [e for e in entries if _is_under(e.folder, child)] for child in children}
    return {
        "name": prefix.rsplit("/", 1)[-1],
        "path": prefix,
        "files": [
            {"id": e.id, "name": e.name, "was": e.src, "moved": e.target != e.src, "kind": e.kind} for e in here
        ],
        "folders": [_node(child, below[child]) for child in children],
    }


def _child(prefix: str, folder: str) -> str:
    rest = folder[len(prefix) + 1 :] if prefix else folder
    first = rest.split("/", 1)[0]
    return f"{prefix}/{first}" if prefix else first


# --------------------------------------------------------------------------
# Les retouches
# --------------------------------------------------------------------------


def _move(draft: Draft, ids: list[int], folder: str) -> Draft:
    target = _canonical(draft, _clean_folder(folder))
    return _resettle(draft, {e.id: replace(e, folder=target, kept=False) for e in _entries(draft, ids)})


def _keep(draft: Draft, ids: list[int]) -> Draft:
    return _resettle(draft, {e.id: replace(e, folder=_parent(e.src), kept=True) for e in _entries(draft, ids)})


def _merge(draft: Draft, source: str, cible: str) -> Draft:
    source, cible = _existing_folder(draft, source), _canonical(draft, _clean_folder(cible))
    if _is_under(cible, source):
        raise DraftError(f"Impossible de regrouper « {source} » dans un de ses propres sous-dossiers.")
    return _reprefix(draft, source, cible)


def _nest(draft: Draft, folder: str, into: str) -> Draft:
    folder, into = _existing_folder(draft, folder), _canonical(draft, _clean_folder(into))
    if _is_under(into, folder):
        raise DraftError(f"Impossible de ranger « {folder} » dans lui-même.")
    name = folder.rsplit("/", 1)[-1]
    return _reprefix(draft, folder, f"{into}/{name}" if into else name)


def _rename_folder(draft: Draft, folder: str, name: str) -> Draft:
    folder = _existing_folder(draft, folder)
    if "/" in name or "\\" in name:
        raise DraftError("Un nom de dossier ne peut pas contenir « / ».")
    new_name = _clean_folder(name)
    parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
    renamed = f"{parent}/{new_name}" if parent else new_name
    if renamed.lower() != folder.lower() and _folder_exists(draft, renamed):
        raise DraftError(f"Un dossier « {new_name} » existe déjà ici : utilise plutôt « Regrouper ».")
    return _reprefix(draft, folder, renamed)


def _rename_file(draft: Draft, file_id: int, name: str) -> Draft:
    (entry,) = _entries(draft, [file_id])
    if entry.kept:
        raise DraftError("Un fichier laissé à sa place garde son nom.")
    extension = entry.parts.extension
    stem = name.strip()
    if extension and stem.lower().endswith(extension.lower()):
        stem = stem[: -len(extension)]
    if not stem.strip(" ."):
        raise DraftError("Donne un nom au fichier.")
    custom = sanitize(stem) + extension  # l'extension ne change jamais
    return _resettle(draft, {entry.id: replace(entry, custom=custom)})


def _reprefix(draft: Draft, old: str, new: str) -> Draft:
    moved: dict[int, Entry] = {}
    for entry in draft.entries:
        if entry.kept or not _is_under(entry.folder, old):
            continue
        rest = entry.folder[len(old) :].lstrip("/")
        folder = "/".join(part for part in (new, rest) if part)
        if folder.count("/") + 1 > MAX_DEPTH:
            raise DraftError(f"Pas plus de {MAX_DEPTH} niveaux de dossiers.")
        moved[entry.id] = replace(entry, folder=folder)
    return _resettle(draft, moved)


# --------------------------------------------------------------------------
# Noms uniques
# --------------------------------------------------------------------------


def settle(draft: Draft, changed: set[int] | None = None) -> Draft:
    """Donne un nom unique (dossier par dossier, sans tenir compte des majuscules) aux entrées *changed*.

    Les fichiers laissés à leur place gardent leur nom ; ensuite les entrées inchangées
    gardent le leur ; les entrées changées prennent leur nom voulu, ou « (2) », « (3) »…
    """
    ids = range(len(draft.entries))
    changed = set(ids) if changed is None else changed
    order = sorted(ids, key=lambda i: (not draft.entries[i].kept, i in changed, i))
    used: dict[str, set[str]] = {}
    names: dict[int, str] = {}
    for i in order:
        entry = draft.entries[i]
        taken = used.setdefault(entry.folder.lower(), set())
        if entry.kept:
            names[i] = PurePosixPath(entry.src).name
            taken.add(names[i].lower())
        elif i in changed or entry.name.lower() in taken:
            names[i] = unique_name(_wanted(entry, draft.style), taken)
        else:
            names[i] = entry.name
            taken.add(entry.name.lower())
    return replace(draft, entries=tuple(replace(e, name=names[e.id]) for e in draft.entries))


def _resettle(draft: Draft, replaced: dict[int, Entry]) -> Draft:
    """Remplace des entrées, puis renomme celles qui ont bougé et celles des dossiers qu'elles quittent."""
    if not replaced:
        return draft
    left = {draft.entries[i].folder.lower() for i in replaced}
    entries = tuple(replaced.get(e.id, e) for e in draft.entries)
    changed = set(replaced) | {e.id for e in entries if e.folder.lower() in left}
    return settle(replace(draft, entries=entries), changed)


def _wanted(entry: Entry, style: str) -> str:
    if entry.kept:
        return PurePosixPath(entry.src).name
    return entry.custom or compose(entry.parts, style)


# --------------------------------------------------------------------------
# Vérifications
# --------------------------------------------------------------------------


def _entries(draft: Draft, ids: list[int]) -> list[Entry]:
    unknown = [i for i in ids if not 0 <= i < len(draft.entries)]
    if unknown:
        raise DraftError("Fichier introuvable dans le plan : relance l'analyse.")
    return [draft.entries[i] for i in dict.fromkeys(ids)]


def _clean_folder(raw: str) -> str:
    """Un chemin de dossier sûr, en « / » ; "" pour la racine ; DraftError sinon."""
    raw = raw.strip().strip("/")
    if not raw:
        return ""
    parts = raw.split("/")
    if len(parts) > MAX_DEPTH:
        raise DraftError(f"Pas plus de {MAX_DEPTH} niveaux de dossiers.")
    cleaned = []
    for part in parts:
        part = part.strip()
        if not part or part.startswith("."):
            raise DraftError(f"« {raw} » n'est pas un nom de dossier possible.")
        cleaned.append(sanitize(part))
    return "/".join(cleaned)


def _existing_folder(draft: Draft, raw: str) -> str:
    folder = _clean_folder(raw)
    if not folder or not _folder_exists(draft, folder):
        raise DraftError(f"Le dossier « {raw} » n'est pas dans le plan.")
    # L'orthographe du plan, même si la demande diffère par les majuscules
    return next(e.folder[: len(folder)] for e in draft.entries if not e.kept and _is_under(e.folder, folder))


def _canonical(draft: Draft, folder: str) -> str:
    """L'orthographe du plan pour chaque morceau du chemin qui existe déjà (« factures » -> « Factures »)."""
    known = {path.lower(): path for path, _ in folders(draft)}
    spelled: list[str] = []
    for part in folder.split("/") if folder else []:
        candidate = "/".join([*spelled, part])
        spelled = known.get(candidate.lower(), candidate).split("/")
    return "/".join(spelled)


def _folder_exists(draft: Draft, folder: str) -> bool:
    return any(not e.kept and _is_under(e.folder, folder) for e in draft.entries)


def _is_under(folder: str, prefix: str) -> bool:
    """*folder* est *prefix* ou l'un de ses sous-dossiers (sans tenir compte des majuscules)."""
    folder, prefix = folder.lower(), prefix.lower()
    if not prefix:
        return True
    return folder == prefix or folder.startswith(prefix + "/")


def _strictly_below(folder: str, prefix: str) -> bool:
    return folder != prefix and _is_under(folder, prefix)


def _parent(path: str) -> str:
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent
