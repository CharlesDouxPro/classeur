"""Regroupement sémantique et nommage des dossiers et des fichiers.

1. Clustering hiérarchique (cosinus, lien moyen) des vecteurs : des groupes fins.
2. Les fiches corrigent les groupes là où le sens global trompe :
   - dans un groupe dominé par un type, les documents d'un autre type sortent
     (un relevé bancaire qui cite « PRLV ELECTRA » n'est pas une facture Électra) ;
   - un groupe d'un même type mais de plusieurs émetteurs est réparti en
     sous-dossiers d'un parent (« Factures/Électra Énergie », « Factures/Fibra Télécom »).
3. Les centres des groupes restants sont regroupés à leur tour : des groupes proches
   d'un même type reçoivent un dossier parent.
4. Chaque dossier est nommé d'après ce que ses documents ont en commun : type
   dominant, entité commune, ou nom propre distinctif. Un groupe thématique sans
   type commun (« Projet Atlas », « Lisbonne ») peut être nommé par le LLM.
5. Un fichier isolé (ou d'un groupe resté sans nom) va dans le dossier de son type
   (« Devis », « Manuels ») ; les groupes du même type y deviennent des sous-dossiers
   (« Comptes rendus/Dnrt »). Un type qui n'aurait qu'un fichier rejoint sa famille
   (« Devis » -> « Finances »). Divers ne garde que les fichiers de type inconnu.
   Les dossiers de type se rangent sous leur famille (« Finances/Factures/Électra
   Énergie ») dès qu'elle contient autre chose ; les groupes thématiques restent en haut.
6. Chaque fichier reçoit un nom `AAAA-MM-JJ Type Entité.ext`.

Les entités présentes dans une grande part du corpus (le nom du propriétaire,
sa ville) ne servent jamais à nommer.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

import classeur_core
import numpy as np
from scipy import sparse

from classeur.filetypes import CANONICAL_EXTENSION, Kind
from classeur.scan import Record

# Un vecteur par document : creux (TF-IDF) ou dense (modèle d'embedding)
Vectors = np.ndarray | sparse.sparray | sparse.spmatrix

# Distances cosinus sous lesquelles deux documents (fin) ou deux groupes (parent) vont
# ensemble. Elles dépendent du modèle d'embedding ; « st » est calibré pour
# Qwen3-Embedding-0.6B sur le bac à sable.
THRESHOLDS = {"tfidf": (0.85, 0.95), "st": (0.5, 0.65)}
DOMINANT = 0.6  # part des membres qui doit partager un type ou une entité
COMMON_ENTITY_SHARE = 0.4
COMMON_ENTITY_TYPES = 3
MISC_FOLDER = "Divers"
MAX_NAME = 90
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

PLURALS = {
    "facture": "Factures",
    "bulletin de paie": "Bulletins de paie",
    "relevé de compte": "Relevés de compte",
    "compte rendu": "Comptes rendus",
    "cv": "CV",
    "devis": "Devis",
    "notes": "Notes",
    "photo": "Photos",
    "image": "Images",
    "données": "Données",
    "code": "Code",
    "document": "Documents",
}
TITLE_TYPES = {"cv", "recette", "notes", "itinéraire", "document", "cahier des charges"}
# Fichiers dont le nom d'origine compte plus qu'un nom tiré du contenu : renommer un
# script casse ses imports, un export garde le nom que lui a donné son outil.
KEEP_NAME_TYPES = {"code", "données", "image"}
VISUAL_TYPES = {"photo", "image"}  # sans texte : rien ne les rattache à un thème
COMPLEMENT_WORDS = {"de", "du", "des", "à", "au", "en", "pour", "sur"}  # « étude de financement »
# Où vont les dossiers de type qui n'auraient qu'un fichier : mieux vaut « Finances »
# que dix dossiers d'un seul document. Un type sans famille garde son dossier.
FAMILIES: dict[str, tuple[str, ...]] = {
    "Administratif": (
        "attestation", "contrat", "courrier", "formulaire", "certificat", "déclaration",
        "justificatif", "avis",
    ),
    "Finances": (
        "facture", "devis", "relevé de compte", "bulletin de paie", "budget",
        "confirmation de commande", "reçu", "étude de financement", "simulation",
    ),
    "Voyages et réservations": ("billet", "réservation", "itinéraire"),
    "Travail": (
        "compte rendu", "rapport", "présentation", "notes", "cahier des charges", "étude",
        "guide", "manuel", "proposition",
    ),
    "Technique": (
        "code", "données", "configuration", "documentation technique", "log", "script", "pipeline",
    ),
    "Images": ("photo", "image"),
    "Personnel": ("cv", "recette"),
}  # fmt: skip
FAMILY_OF = {doc_type: family for family, types in FAMILIES.items() for doc_type in types}
CIVILITY = re.compile(r"^(mme|mlle|m\.|mr|madame|monsieur)\s+", re.I)
PROPER_NOUN = re.compile(r"\b[A-ZÉÈÀÂÎÔÛ][a-zéèêàâîôûçë]{3,}\b")
ADDRESS = re.compile(
    r"\b\d*\s*(rue|avenue|place|quai|boulevard|chemin|allée|impasse|cours)\b[^,\n]*", re.I
)
NOUN_STOP = {
    "Date", "Total", "Montant", "Facture", "Merci", "Objet", "Période", "Pour", "Lundi", "Mardi",
    "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche", "Arrivée", "Départ", "Bonjour",
    "Prochain", "Contacts", "Risques", "Décisions", "Participants", "Feuille", "Poste", "Fait",
}  # fmt: skip

# Reçoit des groupes de documents, rend un nom de dossier par groupe (None : pas d'avis).
GroupNamer = Callable[[list[list[Record]]], list[str | None]]


@dataclass
class Placement:
    folder: str  # chemin relatif du dossier cible, "" pour la racine
    name: str  # nouveau nom de fichier, extension comprise


@dataclass
class Group:
    members: list[int]
    parent: str | None = None  # dossier parent imposé (« Factures »)
    name: str | None = None  # nom imposé


def organize(
    records: list[Record],
    vectors: Vectors,
    thresholds: tuple[float, float] = THRESHOLDS["tfidf"],
    namer: GroupNamer | None = None,
) -> list[Placement]:
    if not records:
        return []
    fine_threshold, coarse_threshold = thresholds
    common = common_entities(records)

    clusters: dict[int, list[int]] = defaultdict(list)
    for i, label in enumerate(cluster(vectors, fine_threshold)):
        clusters[int(label)].append(i)
    groups: list[Group] = []
    misc: list[int] = []
    for members in clusters.values():
        if len(members) < 2:
            misc.extend(members)
            continue
        refined, rejected = refine(members, records, common)
        groups.extend(refined)
        misc.extend(rejected)

    _assign_parents(groups, records, vectors, coarse_threshold)
    names = _name_groups(groups, records, common, namer)
    named = [(g, n) for g, n in zip(groups, names, strict=True) if n != MISC_FOLDER]
    # Isolés et membres d'un groupe resté sans nom : rangés par type
    lone = misc + [i for g, n in zip(groups, names, strict=True) if n == MISC_FOLDER for i in g.members]
    lone_folders = {i: type_folder(records[i]) for i in lone}
    named = _under_type_folders(named, records, set(lone_folders.values()))
    lone_folders = _merge_into_families(lone_folders, records, named)

    folders = {i: _folder_path(g, n) for g, n in named for i in g.members} | lone_folders
    return _place(records, _nest_in_families(folders), common)


def _place(records: list[Record], folders: dict[int, str], common: set[str]) -> list[Placement]:
    placements: dict[int, Placement] = {}
    used: dict[str, set[str]] = {}
    for i, folder in folders.items():
        name = unique_name(file_name(records[i], common), used.setdefault(folder, set()))
        placements[i] = Placement(folder=folder, name=name)
    return [placements[i] for i in sorted(placements)]


def _nest_in_families(folders: dict[int, str]) -> dict[int, str]:
    """« Factures/Électra Énergie » -> « Finances/Factures/Électra Énergie ».

    Seulement si la famille contient autre chose (un autre dossier de type, des fichiers
    posés à sa racine) : une famille qui n'aurait qu'un sous-dossier n'est pas créée.
    """
    family_of_folder = {folder: folder_family(folder) for folder in set(folders.values())}
    content: dict[str, set[str]] = defaultdict(set)
    for folder, family in family_of_folder.items():
        top = folder.split("/", 1)[0]
        if family:
            content[family].add(top)
        elif top in FAMILIES:
            content[top].add(folder)  # la famille existe déjà : fichiers ou dossiers à elle
    nested = {family for family, items in content.items() if len(items) > 1}
    return {
        i: f"{family_of_folder[folder]}/{folder}" if family_of_folder[folder] in nested else folder
        for i, folder in folders.items()
    }


def folder_family(folder: str) -> str | None:
    """La famille d'un dossier nommé d'après son type : « Factures/Électra Énergie » et
    « Bulletins de paie Orion Conseil » -> Finances. Un nom thématique n'en a pas."""
    top = folder.split("/", 1)[0]
    for type_folder_name, family in _type_folders_longest_first():
        if top == type_folder_name or top.startswith(type_folder_name + " "):
            return None if family == type_folder_name else family
    return None


