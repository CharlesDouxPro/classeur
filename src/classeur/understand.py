"""La « fiche » d'un document : type, titre, date, entités, résumé.

Deux moteurs, même sortie :

- `heuristic` : règles et expressions régulières. Aucun modèle, instantané,
  sert aux tests et au premier essai.
- `llm` : un petit modèle local (Qwen3 via MLX) en sortie JSON validée par
  Pydantic. Un document que le modèle rate retombe sur les règles.

Les entités peuvent en plus venir de GLiNER2 (le modèle d'extraction de
hudex-data), avec `--ner gliner`.
"""

from __future__ import annotations

import datetime
import json
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from classeur import llm as llm_mod
from classeur.filetypes import CODE_EXTENSIONS, DATA_EXTENSIONS
from classeur.scan import Record


class Fiche(BaseModel):
    doc_type: str = "document"
    title: str = ""
    date: str | None = None  # AAAA-MM-JJ ou AAAA-MM
    entities: list[str] = Field(default_factory=list)
    summary: str = ""

    @field_validator("date")
    @classmethod
    def _valid_date(cls, value: str | None) -> str | None:
        if value and re.fullmatch(r"(19|20)\d\d-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?", value):
            return value
        return None

    @field_validator("doc_type")
    @classmethod
    def _lower_type(cls, value: str) -> str:
        value = value.strip()
        return value if value.isupper() else value.lower() or "document"


Understander = Callable[[list[Record]], list[dict[str, Any]]]


# --------------------------------------------------------------------------
# Règles
# --------------------------------------------------------------------------

MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
}  # fmt: skip

# Ordre important : le premier qui correspond l'emporte.
DOC_TYPES: list[tuple[str, str]] = [
    ("bulletin de paie", r"bulletin de (paie|salaire)"),
    ("relevé de compte", r"relev[ée] de compte"),
    ("attestation", r"\battestation\b"),
    ("contrat", r"\bcontrat de (location|travail|bail)\b|\bbail\b"),
    ("devis", r"\bdevis\b"),
    ("facture", r"\bfacture\b"),
    ("billet", r"carte d.embarquement|billet (électronique|de train)|boarding pass"),
    ("confirmation de commande", r"confirmation de commande"),
    ("réservation", r"confirmation de réservation"),
    ("compte rendu", r"compte[- ]rendu|ordre du jour"),
    ("cahier des charges", r"cahier des charges"),
    ("recette", r"ingrédients|préchauffer le four|\bg de farine\b|\bpâte à\b"),
    ("CV", r"\bcurriculum\b|expérience\s*:(?s:.*)formation\s*:"),
    ("itinéraire", r"(?m)^#+\s*(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|jour \d)"),
    ("notes", r"\A[^\n]*\bnotes\b"),
    ("budget", r"\bbudget\b"),
]
KIND_TYPES = {"pptx": "présentation", "xlsx": "tableur"}
# Le format décide, quoi qu'en dise le contenu : un CSV qui parle d'un ministère reste
# des données, un script qui cite Anthropic reste du code. Ces fichiers gardent leur nom.
FORMAT_TYPES = {ext: "données" for ext in DATA_EXTENSIONS} | {ext: "code" for ext in CODE_EXTENSIONS}
# Types tranchés sans modèle : une photo d'appareil, une image sans texte utile.
MODEL_FREE_TYPES = {"photo", "image"}
MIN_IMAGE_TEXT = 120  # en dessous, le texte d'une image (logo, image générée) ne dit rien d'utile
MIN_YEAR = 1970  # avant, c'est une date de naissance plutôt que celle du document

DATE_FULL = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d\d)\b")
DATE_ISO = re.compile(r"\b((?:19|20)\d\d)-(\d{2})-(\d{2})\b")
DATE_WORDS = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(MONTHS) + r")\s+((?:19|20)\d\d)\b", re.I)
DATE_MONTH = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+((?:19|20)\d\d)\b", re.I)

