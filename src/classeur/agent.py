"""L'agent classeur : une demande en français devient quelques retouches du plan, à confirmer.

Un petit modèle (Qwen3.5-0.8B quantifié, ~530 Mo) tourne sur l'ordinateur avec llama.cpp :
rien ne part sur Internet. Il est bien moins fort qu'un grand assistant en ligne, alors on ne
lui laisse que des choix simples :

- la demande est d'abord lue par du code (agent_request.py) : seuls les dossiers qu'elle nomme
  et les numéros de fichiers qu'elle cite lui sont proposés ; une mise en forme ou une
  suppression est refusée sans lui ;
- sa réponse est contrainte par un schéma JSON construit pour chaque demande : ces dossiers et
  les numéros de la sélection (au plus `MAX_SELECTION`) y forment des listes fermées, les
  opérations aussi, `MAX_ACTIONS` actions au plus ; un nom qu'il écrit doit venir de la demande ;
- ce qu'il ne sait pas faire, il le refuse avec une raison prise dans une liste fermée ; le
  texte montré à l'utilisateur est écrit ici, jamais par le modèle ;
- chaque action passe par la même validation que le glisser-déposer (`draft.parse_edit` puis
  `draft.apply_edit` sur une copie), et rien ne change sans un clic sur « Appliquer au plan ».

Les noms des champs suivent la phrase française (« regroupe A avec B », « mets le dossier A
dans B ») : avec « source » et « cible », le petit modèle inversait les deux dossiers.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from classeur import agent_request as request_mod
from classeur import draft as draft_mod
from classeur.agent_request import Reading
from classeur.draft import Draft, DraftError

logger = logging.getLogger(__name__)

MAX_SELECTION = 20  # « ceci » veut dire la sélection : jamais de recherche parmi des centaines de fichiers
MAX_ACTIONS = 5
MAX_REQUEST_CHARS = 300
FOLDER_NAME_CHARS = 60
FILE_NAME_CHARS = 100
ANSWER_TOKENS = 320
CONTEXT_TOKENS = 4096

REFUSALS = {
    "mise_en_forme": (
        "Un nom de fichier n'a pas de mise en forme : ni gras, ni couleur, ni police. "
        "classeur peut mettre la date au début, à la fin, ou l'enlever : choisis dans « Noms »."
    ),
    "suppression": (
        "classeur ne supprime jamais rien : il range et renomme. Regroupe ce que tu veux jeter "
        "dans un dossier, puis supprime-le toi-même après le rangement."
    ),
    "pas_compris": (
        "L'agent n'a pas compris. Essaie avec des mots simples : « mets ces fichiers dans Impôts », "
        "« regroupe Banque avec Finances », « renomme le dossier Divers en Archives »."
    ),
}
STYLE_LABELS = {
    "complet": "date, type et nom (2025-01 Facture Électra Énergie)",
    "court": "date et type (2025-01 Facture)",
    "sans_date": "sans date (Facture Électra Énergie)",
    "date_a_la_fin": "date à la fin (Facture Électra Énergie 2025-01)",
    "original": "noms d'origine",
}
# Les styles tels que le modèle les choisit : « date_au_debut » lui parle mieux que « complet »
STYLE_CHOICES = {
    "date_au_debut": "complet",
    "complet": "complet",
    "court": "court",
    "sans_date": "sans_date",
    "date_a_la_fin": "date_a_la_fin",
    "original": "original",
}
# Dossiers que la demande doit nommer pour chaque opération sur les dossiers
FOLDERS_NEEDED = {"deplacer": 1, "renommer_dossier": 1, "regrouper": 2, "ranger_dossier": 2}
# Opérations sur deux dossiers : le premier nommé par la phrase, puis le second (« regroupe A avec B »)
PAIRED = {"regrouper": "avec", "ranger_dossier": "dans"}
MAX_PAIRED_FOLDERS = 8  # 28 paires au plus dans le schéma
PLACING_OPS = frozenset({"deplacer", "nouveau_dossier", "laisser"})  # un fichier n'a qu'une place

# (messages au format chat, schéma JSON de la réponse, jetons au plus) -> réponse du modèle
AgentChat = Callable[[list[dict[str, str]], dict[str, Any], int], str]


class AgentError(ValueError):
    """Une demande refusée avant d'interroger le modèle, avec un message à montrer tel quel."""