@cache
def _type_folders_longest_first() -> list[tuple[str, str]]:
    """(« Études de financement », Finances) avant (« Études », Travail)."""
    by_folder = {plural(doc_type): family for doc_type, family in FAMILY_OF.items()}
    return sorted(by_folder.items(), key=lambda item: len(item[0]), reverse=True)


def type_folder(record: Record) -> str:
    """Le dossier d'un fichier isolé : son type au pluriel (« Devis », « Manuels »), sinon Divers."""
    doc_type = (record.fiche or {}).get("doc_type") or "document"
    # sanitize : un type « facture/avoir » ne doit pas créer un sous-dossier
    return MISC_FOLDER if doc_type == "document" else plural(sanitize(doc_type))


def _under_type_folders(
    named: list[tuple[Group, str]], records: list[Record], type_folders: set[str]
) -> list[tuple[Group, str]]:
    """« Comptes rendus Dnrt » devient « Comptes rendus/Dnrt » quand des comptes rendus
    isolés remplissent déjà « Comptes rendus »."""
    result = []
    for group, name in named:
        dom = dominant_type([records[i] for i in group.members])[0]
        folder = plural(dom) if dom else None
        if folder in type_folders and group.parent is None and name != folder:
            group = replace(group, parent=folder)
        result.append((group, name))
    return result