ENTITY_STOP = {
    "Date", "Total", "Montant", "Facture", "Objet", "Période", "Référence", "Merci", "Le", "La",
    "Les", "Un", "Une", "Nous", "Vol", "Départ", "Arrivée", "Passager", "Titulaire", "Salarié",
    "Employeur", "Client", "Lot", "Contacts", "Décisions", "Risques", "Prochain", "Participants",
    "Ingrédients", "Préparation", "Pour", "Formation", "Expérience", "Compétences", "Langues",
    "Bonjour", "Fait", "Prélèvement", "Consommation", "Abonnement", "Offre", "Options",
}  # fmt: skip
# Noms propres sur une seule ligne : « Librairie Pages d'Or », « Plomberie Durand & Fils »
_WORD = r"[A-ZÉÈÀÂÎÔÛ][\w'’-]+"
_SEP = r"(?:[ \t]+(?:de|du|des|la|le|&)[ \t]+|[ \t]+d['’]|[ \t]+)"
CAPITALIZED = re.compile(r"\b(" + _WORD + r"(?:" + _SEP + _WORD + r"){1,3})")
LEGAL_SUFFIX = re.compile(
    r"[ \t]+(SAS|SARL|SA|SASU|EURL|SNC|Inc|Ltd|GmbH|S\.A\.S|S\.A\.R\.L|S\.A)\.?$"
)
# Identifiant plutôt que nom : lettres et chiffres mêlés, sans espace (« HUggjV2bN7OyH7uh2w »)
ID_LIKE = re.compile(r"^(?=.*\d)(?=.*[^\W\d_])[\w-]{8,}$")
# Adresse ou numéro de référence plutôt que nom : « Rue Réaumur », « Numéro D-2026-112 »
ADDRESS_START = re.compile(
    r"^(rue|avenue|av\.|boulevard|bd|place|quai|chemin|allée|impasse|cours|route)\b", re.I
)
REFERENCE = re.compile(r"\d{3,}-\d|\d-\d{3,}|^(numéro|n°|réf\.?|référence)\b", re.I)
MAX_ENTITIES = 3
MAX_ENTITY_CHARS = 60
MAX_ENTITY_WORDS = 8


def heuristic_fiche(record: Record) -> Fiche:
    ext = record.extraction
    text: str = ext.get("text") or ""
    meta = ext.get("meta") or {}
    head = text[:1500]

    if ext.get("is_generated"):
        # Une affiche ou un plan dessinés par une IA ne sont pas des rapports : ce sont des visuels
        return finalize(record, Fiche(doc_type="image", date=meta.get("date")))
    if ext.get("is_photo"):
        return finalize(record, Fiche(doc_type="photo", title="Photo", date=meta.get("date")))
    if record.kind == "image" and len(text.strip()) < MIN_IMAGE_TEXT:
        return finalize(record, Fiche(doc_type="image", date=meta.get("date")))

    doc_type = next(
        (name for name, pattern in DOC_TYPES if re.search(pattern, head, re.I)),
        KIND_TYPES.get(record.kind, "document"),
    )
    lines = [line.strip(" #-") for line in text.splitlines() if len(line.strip(" #-")) > 3]
    meta_title = meta.get("title")
    if meta_title and meta_title == record.name.rsplit(".", 1)[0]:
        meta_title = None  # titre par défaut = nom du fichier : sans intérêt
    title = meta_title or (lines[0][:80] if lines else record.name)
    date = find_date(text)
    if date is None and record.kind == "image":  # seules les dates EXIF sont fiables
        date = meta.get("date")
    fiche = Fiche(
        doc_type=doc_type,
        title=title,
        date=date,
        entities=find_entities(text),
        summary=" ".join(text.split())[:240],
    )
    return finalize(record, fiche)


def find_date(text: str) -> str | None:
    """La plus ancienne date complète plausible du texte, sinon le premier « mois année » plausible."""
    found: list[str] = []
    for m in DATE_FULL.finditer(text):
        day, month, year = int(m[1]), int(m[2]), int(m[3])
        if 1 <= month <= 12 and 1 <= day <= 31:
            found.append(f"{year}-{month:02d}-{day:02d}")
    found += [f"{m[1]}-{m[2]}-{m[3]}" for m in DATE_ISO.finditer(text)]
    found += [f"{m[3]}-{MONTHS[m[2].lower()]:02d}-{int(m[1]):02d}" for m in DATE_WORDS.finditer(text)]
    plausible = [d for d in found if plausible_date(d)]
    if plausible:
        return min(plausible)
    months = (f"{m[2]}-{MONTHS[m[1].lower()]:02d}" for m in DATE_MONTH.finditer(text))
    return next((d for d in months if plausible_date(d)), None)


def plausible_date(value: str) -> bool:
    """Ni avant 1970 (une date de naissance), ni dans le futur (une échéance de prêt)."""
    today = datetime.date.today().isoformat()
    return int(value[:4]) >= MIN_YEAR and value <= today[: len(value)]


