"""Le brouillon du plan : ce qu'on retouche entre l'analyse et le rangement.

Chaque retouche vient d'un glisser-déposer, du menu « Déplacer vers… » ou de l'agent, et
passe par le même chemin : `parse_edit` valide sa forme (liste fermée d'opérations),
`apply_edit` la vérifie sur le brouillon et rend un **nouveau** brouillon, sans jamais
modifier l'ancien (l'historique d'annulation les garde tels quels). `to_plan` en tire le
plan que `plan.apply` exécutera, avec ses propres contrôles : rien ne touche le disque ici.

Les noms restent sûrs : chaque dossier passe par `organize.sanitize`, sans dossier caché
ni « .. », au plus `MAX_DEPTH` niveaux pour un dossier créé ; deux fichiers n'ont jamais le
même nom dans un dossier ; un renommage ne change jamais l'extension ; un fichier laissé à
sa place ne bouge ni ne change de nom.

Pour « Ajouter un dossier… » (`from_import`), le brouillon contient aussi les fichiers déjà
rangés du classeur, **épinglés** : ils donnent leurs dossiers et leurs noms, mais ne bougent
pas ; seuls les arrivants (venus de `Draft.source`) se retouchent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from classeur.arrivals import Arrival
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
MAX_DEPTH = 4  # pour un dossier créé ; un dossier qui existe déjà dans le classeur peut être plus profond
MAX_PATH_DEPTH = 32  # au-delà, même un dossier existant est refusé (chemin anormal)
MAX_FILES_PER_EDIT = 10_000
MAX_NAME_TEXT = 120
MAX_PATH_TEXT = 400
# Renommer demande une licence ; déplacer, laisser et regrouper sont gratuits
PAID_OPS = frozenset({"renommer_dossier", "renommer_fichier", "style_noms"})


PINNED_FILE = "Ce fichier est déjà rangé dans ton classeur : il ne bouge pas ici."
PINNED_FOLDER = "« {folder} » est déjà dans ton classeur : il ne bouge pas ici. Déplace plutôt les fichiers qui arrivent."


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
    pinned: bool = False  # déjà dans le classeur : reste où il est, sous son nom
    arriving: bool = False  # vient du dossier ajouté : `src` est relatif à `Draft.source`
    note: str = ""  # pourquoi il reste à sa place (« déjà dans ton classeur : … »)

    @property
    def target(self) -> str:
        return f"{self.folder}/{self.name}" if self.folder else self.name


@dataclass(frozen=True)
class Draft:
    root: str
    entries: tuple[Entry, ...]
    style: str = "complet"
    source: str = ""  # « Ajouter un dossier… » : le dossier d'où viennent les arrivants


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
        _entry(i, record, common, folder=placement.folder, name=placement.name)
        for i, (record, placement) in enumerate(zip(records, placements, strict=True))
    )
    return Draft(root=str(root), entries=entries)


def from_import(
    root: Path, source: Path, present: list[Record], arrivals: list[Record], placements: list[Arrival]
) -> Draft:
    """Le brouillon d'« Ajouter un dossier… » : le classeur épinglé, puis les arrivants à leur place.

    Les identifiants suivent l'ordre *present* puis *arrivals*. Un arrivant identique à un fichier
    du classeur reste dans son dossier d'origine (laissé, avec une note).
    """
    common = common_entities([*present, *arrivals])
    pinned = [
        _entry(i, record, common, folder=_parent(record.path), name=PurePosixPath(record.path).name, pinned=True)
        for i, record in enumerate(present)
    ]
    arriving = []
    for j, (record, placement) in enumerate(zip(arrivals, placements, strict=True)):
        entry = _entry(len(present) + j, record, common, folder=placement.folder, name=placement.name, arriving=True)
        if placement.twin is not None:
            entry = replace(entry, folder=_parent(record.path), kept=True, note=f"déjà dans ton classeur : {placement.twin}")
        arriving.append(entry)
    return settle(Draft(root=str(root), entries=(*pinned, *arriving), source=str(source)))


def _entry(index: int, record: Record, common: set[str], **fields: Any) -> Entry:
    return Entry(
        id=index,
        src=record.path,
        sha256=record.sha256,
        kind=str(record.kind),
        doc_type=(record.fiche or {}).get("doc_type", ""),
        parts=name_parts(record, common),
        **fields,
    )


def to_plan(draft: Draft) -> Plan:
    moves = [
        Move(src=e.src, dst=e.target, sha256=e.sha256, doc_type=e.doc_type)
        for e in draft.entries
        if not e.kept and not e.pinned and _moves(e)
    ]
    created = datetime.now().isoformat(timespec="seconds")
    return Plan(root=draft.root, created_at=created, moves=moves, source=draft.source)


def _moves(entry: Entry) -> bool:
    return entry.arriving or entry.target != entry.src


def tree(draft: Draft) -> dict[str, Any]:
    """Le rangement proposé, dossier par dossier, avec les identifiants pour le retoucher.

    Les fichiers épinglés n'y figurent pas un par un : chaque dossier dit seulement combien il
    en contient déjà (`pinned`).
    """
    placed = [e for e in draft.entries if not e.kept]
    origin = Path(draft.source).name
    root = _node("", placed, origin)
    shown = [e for e in draft.entries if not e.pinned]
    result = {
        "root": Path(draft.root).name,
        "tree": root,
        "files": len(shown),
        "moves": sum(1 for e in placed if not e.pinned and _moves(e)),
        "folders": len(root["folders"]),
        "kept": [
            {"id": e.id, "name": PurePosixPath(e.src).name, "was": _was(e, origin), "note": e.note}
            for e in shown
            if e.kept
        ],
        "style": draft.style,
    }
    if draft.source:
        result["arrivals"] = {"source": origin, "count": len(shown), "present": len(draft.entries) - len(shown)}
    return result


def _was(entry: Entry, origin: str) -> str:
    return f"{origin}/{entry.src}" if entry.arriving else entry.src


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


def _node(prefix: str, entries: list[Entry], origin: str = "") -> dict[str, Any]:
    here = [e for e in entries if e.folder == prefix]
    shown = sorted((e for e in here if not e.pinned), key=lambda e: e.name.lower())
    children = sorted({_child(prefix, e.folder) for e in entries if _strictly_below(e.folder, prefix)}, key=str.lower)
    below = {child: [e for e in entries if _is_under(e.folder, child)] for child in children}
    node: dict[str, Any] = {
        "name": prefix.rsplit("/", 1)[-1],
        "path": prefix,
        "files": [
            {"id": e.id, "name": e.name, "was": _was(e, origin), "moved": _moves(e), "kind": e.kind} for e in shown
        ],
        "folders": [_node(child, below[child], origin) for child in children],
    }
    pinned = len(here) - len(shown)
    if pinned:
        node["pinned"] = pinned
    return node


def _child(prefix: str, folder: str) -> str:
    rest = folder[len(prefix) + 1 :] if prefix else folder
    first = rest.split("/", 1)[0]
    return f"{prefix}/{first}" if prefix else first


# --------------------------------------------------------------------------
# Les retouches
# --------------------------------------------------------------------------


def _move(draft: Draft, ids: list[int], folder: str) -> Draft:
    target = _canonical(draft, _clean_folder(folder, draft))
    return _resettle(draft, {e.id: replace(e, folder=target, kept=False, note="") for e in _entries(draft, ids)})


def _keep(draft: Draft, ids: list[int]) -> Draft:
    return _resettle(draft, {e.id: replace(e, folder=_parent(e.src), kept=True) for e in _entries(draft, ids)})


def _merge(draft: Draft, source: str, cible: str) -> Draft:
    source, cible = _existing_folder(draft, source), _canonical(draft, _clean_folder(cible, draft))
    if _is_under(cible, source):
        raise DraftError(f"Impossible de regrouper « {source} » dans un de ses propres sous-dossiers.")
    return _reprefix(draft, source, cible)


def _nest(draft: Draft, folder: str, into: str) -> Draft:
    folder, into = _existing_folder(draft, folder), _canonical(draft, _clean_folder(into, draft))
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
        if entry.pinned:
            raise DraftError(PINNED_FOLDER.format(folder=old))
        rest = entry.folder[len(old) :].lstrip("/")
        folder = "/".join(part for part in (new, rest) if part)
        if folder.count("/") + 1 > MAX_DEPTH and not _folder_exists(draft, folder):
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
    order = sorted(ids, key=lambda i: (not _stays(draft.entries[i]), i in changed, i))
    used: dict[tuple[bool, str], set[str]] = {}
    names: dict[int, str] = {}
    for i in order:
        entry = draft.entries[i]
        # Un arrivant laissé reste dans le dossier ajouté : ses noms ne gênent pas ceux du classeur
        taken = used.setdefault((entry.kept and entry.arriving, entry.folder.lower()), set())
        if _stays(entry):
            names[i] = PurePosixPath(entry.src).name
            taken.add(names[i].lower())
        elif i in changed or entry.name.lower() in taken:
            names[i] = unique_name(_wanted(entry, draft.style), taken)
        else:
            names[i] = entry.name
            taken.add(entry.name.lower())
    return replace(draft, entries=tuple(replace(e, name=names[e.id]) for e in draft.entries))


def _stays(entry: Entry) -> bool:
    """Laissé à sa place ou déjà dans le classeur : garde son nom."""
    return entry.kept or entry.pinned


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
    entries = [draft.entries[i] for i in dict.fromkeys(ids)]
    if any(e.pinned for e in entries):
        raise DraftError(PINNED_FILE)
    return entries


def _clean_folder(raw: str, draft: Draft | None = None) -> str:
    """Un chemin de dossier sûr, en « / » ; "" pour la racine ; DraftError sinon.

    Au plus `MAX_DEPTH` niveaux, sauf pour un dossier qui existe déjà dans *draft*.
    """
    raw = raw.strip().strip("/")
    if not raw:
        return ""
    parts = raw.split("/")
    if len(parts) > MAX_PATH_DEPTH:
        raise DraftError(f"Pas plus de {MAX_DEPTH} niveaux de dossiers.")
    cleaned = []
    for part in parts:
        part = part.strip()
        if not part or part.startswith("."):
            raise DraftError(f"« {raw} » n'est pas un nom de dossier possible.")
        cleaned.append(sanitize(part))
    folder = "/".join(cleaned)
    if len(cleaned) > MAX_DEPTH and not (draft is not None and _folder_exists(draft, folder)):
        raise DraftError(f"Pas plus de {MAX_DEPTH} niveaux de dossiers.")
    return folder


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