def _merge_into_families(
    lone_folders: dict[int, str], records: list[Record], named: list[tuple[Group, str]]
) -> dict[int, str]:
    """Un dossier de type qui n'aurait qu'un fichier (ni groupe, ni sous-dossier) est
    remplacé par la famille de ce type : « Devis » -> « Finances »."""
    counts = Counter(lone_folders.values())
    occupied = {_folder_path(g, n) for g, n in named} | {g.parent for g, _ in named if g.parent}
    merged = {}
    for i, folder in lone_folders.items():
        alone = counts[folder] == 1 and folder != MISC_FOLDER and folder not in occupied
        family = family_of((records[i].fiche or {}).get("doc_type", "")) if alone else None
        merged[i] = family or folder
    return merged


def family_of(doc_type: str) -> str | None:
    """« log d'inférence » -> Technique : le type le plus long qui commence *doc_type* l'emporte."""
    key = doc_type.lower()
    for known in sorted(FAMILY_OF, key=len, reverse=True):
        if key == known or key.startswith(known + " "):
            return FAMILY_OF[known]
    return None


def _folder_path(group: Group, name: str) -> str:
    if group.parent and name != group.parent:
        # « Factures/Électra Énergie » plutôt que « Factures/Factures Électra Énergie »
        return f"{group.parent}/{name.removeprefix(group.parent + ' ')}"
    return name


def refine(members: list[int], records: list[Record], common: set[str]) -> tuple[list[Group], list[int]]:
    """Corrige un groupe fin avec les fiches. Rend (groupes, documents isolés)."""
    dom = dominant_type([records[i] for i in members])[0]
    visuals = [i for i in members if (records[i].fiche or {}).get("doc_type") in VISUAL_TYPES]
    if dom not in VISUAL_TYPES and 0 < len(visuals) < len(members):
        return _without_visuals(members, visuals, records, common)
    if not dom:
        return [Group(members)], []
    by_type: dict[str, list[int]] = defaultdict(list)
    for i in members:
        by_type[(records[i].fiche or {}).get("doc_type", "document")].append(i)
    groups: list[Group] = []
    rejected: list[int] = []
    for doc_type, indices in by_type.items():
        if doc_type == dom:
            continue
        if len(indices) >= 2:
            groups.append(Group(indices))
        else:
            rejected.extend(indices)

    by_entity: dict[str | None, list[int]] = defaultdict(list)
    for i in by_type[dom]:
        entities = entities_of(records[i], common)
        by_entity[entities[0] if entities else None].append(i)
    issuers = [idx for entity, idx in by_entity.items() if entity and len(idx) >= 2]
    if len(issuers) >= 2:
        parent = plural(dom)
        groups.extend(Group(idx, parent=parent) for idx in issuers)
        rest = [i for idx in by_entity.values() if idx not in issuers for i in idx]
        if rest:
            groups.append(Group(rest, name=parent))
    else:
        groups.append(Group(by_type[dom]))
    return groups, rejected