def find_entities(text: str, limit: int = 3) -> list[str]:
    """Organisations et noms propres saillants : en-têtes en capitales, puis noms récurrents."""
    counts: Counter[str] = Counter()
    for line in text.splitlines()[:6]:  # en-tête de document en capitales : ÉLECTRA ÉNERGIE
        line = line.split("–")[0].split(" - ")[0].strip()
        if (
            3 < len(line) < 40
            and line.isupper()
            and not any(c.isdigit() for c in line)
            and not any(re.search(pattern, line, re.I) for _, pattern in DOC_TYPES)
        ):
            counts[line.title()] += 3
    for m in CAPITALIZED.finditer(text):
        name = LEGAL_SUFFIX.sub("", m[1].strip())
        first = name.split()[0]
        if first in ENTITY_STOP or name.isupper() or " " not in name:
            continue
        counts[name] += 1
    return [name for name, _ in counts.most_common(limit)]


def heuristic(records: list[Record]) -> list[dict[str, Any]]:
    return [heuristic_fiche(r).model_dump() for r in records]


def finalize(record: Record, fiche: Fiche) -> Fiche:
    """Ce que le fichier impose, quel que soit le moteur qui a fait la fiche.

    Le type du format (données, code), « photo » réservé aux images d'appareil, une
    image générée par IA qui reste une image (ses mots ne sont pas des entités), une
    date plausible, des entités qui sont des noms.
    """
    doc_type = format_type(record) or fiche.doc_type
    if doc_type == "photo" and not record.extraction.get("is_photo"):
        doc_type = "image"
    generated = bool(record.extraction.get("is_generated"))
    if generated:
        doc_type = "image"
    date = fiche.date if fiche.date and plausible_date(fiche.date) else None
    entities = [] if generated else clean_entities(fiche.entities)
    return fiche.model_copy(update={"doc_type": doc_type, "date": date, "entities": entities})


def format_type(record: Record) -> str | None:
    if record.kind != "text":
        return None
    return FORMAT_TYPES.get(Path(record.path).suffix.lower())


def clean_entities(entities: list[str], limit: int = MAX_ENTITIES) -> list[str]:
    """Les entités qui sont des noms, sans suffixe juridique ni doublon."""
    kept: list[str] = []
    for entity in entities:
        name = LEGAL_SUFFIX.sub("", entity.strip()).strip(" ,;")
        if is_name(name) and name not in kept:
            kept.append(name)
    return kept[:limit]


def is_name(name: str) -> bool:
    """Faux pour un identifiant, une clé JSON, un domaine, une phrase."""
    if not 2 <= len(name) <= MAX_ENTITY_CHARS or len(name.split()) > MAX_ENTITY_WORDS:
        return False
    if name[0].isdigit() or any(c in name for c in "_/\\@{}[]<>=|"):
        return False
    if ID_LIKE.match(name) or (" " not in name and name.count(".") >= 2):
        return False
    if ADDRESS_START.match(name) or REFERENCE.search(name):
        return False
    # Que des minuscules (« project », « g.co ») : une clé ou un mot courant. Sans casse (CJK) : gardé.
    return not (name == name.lower() and name != name.upper())


# --------------------------------------------------------------------------
# GLiNER2 (entités)
# --------------------------------------------------------------------------

GLINER_MODEL = "fastino/gliner2.5-multi-v1"
# Par ordre de priorité pour nommer : le projet, puis l'organisation, puis le lieu.
# Libellés en anglais : ils donnent les mêmes résultats que le français sur nos
# essais, et ce sont ceux de l'entraînement du modèle.
GLINER_LABELS = ["project", "organization", "company", "location"]


def gliner_entities(found: dict[str, list[Any]], limit: int = 3) -> list[str]:
    """Les entités GLiNER par priorité de libellé, sans les adresses ni les codes."""
    names: list[str] = []
    for label in GLINER_LABELS:
        for item in found.get(label, []):
            name = (item if isinstance(item, str) else item.get("text", "")).strip()
            if name.isupper():
                name = name.title()  # AIR AZUR -> Air Azur
            if len(name) < 4 or any(c.isdigit() for c in name):
                continue  # « LIS », « 8 avenue des Volts »
            if name not in names:
                names.append(name)
    return clean_entities(names, limit)