class AgentUnavailable(RuntimeError):
    """Le moteur de l'agent (llama.cpp) manque dans cette version de classeur."""


# --------------------------------------------------------------------------
# La réponse du modèle : une liste fermée d'actions
# --------------------------------------------------------------------------


class _Action(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Files = Literal["tous"] | Annotated[list[int], Field(min_length=1, max_length=MAX_SELECTION)]
Name = Annotated[str, Field(min_length=1, max_length=FILE_NAME_CHARS)]


class Deplacer(_Action):
    op: Literal["deplacer"]
    fichiers: Files
    dossier: str


class NouveauDossier(_Action):
    op: Literal["nouveau_dossier"]
    fichiers: Files
    nom: Name


class Laisser(_Action):
    op: Literal["laisser"]
    fichiers: Files


class Regrouper(_Action):
    op: Literal["regrouper"]
    dossier: str
    avec: str


class RangerDossier(_Action):
    op: Literal["ranger_dossier"]
    dossier: str
    dans: str


class RenommerDossier(_Action):
    op: Literal["renommer_dossier"]
    dossier: str
    nom: Name


class RenommerFichier(_Action):
    op: Literal["renommer_fichier"]
    fichier: int
    nom: Name


class StyleNoms(_Action):
    op: Literal["style_noms"]
    style: Literal["date_au_debut", "complet", "court", "sans_date", "date_a_la_fin", "original"]


class Refuser(_Action):
    op: Literal["refuser"]
    raison: Literal["mise_en_forme", "suppression", "pas_compris"]


Action = Annotated[
    Deplacer | NouveauDossier | Laisser | Regrouper | RangerDossier | RenommerDossier | RenommerFichier | StyleNoms
    | Refuser,
    Field(discriminator="op"),
]  # fmt: skip
ACTIONS = TypeAdapter(Annotated[list[Action], Field(min_length=1, max_length=MAX_ACTIONS)])
FILE_OPS = frozenset({"deplacer", "nouveau_dossier", "laisser", "renommer_fichier"})


@dataclass(frozen=True)
class Context:
    """Ce que voit le modèle : les dossiers du plan et les fichiers choisis, numérotés à partir de 1."""

    folders: tuple[tuple[str, int], ...]  # (chemin, nombre de fichiers)
    files: tuple[tuple[str, str], ...]  # (nom, dossier ; "" pour un fichier laissé à sa place)

    @property
    def folder_paths(self) -> tuple[str, ...]:
        return tuple(path for path, _ in self.folders)


@dataclass(frozen=True)
class Proposal:
    """Ce que l'agent propose : des retouches déjà vérifiées, à appliquer d'un clic, ou un refus."""

    edits: tuple[dict[str, Any], ...]
    lines: tuple[str, ...]  # ce que fait chaque retouche, écrit ici
    refusal: str | None = None  # clé de REFUSALS

    def as_dict(self) -> dict[str, Any]:
        return {
            "lines": list(self.lines),
            "refusal": self.refusal,
            "message": REFUSALS[self.refusal] if self.refusal else None,
        }


# --------------------------------------------------------------------------
# De la demande à la proposition
# --------------------------------------------------------------------------


def propose(chat: AgentChat, draft: Draft, selected: Any, request: Any) -> Proposal:
    """La proposition de l'agent pour *request* sur *draft* ; AgentError si la demande est invalide."""
    text = clean_request(request)
    ids = check_selection(draft, selected)
    return to_proposal(draft, ids, decide(chat, context_for(draft, ids), text))


def decide(chat: AgentChat, context: Context, text: str) -> tuple[_Action, ...]:
    """Les actions pour la demande *text* : refusée par le code, ou choisies par le modèle et vérifiées."""
    reading = request_mod.read(text, context.folder_paths, len(context.files))
    if reading.refusal:
        return (Refuser(op="refuser", raison=reading.refusal),)
    return read_answer(chat(messages(context, reading), schema(context, reading), ANSWER_TOKENS), context, reading)


def clean_request(request: Any) -> str:
    text = " ".join(request.split()) if isinstance(request, str) else ""
    if not text:
        raise AgentError("Écris ce que l'agent doit changer dans le plan.")
    if len(text) > MAX_REQUEST_CHARS:
        raise AgentError(f"Demande trop longue : {MAX_REQUEST_CHARS} caractères au plus, une chose à la fois.")
    return text


def check_selection(draft: Draft, selected: Any) -> tuple[int, ...]:
    if not isinstance(selected, list | tuple) or any(type(i) is not int for i in selected):
        raise AgentError("Sélection illisible : choisis à nouveau les fichiers.")
    ids = tuple(dict.fromkeys(selected))
    if len(ids) > MAX_SELECTION:
        raise AgentError(f"Choisis au plus {MAX_SELECTION} fichiers pour parler à l'agent.")
    if any(not 0 <= i < len(draft.entries) for i in ids):
        raise AgentError("Fichier introuvable dans le plan : relance l'analyse.")
    return ids


def context_for(draft: Draft, ids: Sequence[int]) -> Context:
    entries = [draft.entries[i] for i in ids]
    files = tuple((PurePosixPath(e.src).name, "") if e.kept else (e.name, e.folder) for e in entries)
    return Context(folders=tuple(draft_mod.folders(draft)), files=files)


def read_answer(answer: str, context: Context, reading: Reading) -> tuple[_Action, ...]:
    """Les actions du modèle, vérifiées contre la demande et le contexte ; un refus « pas_compris » sinon."""
    try:
        raw = json.loads(answer)
        actions = ACTIONS.validate_python(raw.get("actions") if isinstance(raw, dict) else None)
    except (json.JSONDecodeError, ValidationError) as error:
        logger.info("Réponse de l'agent illisible : %s", str(error)[:200])
        return (Refuser(op="refuser", raison="pas_compris"),)
    grounded = (_grounded(action, context, reading) for action in actions)
    kept = tuple(action for action in grounded if action is not None and _fits(action, context, reading))
    if _contradicts(kept, len(context.files)):
        logger.info("Réponse de l'agent contradictoire : un fichier envoyé à deux places")
        return (Refuser(op="refuser", raison="pas_compris"),)
    return kept or (Refuser(op="refuser", raison="pas_compris"),)


def to_proposal(draft: Draft, ids: Sequence[int], actions: Sequence[_Action]) -> Proposal:
    """Chaque action essayée sur une copie du brouillon : on ne garde que celles qui s'appliquent."""
    current, edits, lines = draft, [], []
    refusal: str | None = None
    renamed: dict[str, str] = {}  # dossier d'avant -> dossier d'après, pour les actions suivantes
    for action in actions:
        if isinstance(action, Refuser):
            refusal = refusal or action.raison
            continue
        edit = _edit(action, ids, renamed)
        try:
            after = draft_mod.apply_edit(current, draft_mod.parse_edit(edit))
        except DraftError as error:
            logger.info("Action de l'agent écartée (%s) : %s", action.op, error)
            continue
        if after == current:
            continue
        lines.append(describe(action, edit, current, after))
        edits.append(edit)
        renamed.update(_moved_folder(action, edit, current, after))
        current = after
    if not edits and refusal is None:
        refusal = "pas_compris"
    return Proposal(edits=tuple(edits), lines=tuple(lines), refusal=refusal)


def apply_all(draft: Draft, edits: Sequence[dict[str, Any]]) -> Draft:
    """Les retouches d'une proposition, d'un bloc ; DraftError si le plan a changé entre-temps."""
    for edit in edits:
        draft = draft_mod.apply_edit(draft, draft_mod.parse_edit(edit))
    return draft


# --------------------------------------------------------------------------
# Ce que reçoit le modèle
# --------------------------------------------------------------------------

INSTRUCTIONS = """Tu es l'agent de classeur, une application qui range des fichiers. classeur a proposé un plan : des dossiers, et des fichiers à y ranger. Tu transformes la demande de l'utilisateur en actions sur ce plan. Tu réponds en JSON.

Actions :
- deplacer : mettre des fichiers choisis dans un dossier nommé par la demande.
- nouveau_dossier : mettre des fichiers choisis dans un nouveau dossier ; « nom » est son nom, pris dans la demande.
- laisser : laisser des fichiers choisis là où ils sont aujourd'hui, sans les ranger.
- regrouper : vider « dossier » dans « avec ». Le premier disparaît, ses fichiers vont dans le second.
- ranger_dossier : mettre « dossier » à l'intérieur de « dans », comme sous-dossier.
- renommer_dossier : donner un nouveau « nom » à « dossier ».
- renommer_fichier : donner un nouveau « nom » au fichier numéro « fichier », sans extension.
- style_noms : la façon de nommer tous les fichiers : date_au_debut (date, type et nom), court (date et type), sans_date, date_a_la_fin, original (noms d'origine).
- refuser : quand aucune action ne convient. « raison » : mise_en_forme (gras, couleur, police : un nom de fichier n'a pas de mise en forme), suppression (classeur ne supprime jamais rien), pas_compris (tout le reste).

Règles :
- « ceci », « ça », « ces fichiers », « les », « le », « ce fichier » parlent des fichiers choisis, pas des dossiers.
- « fichiers » vaut "tous" pour tous les fichiers choisis, sinon la liste de leurs numéros.
- Garde l'ordre de la phrase : « regroupe A avec B » donne dossier A, avec B ; « mets le dossier A dans B » donne dossier A, dans B.
- Une action par chose demandée, pas plus."""

EXAMPLE_CONTEXT = Context(
    folders=(("Banque", 3), ("Maison", 4), ("Maison/Travaux", 2), ("Voitures", 2)),
    files=(("devis-toiture.pdf", "Maison"), ("facture-garage.pdf", "Voitures")),
)
EXAMPLES: tuple[tuple[str, list[dict[str, Any]]], ...] = (
    ("mets ces fichiers dans Travaux", [{"op": "deplacer", "fichiers": "tous", "dossier": "Maison/Travaux"}]),
    ("range le devis dans Banque", [{"op": "deplacer", "fichiers": [1], "dossier": "Banque"}]),
    ("regroupe Voitures avec Maison", [{"op": "regrouper", "dossier": "Voitures", "avec": "Maison"}]),
    ("mets le dossier Voitures dans Maison", [{"op": "ranger_dossier", "dossier": "Voitures", "dans": "Maison"}]),
    ("crée un dossier Assurances pour le fichier 2",
     [{"op": "nouveau_dossier", "fichiers": [2], "nom": "Assurances"}]),
    ("renomme Banque en Comptes et ne range pas le 1",
     [{"op": "renommer_dossier", "dossier": "Banque", "nom": "Comptes"}, {"op": "laisser", "fichiers": [1]}]),
    ("renomme le 1 en Devis toiture", [{"op": "renommer_fichier", "fichier": 1, "nom": "Devis toiture"}]),
    ("garde-les où ils sont", [{"op": "laisser", "fichiers": "tous"}]),
    ("des noms sans la date", [{"op": "style_noms", "style": "sans_date"}]),
    ("réserve-moi un train", [{"op": "refuser", "raison": "pas_compris"}]),
)  # fmt: skip


def messages(context: Context, reading: Reading) -> list[dict[str, str]]:
    """Consignes, exemples (toujours les mêmes : le modèle garde ce début en mémoire), puis la demande."""
    chat = [{"role": "system", "content": INSTRUCTIONS}]
    for example, actions in EXAMPLES:
        shown = request_mod.read(example, EXAMPLE_CONTEXT.folder_paths, len(EXAMPLE_CONTEXT.files))
        chat.append({"role": "user", "content": _prompt(EXAMPLE_CONTEXT, shown)})
        chat.append({"role": "assistant", "content": json.dumps({"actions": actions}, ensure_ascii=False)})
    chat.append({"role": "user", "content": _prompt(context, reading)})
    return chat


def _prompt(context: Context, reading: Reading) -> str:
    """Les fichiers choisis, les dossiers que la demande nomme (les seuls permis), puis la demande."""
    counts = dict(context.folders)
    folders = "\n".join(f"- {_plain(path)} ({counts[path]})" for path in reading.folders)
    files = "\n".join(
        f"{i}. {_plain(name)} ({f'dans {_plain(folder)}' if folder else 'reste à sa place'})"
        for i, (name, folder) in enumerate(context.files, 1)
    )
    return (
        f"Fichiers choisis :\n{files or '(aucun)'}\nDossiers nommés dans la demande :\n{folders or '(aucun)'}\n"
        f"Demande : {_plain(reading.text)}"
    )


# Les jetons spéciaux du modèle s'écrivent entre chevrons (« <|im_start|> », « <think> ») : un nom de
# fichier qui en contient serait lu comme une consigne. Des chevrons d'aspect proche, et pas de
# caractères de contrôle : le modèle ne lit que du texte.
_PLAIN = {ord("<"): "‹", ord(">"): "›", **{code: " " for code in (*range(32), 127)}}


def _plain(text: str) -> str:
    return text.translate(_PLAIN)


def schema(context: Context, reading: Reading) -> dict[str, Any]:
    """Le schéma de la réponse pour cette demande : llama.cpp n'écrit rien d'autre."""
    folder = {"enum": list(reading.folders)}
    count = len(context.files)
    allowed = list(reading.numbers) or list(range(1, count + 1))
    numbers = {"enum": allowed}
    listed = {"type": "array", "items": numbers, "minItems": 1, "maxItems": len(allowed)}
    # Des numéros cités : ces fichiers-là seulement, pas « tous »
    files = listed if reading.numbers else {"anyOf": [{"const": "tous"}, listed]}
    text = {"type": "string", "minLength": 1, "maxLength": FOLDER_NAME_CHARS}
    shapes = {
        "deplacer": {"fichiers": files, "dossier": folder},
        "nouveau_dossier": {"fichiers": files, "nom": text},
        "laisser": {"fichiers": files},
        "renommer_dossier": {"dossier": folder, "nom": text},
        "renommer_fichier": {"fichier": numbers, "nom": {**text, "maxLength": FILE_NAME_CHARS}},
        "style_noms": {"style": {"enum": list(STYLE_CHOICES)}},
        "refuser": {"raison": {"enum": list(REFUSALS)}},
    }
    usable = [
        op for op in [*shapes, *PAIRED]
        if (count or op not in FILE_OPS) and len(reading.folders) >= FOLDERS_NEEDED.get(op, 0)
    ]  # fmt: skip
    items = [
        item
        for op in usable
        for item in (_pairs(op, reading.folders) if op in PAIRED else [_object({"op": {"const": op}, **shapes[op]})])
    ]
    actions = {"type": "array", "items": {"anyOf": items}, "minItems": 1, "maxItems": MAX_ACTIONS}
    return _object({"actions": actions})


def _pairs(op: str, folders: Sequence[str]) -> list[dict[str, Any]]:
    """Les paires de dossiers dans l'ordre de la phrase : le modèle ne peut plus les inverser."""
    shown = folders[:MAX_PAIRED_FOLDERS]
    second = PAIRED[op]
    return [
        _object({"op": {"const": op}, "dossier": {"const": first}, second: {"const": then}})
        for index, first in enumerate(shown)
        for then in shown[index + 1 :]
    ]


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


# --------------------------------------------------------------------------
# Vérifier, traduire, décrire
# --------------------------------------------------------------------------


def _grounded(action: _Action, context: Context, reading: Reading) -> _Action | None:
    """Les noms repris de la demande (None s'il en invente un) ; un « nouveau dossier » qui existe déjà
    devient un déplacement vers lui ; le style dans le vocabulaire du brouillon."""
    if isinstance(action, StyleNoms):
        return action.model_copy(update={"style": STYLE_CHOICES[action.style]})
    if not isinstance(action, NouveauDossier | RenommerDossier | RenommerFichier):
        return action
    name = request_mod.restore(action.nom, reading.text)
    if name is None:
        logger.info("Nom de l'agent absent de la demande, action écartée : %s", action.op)
        return None
    existing = request_mod.same_name(name, reading.folders) if isinstance(action, NouveauDossier) else None
    if existing:
        return Deplacer(op="deplacer", fichiers=action.fichiers, dossier=existing)
    return action.model_copy(update={"nom": name})


def _fits(action: _Action, context: Context, reading: Reading) -> bool:
    """Le schéma le garantit déjà avec llama.cpp ; on revérifie pour tout autre moteur."""
    count = len(context.files)
    named = [getattr(action, field) for field in ("dossier", "avec", "dans") if hasattr(action, field)]
    if action.op in FILE_OPS and not count:
        return False
    if isinstance(action, NouveauDossier | RenommerDossier | RenommerFichier) and not action.nom.strip():
        return False
    chosen = action.fichier if isinstance(action, RenommerFichier) else getattr(action, "fichiers", None)
    if chosen == "tous" and reading.numbers:
        return False
    numbers = [] if chosen in (None, "tous") else [chosen] if isinstance(chosen, int) else chosen
    allowed = set(reading.numbers) or set(range(1, count + 1))
    if not all(name in reading.folders for name in named) or not all(n in allowed for n in numbers):
        return False
    if action.op in PAIRED:  # dans l'ordre de la phrase
        return reading.folders.index(named[0]) < reading.folders.index(named[1])
    return True


def _contradicts(actions: Sequence[_Action], count: int) -> bool:
    """Vrai si deux actions envoient le même fichier à deux places différentes."""
    placed = [n for action in actions if action.op in PLACING_OPS for n in numbers_of(action, count)]
    return len(placed) != len(set(placed))


def numbers_of(action: _Action, count: int) -> list[int]:
    """Les numéros (à partir de 1) des fichiers d'une action ; « tous » vaut toute la sélection."""
    if isinstance(action, RenommerFichier):
        return [action.fichier]
    chosen = getattr(action, "fichiers", None)
    if chosen is None:
        return []
    return list(range(1, count + 1)) if chosen == "tous" else sorted(set(chosen))


def _edit(action: _Action, ids: Sequence[int], renamed: dict[str, str]) -> dict[str, Any]:
    files = [ids[n - 1] for n in numbers_of(action, len(ids))]
    follow = _follower(renamed)
    match action:
        case Deplacer():
            return {"op": "deplacer", "fichiers": files, "dossier": follow(action.dossier)}
        case NouveauDossier():
            return {"op": "deplacer", "fichiers": files, "dossier": action.nom.strip()}
        case Laisser():
            return {"op": "laisser", "fichiers": files}
        case Regrouper():
            return {"op": "regrouper", "source": follow(action.dossier), "cible": follow(action.avec)}
        case RangerDossier():
            return {"op": "deplacer_dossier", "dossier": follow(action.dossier), "dans": follow(action.dans)}
        case RenommerDossier():
            return {"op": "renommer_dossier", "dossier": follow(action.dossier), "nom": action.nom.strip()}
        case RenommerFichier():
            return {"op": "renommer_fichier", "fichier": files[0], "nom": action.nom.strip()}
        case StyleNoms():
            return {"op": "style_noms", "style": STYLE_CHOICES[action.style]}
    raise DraftError("Cette modification n'est pas possible.")  # pragma: no cover


def _follower(renamed: dict[str, str]) -> Callable[[str], str]:
    """Un dossier renommé ou déplacé par une action précédente garde son nouveau chemin."""

    def follow(path: str) -> str:
        for old, new in renamed.items():
            if path == old or path.startswith(old + "/"):
                return new + path[len(old) :]
        return path

    return follow


def _moved_folder(action: _Action, edit: dict[str, Any], before: Draft, after: Draft) -> dict[str, str]:
    if isinstance(action, Regrouper):
        return {edit["source"]: edit["cible"]}
    if not isinstance(action, RenommerDossier | RangerDossier):
        return {}
    old = {path for path, _ in draft_mod.folders(before)}
    new = [path for path, _ in draft_mod.folders(after) if path not in old]
    return {edit["dossier"]: min(new, key=len)} if new else {}


def describe(action: _Action, edit: dict[str, Any], before: Draft, after: Draft) -> str:
    """Une ligne en français pour la carte de l'agent, tirée du brouillon et jamais du modèle."""
    files = edit.get("fichiers") or ([edit["fichier"]] if "fichier" in edit else [])
    what = _files_text(before, files)
    one = len(files) == 1
    match action:
        case Deplacer():
            return f"Déplacer {what} vers « {edit['dossier']} »"
        case NouveauDossier():
            return f"Créer le dossier « {after.entries[files[0]].folder} » et y mettre {what}"
        case Laisser():
            return f"Laisser {what} à {'sa' if one else 'leur'} place, sans {'le' if one else 'les'} ranger"
        case Regrouper():
            return f"Regrouper « {edit['source']} » avec « {edit['cible']} » : le premier dossier disparaît"
        case RangerDossier():
            return f"Mettre le dossier « {edit['dossier']} » dans « {edit['dans']} »"
        case RenommerDossier():
            renamed = _moved_folder(action, edit, before, after).get(edit["dossier"], edit["nom"])
            return f"Renommer le dossier « {edit['dossier']} » en « {PurePosixPath(renamed).name} »"
        case RenommerFichier():
            return f"Renommer « {before.entries[files[0]].name} » en « {after.entries[files[0]].name} »"
        case StyleNoms():
            return f"Noms des fichiers : {STYLE_LABELS[STYLE_CHOICES[action.style]]}"
    return action.op  # pragma: no cover


def _files_text(draft: Draft, ids: Sequence[int]) -> str:
    return f"« {draft.entries[ids[0]].name} »" if len(ids) == 1 else f"{len(ids)} fichiers"


# --------------------------------------------------------------------------
# Le vrai modèle
# --------------------------------------------------------------------------


def load_chat(model_path: Path) -> AgentChat:
    """Charge le modèle GGUF avec llama.cpp ; AgentUnavailable si le moteur manque."""
    try:
        from llama_cpp import Llama
        from llama_cpp.llama_chat_format import Jinja2ChatFormatter
    except ImportError as error:
        raise AgentUnavailable("Le moteur de l'agent manque dans cette version de classeur.") from error
    from llama_cpp import llama_supports_gpu_offload

    # Sur Mac, tout le modèle sur la puce graphique (Metal) : bien plus rapide ; ailleurs, le processeur
    gpu_layers = -1 if llama_supports_gpu_offload() else 0
    model = Llama(model_path=str(model_path), n_ctx=CONTEXT_TOKENS, n_gpu_layers=gpu_layers, verbose=False)
    remembered: dict[str, Any] = {}  # début de conversation -> état du modèle juste après

    def chat(conversation: list[dict[str, str]], answer_schema: dict[str, Any], max_tokens: int) -> str:
        _resume_after_start(model, Jinja2ChatFormatter, conversation[:-1], remembered)
        response = model.create_chat_completion(
            messages=conversation,
            response_format={"type": "json_object", "schema": answer_schema},
            temperature=0.0,
            max_tokens=max_tokens,
        )
        return response["choices"][0]["message"]["content"] or ""

    return chat


def _resume_after_start(model: Any, formatter: Any, start: list[dict[str, str]], remembered: dict[str, Any]) -> None:
    """Remet le modèle juste après les consignes et les exemples, déjà lus.

    Qwen3.5 est un modèle hybride : llama.cpp ne sait pas effacer seulement la fin de sa mémoire,
    alors il relisait consignes et exemples à chaque demande (17 s sur un Mac M1). On garde l'état
    du modèle après ce début, toujours le même, et on y revient : il ne lit plus que la demande.
    Si le début calculé ici ne correspond pas, llama.cpp relit tout : plus lent, jamais faux.
    """
    key = json.dumps(start, ensure_ascii=False)
    if key not in remembered:
        tokens = _start_tokens(model, formatter, start)
        if not tokens:
            return
        remembered.clear()
        model.reset()
        model.eval(tokens)
        remembered[key] = model.save_state()
    model.load_state(remembered[key])


def _start_tokens(model: Any, formatter: Any, start: list[dict[str, str]]) -> list[int]:
    """Les jetons communs à toutes les demandes, tokenisés comme llama-cpp-python le fera."""
    template = model.metadata.get("tokenizer.chat_template")
    if not template:
        return []

    def text_of(token: int) -> str:
        return model.detokenize([token], special=True).decode("utf-8", "ignore") if token != -1 else ""

    chat_format = formatter(template=template, eos_token=text_of(model.token_eos()), bos_token=text_of(model.token_bos()))

    def tokens(request: str) -> list[int]:
        result = chat_format(messages=[*start, {"role": "user", "content": request}])
        return model.tokenize(result.prompt.encode("utf-8"), add_bos=not result.added_special, special=True)

    first, second = tokens("a"), tokens("b")
    same = next((i for i, (a, b) in enumerate(zip(first, second, strict=False)) if a != b), min(len(first), len(second)))
    return first[:same]