def _without_visuals(
    members: list[int], visuals: list[int], records: list[Record], common: set[str]
) -> tuple[list[Group], list[int]]:
    """Un groupe de documents ne garde pas une photo ou une image sans texte : rien ne l'y rattache.

    Leur texte d'embedding (« photo juillet 2025 ») est trop pauvre pour un thème. Le
    reste du groupe est affiné à nouveau : sans elles, un type peut y devenir dominant.
    """
    rest = [i for i in members if i not in visuals]
    groups, rejected = refine(rest, records, common) if len(rest) >= 2 else ([], rest)
    if len(visuals) >= 2:
        groups.append(Group(visuals))
    else:
        rejected.extend(visuals)
    return groups, rejected


def _assign_parents(groups: list[Group], records: list[Record], vectors: Vectors, threshold: float) -> None:
    """Un parent commun pour des groupes proches qui ont tous le même type dominant."""
    free = [g for g in groups if g.parent is None and g.name is None]
    if len(free) < 2:
        return
    centroids = _centroids(vectors, [g.members for g in free])
    labels = cluster(centroids, threshold)
    for label in set(labels):
        children = [free[k] for k in range(len(free)) if labels[k] == label]
        if len(children) < 2:
            continue
        types = {dominant_type([records[i] for i in g.members])[0] for g in children}
        shared = types.pop() if len(types) == 1 else None
        if shared:
            for g in children:
                g.parent = plural(shared)


def _name_groups(
    groups: list[Group], records: list[Record], common: set[str], namer: GroupNamer | None
) -> list[str]:
    names: list[str] = []
    to_ask: list[int] = []
    for k, group in enumerate(groups):
        members = [records[i] for i in group.members]
        if group.name:
            names.append(group.name)
            continue
        name, confident = name_group(members, records, common)
        names.append(name)
        if not confident and _has_content(members):  # sans contenu, le modèle inventerait
            to_ask.append(k)
    if namer and to_ask:
        answers = namer([[records[i] for i in groups[k].members] for k in to_ask])
        for k, answer in zip(to_ask, answers, strict=True):
            if answer:
                names[k] = sanitize(answer)
    return names


def _has_content(members: list[Record]) -> bool:
    return any(
        (r.extraction.get("text") or "").strip() or (r.fiche or {}).get("entities") for r in members
    )


# --------------------------------------------------------------------------
# Clustering
# --------------------------------------------------------------------------


def cluster(vectors: Vectors, threshold: float) -> np.ndarray:
    """Le groupe de chaque document : regroupement hiérarchique moyen, coupé aux fusions de distance
    cosinus inférieure à *threshold*.

    Mêmes groupes que `AgglomerativeClustering(metric="cosine", linkage="average",
    distance_threshold=threshold)` de scikit-learn, faits par le cœur natif (`core/src/cluster.rs`) :
    10 000 documents en quelques secondes et 400 Mo, sans matrice dense documents × vocabulaire.
    Un document sans aucun mot retenu (vecteur nul) reste seul.
    """
    if vectors.shape[0] < 2:
        return np.zeros(vectors.shape[0], dtype=int)
    if sparse.issparse(vectors):
        rows = sparse.csr_matrix(vectors, dtype=np.float64, copy=True)
        rows.sum_duplicates()  # colonnes triées et uniques, sur la copie
        labels = classeur_core.cluster_sparse(
            rows.data, rows.indices.astype(np.int64), rows.indptr.astype(np.int64), threshold
        )
    else:
        labels = classeur_core.cluster_dense(np.ascontiguousarray(vectors, dtype=np.float64), threshold)
    return np.asarray(labels, dtype=int)


def _centroids(vectors: Vectors, groups: list[list[int]]) -> Vectors:
    """Le vecteur moyen de chaque groupe, creux si les vecteurs le sont (même somme, ligne à ligne,
    que la moyenne dense de numpy)."""
    if not sparse.issparse(vectors):
        return np.stack([vectors[members].mean(axis=0) for members in groups])
    rows = sparse.csr_matrix(vectors)
    means = [sparse.csr_matrix(rows[members].sum(axis=0) / len(members)) for members in groups]
    return sparse.vstack(means, format="csr")