def with_gliner(base: Understander) -> Understander:
    """Remplace les entités de *base* par celles de GLiNER2 (déjà en cache local).

    Chargé comme dans hudex-data, par `AutoExtractor` : le modèle a une architecture
    « boundary » que `GLiNER2.from_pretrained` ne sait pas lire.
    """

    def run(records: list[Record]) -> list[dict[str, Any]]:
        from gliner2 import AutoExtractor

        model = AutoExtractor.from_pretrained(GLINER_MODEL, map_location="cpu")
        fiches = base(records)
        for record, fiche in zip(records, fiches, strict=True):
            text = (record.extraction.get("text") or "")[:2000]
            if not text:
                continue
            found = model.extract_entities(text, GLINER_LABELS).get("entities", {})
            entities = gliner_entities(found)
            if entities:
                fiche["entities"] = entities
        return fiches

    return run


# --------------------------------------------------------------------------
# Petit modèle de langage local (MLX sur Mac, llama.cpp ailleurs : voir llm.py)
# --------------------------------------------------------------------------

FICHE_MAX_TOKENS = 300
FOLDER_NAME_MAX_TOKENS = 20

SYSTEM_PROMPT = (
    "Tu aides à ranger les documents d'un ordinateur. Tu lis un extrait de document "
    "et tu rends uniquement un objet JSON, sans texte autour."
)
USER_PROMPT = """Nom du fichier : {name}
Format : {kind}
Extrait :
\"\"\"
{text}
\"\"\"

Rends ce JSON :
{{"doc_type": "le type du document, choisi dans cette liste : {types} ; seulement si aucun ne convient, un autre type générique de 1 à 2 mots",
 "title": "titre court et précis, 3 à 8 mots",
 "date": "date principale AAAA-MM-JJ ou AAAA-MM, seulement si elle est écrite dans l'extrait ; sinon null",
 "entities": ["jusqu'à 3 organisations, projets ou lieux, écrits exactement comme dans l'extrait ; en premier l'organisation qui a émis le document ou le projet dont il parle ; jamais le destinataire ni une adresse"],
 "summary": "une phrase"}}"""

# Types canoniques : le modèle choisit dans cette liste, et ses variantes y sont ramenées
# (« facture électricité » -> facture), pour que les documents d'un même type se regroupent.
CANONICAL_TYPES = [
    "facture", "bulletin de paie", "relevé de compte", "attestation", "contrat", "devis",
    "billet", "réservation", "confirmation de commande", "compte rendu", "cahier des charges",
    "présentation", "budget", "notes", "itinéraire", "recette", "CV", "courrier", "rapport",
    "données",
]  # fmt: skip  (pas « photo » : une photo d'appareil ne passe jamais par le modèle)
TYPE_SYNONYMS = {
    "curriculum vitae": "CV",
    "bulletin de salaire": "bulletin de paie",
    "fiche de paie": "bulletin de paie",
    "relevé bancaire": "relevé de compte",
    "confirmation de réservation": "réservation",
    "lettre": "courrier",
    "carte d'embarquement": "billet",
}


def canonical_type(doc_type: str) -> str:
    """Ramène « facture électricité » à « facture », « curriculum vitae » à « CV »."""
    value = doc_type.strip().lower()
    for synonym, canonical in TYPE_SYNONYMS.items():
        if value.startswith(synonym):
            return canonical
    for canonical in sorted(CANONICAL_TYPES, key=len, reverse=True):
        if value == canonical.lower() or value.startswith(canonical.lower() + " "):
            return canonical
    return doc_type.strip()


def llm() -> Understander:
    def run(records: list[Record]) -> list[dict[str, Any]]:
        chat = llm_mod.load_chat()
        fiches = []
        for record in records:
            fallback = heuristic_fiche(record)
            text = (record.extraction.get("text") or "")[:3000]
            if fallback.doc_type in MODEL_FREE_TYPES or not text:
                fiches.append(fallback.model_dump())
                continue
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": USER_PROMPT.format(
                        name=record.name,
                        kind=record.kind,
                        text=text,
                        types=", ".join(CANONICAL_TYPES),
                    ),
                },
            ]
            output = chat(messages, FICHE_MAX_TOKENS)
            fiches.append(finalize(record, parse_fiche(output, fallback, text)).model_dump())
        return fiches

    return run


def parse_fiche(output: str, fallback: Fiche, text: str) -> Fiche:
    """La fiche JSON du modèle, corrigée par ce que dit vraiment le texte.

    - La date des règles l'emporte : elle est lue dans le texte, celle du modèle
      peut être inventée. Celle du modèle n'est gardée que si son année y figure.
    - Les entités reprennent la graphie du texte (le modèle les met en minuscules).
    """
    match = re.search(r"\{.*\}", output, re.S)
    if not match:
        return fallback
    try:
        fiche = Fiche.model_validate(json.loads(match[0]))
    except (json.JSONDecodeError, ValidationError):
        return fallback
    model_date = fiche.date if fiche.date and fiche.date[:4] in text and plausible_date(fiche.date) else None
    date = fallback.date or model_date
    entities = clean_entities([_as_written(entity, text) for entity in fiche.entities])
    title = _restore_case(fiche.title, text)
    return fiche.model_copy(
        update={
            "doc_type": canonical_type(fiche.doc_type),
            "date": date,
            "entities": entities or fallback.entities,
            "title": title[:1].upper() + title[1:],
        }
    )


def _restore_case(title: str, text: str) -> str:
    """Remet les majuscules des noms propres que le modèle a écrits en minuscules."""

    def fix(match: re.Match[str]) -> str:
        word = match[0]
        found = re.findall(rf"\b{re.escape(word)}\b", text, re.I)
        # Nom propre : jamais écrit en minuscules dans le texte (« Lisbonne », pas « mars »)
        written = [w for w in found if not w.isupper()]
        if written and all(w[:1].isupper() for w in written):
            return written[0]
        return word

    return re.sub(r"\b[\w’'-]{3,}\b", fix, title)


def _as_written(entity: str, text: str) -> str:
    """*entity* avec la casse qu'elle a dans *text*, si elle y figure."""
    match = re.search(re.escape(entity.strip()), text, re.I)
    if not match:
        return entity.strip()
    found = match[0]
    return found.title() if found.isupper() else found


# --------------------------------------------------------------------------
# Noms de dossiers thématiques (LLM)
# --------------------------------------------------------------------------

GROUP_PROMPT = """Ces documents sont rangés ensemble dans un même dossier :
{items}

Donne un nom de dossier court (1 à 3 mots, en français, majuscule initiale) qui dit ce
qu'ils ont en commun, comme on le ferait soi-même : par exemple « Logement »,
« Voyage à Lisbonne », « Projet Atlas », « Impôts », « Santé ».
Pas de date, pas de nom de personne. Réponds seulement par le nom."""


def llm_group_namer() -> Callable[[list[list[Record]]], list[str | None]]:
    """Nomme les groupes sans type commun (« Logement » plutôt que « Lilas »)."""

    def run(groups: list[list[Record]]) -> list[str | None]:
        chat = llm_mod.load_chat()
        names: list[str | None] = []
        for members in groups:
            items = "\n".join(
                f"- {(r.fiche or {}).get('doc_type', 'document')} : {(r.fiche or {}).get('title', r.name)}"
                f" ({', '.join((r.fiche or {}).get('entities', [])[:2])})"
                for r in members[:12]
            )
            messages = [{"role": "user", "content": GROUP_PROMPT.format(items=items)}]
            names.append(clean_folder_name(chat(messages, FOLDER_NAME_MAX_TOKENS), members))
        return names

    return run


MAX_FOLDER_NAME = 40
MAX_ACRONYM = 4  # « IA », « RH », « BTP » restent en capitales


def clean_folder_name(answer: str, members: list[Record]) -> str | None:
    """La réponse du modèle en nom de dossier : première ligne, sans guillemets ni gras."""
    name = answer.strip().splitlines()[0].strip(" «»\"'.*") if answer.strip() else ""
    if name.isupper() and len(name) > MAX_ACRONYM:  # « PROJET ATLAS » -> « Projet Atlas »
        name = name.lower()
    # « voyage à lisbonne » -> « Voyage à Lisbonne ». D'abord les entités, qui sont des noms
    # propres ; puis les titres et le texte, où un mot ne prend la majuscule que s'il l'a
    # partout (« l'atlas » quelque part : « atlas » reste tel quel)
    fiches = [r.fiche or {} for r in members]
    entities = " ".join(e for f in fiches for e in f.get("entities", []))
    written = " ".join(
        [f.get("title") or "" for f in fiches] + [r.extraction.get("text") or "" for r in members]
    )
    name = _restore_case(_restore_case(name, entities), written)
    name = name[:1].upper() + name[1:]
    return name if 0 < len(name) <= MAX_FOLDER_NAME else None