# --------------------------------------------------------------------------
# Nommage des dossiers
# --------------------------------------------------------------------------


def normalize_entity(name: str) -> str:
    return CIVILITY.sub("", name.strip())


def common_entities(records: list[Record]) -> set[str]:
    """Entités présentes partout : le propriétaire, sa ville...

    Fréquente ne suffit pas : l'émetteur de la moitié des documents (« Électra
    Énergie ») les nomme très bien. Est commune une entité fréquente qui apparaît
    dans au moins `COMMON_ENTITY_TYPES` types de documents différents.
    """
    if len(records) < 5:
        return set()
    counts: Counter[str] = Counter()
    types: dict[str, set[str]] = defaultdict(set)
    for record in records:
        fiche = record.fiche or {}
        for entity in {normalize_entity(e) for e in fiche.get("entities", [])}:
            counts[entity] += 1
            types[entity].add(fiche.get("doc_type", "document"))
    return {
        e
        for e, n in counts.items()
        if n / len(records) >= COMMON_ENTITY_SHARE and len(types[e]) >= COMMON_ENTITY_TYPES
    }


def entities_of(record: Record, common: set[str]) -> list[str]:
    seen: list[str] = []
    for entity in (record.fiche or {}).get("entities", []):
        entity = normalize_entity(entity)
        if entity and entity not in common and entity not in seen:
            seen.append(entity)
    return seen


def dominant_type(members: list[Record]) -> tuple[str | None, float]:
    counts = Counter((r.fiche or {}).get("doc_type", "document") for r in members)
    doc_type, n = counts.most_common(1)[0]
    share = n / len(members)
    return (doc_type if share >= DOMINANT and doc_type != "document" else None), share


def dominant_entity(members: list[Record], common: set[str], share: float = DOMINANT) -> str | None:
    counts: Counter[str] = Counter()
    rank: Counter[int] = Counter()  # à égalité, l'entité citée le plus tôt dans les fiches
    for record in members:
        for position, entity in enumerate(entities_of(record, common)):
            counts[entity] += 1
            rank[entity] += position
    if not counts:
        return None
    entity = min(counts, key=lambda e: (-counts[e], rank[e], e))
    return entity if counts[entity] / len(members) >= share else None


def frequent_entities(members: list[Record], common: set[str], share: float) -> list[str]:
    counts = Counter(e for r in members for e in set(entities_of(r, common)))
    return [e for e, n in counts.most_common() if n / len(members) >= share]


def distinctive_noun(members: list[Record], corpus: list[Record]) -> str | None:
    """Le nom propre présent dans tous les membres, de préférence dans leurs titres."""

    def nouns(record: Record) -> set[str]:
        fiche = record.fiche or {}
        text = f"{fiche.get('title', '')}\n{record.extraction.get('text') or ''}"
        text = ADDRESS.sub(" ", text)  # « 12 rue des Lilas » ne nomme pas un dossier
        return {w for w in PROPER_NOUN.findall(text) if w not in NOUN_STOP}

    in_all = set.intersection(*(nouns(r) for r in members)) if members else set()
    if not in_all:
        return None
    df = Counter(w for r in corpus for w in nouns(r) if w in in_all)
    titles = Counter(
        w for r in members for w in set(PROPER_NOUN.findall((r.fiche or {}).get("title", "")))
    )
    return max(in_all, key=lambda w: (titles[w], math.log(len(corpus) / df[w]), w))


def name_group(members: list[Record], corpus: list[Record], common: set[str]) -> tuple[str, bool]:
    """(nom du dossier, sûr). Un nom tiré d'un type commun est sûr ; le reste se discute."""
    dom_type, _ = dominant_type(members)
    entity = dominant_entity(members, common)
    if dom_type and entity:
        return f"{plural(dom_type)} {entity}", True
    if dom_type:
        return plural(dom_type), True
    noun = distinctive_noun(members, corpus)
    if noun:
        # « Atlas » -> « Projet Atlas » si une entité fréquente du groupe le contient
        for entity in frequent_entities(members, common, share=0.5):
            if noun in entity.split():
                return entity, False
        return noun, False
    return entity or MISC_FOLDER, False


def plural(doc_type: str) -> str:
    """« Documentations techniques », « Études de financement » : le nom et ses adjectifs
    s'accordent, pas le complément."""
    key = doc_type.lower()
    if key in PLURALS:
        return PLURALS[key]
    if doc_type.isupper():
        return doc_type
    words = doc_type.split(" ")
    cut = next(
        (k for k, w in enumerate(words) if w in COMPLEMENT_WORDS or w.startswith(("d'", "d’"))),
        len(words),
    )
    text = " ".join([_plural_word(w) for w in words[:cut]] + words[cut:])
    return text[0].upper() + text[1:]


def _plural_word(word: str) -> str:
    if word.endswith(("s", "x", "z")):
        return word
    if word.endswith(("au", "eu")):
        return word + "x"
    if word.endswith("al"):
        return word[:-2] + "aux"
    return word + "s"


# --------------------------------------------------------------------------
# Nommage des fichiers
# --------------------------------------------------------------------------


# Les styles de noms proposés à l'utilisateur ; « complet » est celui du plan proposé
NAME_STYLES = ("complet", "court", "sans_date", "date_a_la_fin", "original")


@dataclass(frozen=True)
class NameParts:
    """Les morceaux d'un nom de fichier, pour le recomposer dans un autre style."""

    date: str  # « 2025-01 », ou vide
    label: str  # « Facture Électra Énergie »
    kind_label: str  # « Facture » : le type seul
    stem: str  # le nom d'origine, sans extension
    extension: str
    keep: bool  # le nom d'origine compte (code, données) ou rien de fiable à dire : on le garde


def name_parts(record: Record, common: set[str]) -> NameParts:
    fiche = record.fiche or {}
    original = Path(record.path)
    extension = _extension(record, original)
    doc_type = fiche.get("doc_type") or "document"
    title = clean_title(fiche.get("title") or "")
    entities = entities_of(record, common)
    date = fiche.get("date") or ""
    keep = doc_type in KEEP_NAME_TYPES or (doc_type == "document" and not entities and not date)

    label_type = doc_type if doc_type.isupper() else doc_type[0].upper() + doc_type[1:]
    if doc_type == "photo":
        label = label_type = "Photo"
    elif doc_type.lower() in TITLE_TYPES and title:
        label = title if doc_type.lower() in title.lower() else f"{label_type} {title}"
    elif entities:
        entity = entities[0]
        label = entity if entity.lower().startswith(doc_type.lower()) else f"{label_type} {entity}"
    else:
        label = label_type
    return NameParts(date, label, label_type, original.stem, extension, keep)


def compose(parts: NameParts, style: str = "complet") -> str:
    """Le nom de fichier dans le style demandé ; ValueError si le style n'existe pas."""
    if style not in NAME_STYLES:
        raise ValueError(f"Style de nom inconnu : {style}")
    if parts.keep or style == "original":
        return parts.stem + parts.extension
    head = parts.kind_label if style == "court" else parts.label
    if not parts.date or style == "sans_date":
        stem = head
    elif style == "date_a_la_fin":
        stem = f"{head} {parts.date}"
    else:
        stem = f"{parts.date} {head}"
    return sanitize(stem) + parts.extension


def file_name(record: Record, common: set[str]) -> str:
    return compose(name_parts(record, common))


def clean_title(title: str) -> str:
    title = re.sub(r"^#+\s*|^feuille\s*:\s*", "", title.strip(), flags=re.I)
    if title.isupper():
        title = title.title()
    return title


def sanitize(stem: str) -> str:
    """Un nom valide partout : ni caractère interdit sous Windows, ni point ou espace final,
    ni nom réservé (« CON », « AUX », « COM1 »… : Windows refuse « con.pdf »)."""
    stem = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" .")
    stem = stem[:MAX_NAME].rstrip(" .") or "sans nom"
    return f"{stem}_" if stem.split(".")[0].upper() in WINDOWS_RESERVED else stem


def unique_name(name: str, used: set[str]) -> str:
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    candidate, n = name, 2
    while candidate.lower() in used:
        candidate = f"{stem} ({n}){dot}{ext}" if dot else f"{name} ({n})"
        n += 1
    used.add(candidate.lower())
    return candidate


def _extension(record: Record, original: Path) -> str:
    canonical = CANONICAL_EXTENSION.get(Kind(record.kind))
    if canonical and (record.ext_mismatch or not original.suffix):
        return canonical
    return original.suffix
