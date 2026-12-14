"""Ce que dit la demande, lu par du code : le modèle de l'agent ne choisit que parmi ce qu'elle nomme.

Le petit modèle confond vite fichiers et dossiers, ou prend un dossier que la phrase ne cite pas.
Avant de l'interroger, on lit donc la demande :

- les dossiers du plan qu'elle nomme (« mets ça dans Impôts ») sont les seuls qu'il pourra écrire.
  Un nom précédé de « ce », « ces », « cette » ou « mes » parle des fichiers choisis
  (« range ces photos dans Vacances »), pas du dossier Photos ;
- les numéros de fichiers qu'elle cite (« le fichier 2 », « le 1 et le 3 ») sont les seuls permis ;
- une mise en forme (« en gras », « en rouge ») ou une suppression est refusée tout de suite,
  sans le modèle : classeur ne fait ni l'une ni l'autre.

Après sa réponse, un nom qu'il écrit (nouveau dossier, nouveau nom) doit venir de la demande :
on lui rend les majuscules et les accents tapés, et un nom inventé fait écarter l'action.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

_WORD = re.compile(r"\w+")
# Toujours une mise en forme ; une couleur seulement après « en » (« en rouge »), pas dans « dossier Orange »
FORMATTING = frozenset({
    "gras", "italique", "italiques", "souligne", "souligner", "soulignes", "soulignez",
    "surligne", "surligner", "surlignes", "couleur", "couleurs", "fluo",
})  # fmt: skip
COLOURS = frozenset({"rouge", "bleu", "vert", "jaune", "orange", "violet", "rose", "noir", "gris", "blanc"})
DELETING = ("supprim", "effac", "jete", "jette", "jeter", "detrui", "poubelle", "corbeille")
ABOUT_DATES = frozenset({"date", "dates"})  # « enlève / supprime la date » : c'est un style de noms
DEMONSTRATIVES = frozenset({"ce", "cet", "cette", "ces", "mes"})
NUMBER_CUES = frozenset({"fichier", "fichiers", "le", "la", "et", "numero", "numeros", "no", "n"})


@dataclass(frozen=True)
class Reading:
    text: str
    folders: tuple[str, ...]  # dossiers du plan nommés par la demande, dans l'ordre de la phrase
    numbers: tuple[int, ...]  # numéros de fichiers cités, parmi la sélection (à partir de 1)
    refusal: str | None = None  # refus décidé sans le modèle : "mise_en_forme" ou "suppression"


def read(text: str, folder_paths: Sequence[str], count: int) -> Reading:
    said = [fold(word) for word in _WORD.findall(text)]
    found = [(_named_at(said, _words(PurePosixPath(path).name)), path) for path in folder_paths]
    folders = tuple(path for _, path in sorted((at, path) for at, path in found if at is not None))
    return Reading(text=text, folders=folders, numbers=_numbers(said, count), refusal=_refusal(said, folders))


def restore(name: str, text: str) -> str | None:
    """*name* avec les mots tels que tapés dans *text* ; None si l'un d'eux n'y est pas."""
    typed: dict[str, str] = {}
    for word in _WORD.findall(text):
        typed.setdefault(_stem(fold(word)), word)
    words = _WORD.findall(name)
    if not words or any(_stem(fold(word)) not in typed for word in words):
        return None
    return _WORD.sub(lambda match: typed[_stem(fold(match.group()))], name).strip()


def same_name(name: str, folder_paths: Sequence[str]) -> str | None:
    """Le seul dossier du plan qui s'appelle déjà *name* (« Studio Brume » → Clients/Studio Brume)."""
    wanted = [_stem(word) for word in _words(name)]
    found = [path for path in folder_paths if [_stem(w) for w in _words(PurePosixPath(path).name)] == wanted]
    return found[0] if len(found) == 1 else None


def fold(word: str) -> str:
    """Sans majuscules ni accents : « Impôts » et « impots » se valent."""
    decomposed = unicodedata.normalize("NFKD", word.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


# --------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return [fold(word) for word in _WORD.findall(text)]


def _stem(word: str) -> str:
    """Singulier et pluriel se valent : « facture » nomme le dossier Factures."""
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _named_at(said: list[str], name: list[str]) -> int | None:
    """Où la demande nomme ce dossier pour la première fois ; None si elle ne le nomme pas."""
    if not name:
        return None
    stems, wanted = [_stem(word) for word in said], [_stem(word) for word in name]
    for start in range(len(said) - len(name) + 1):
        if stems[start : start + len(name)] == wanted and (start == 0 or said[start - 1] not in DEMONSTRATIVES):
            return start
    return None


def _numbers(said: list[str], count: int) -> tuple[int, ...]:
    """« le fichier 2 », « le 1 et le 3 », « les 2 et 4 » ; mais « les 2 » veut dire « les deux »."""
    found: list[int] = []
    for index, word in enumerate(said):
        if not word.isdigit() or not 1 <= int(word) <= count or index == 0:
            continue
        before = said[index - 1]
        after = said[index + 1] if index + 1 < len(said) else ""
        listed = before == "les" and (after == "et" or after.isdigit())
        if before in NUMBER_CUES or listed or (before.isdigit() and int(before) in found):
            found.append(int(word))
    return tuple(dict.fromkeys(found))


def _refusal(said: list[str], folders: Sequence[str]) -> str | None:
    named = {word for path in folders for word in _words(path)}
    free = [(index, word) for index, word in enumerate(said) if word not in named]
    if any(word in FORMATTING or (word in COLOURS and index and said[index - 1] == "en") for index, word in free):
        return "mise_en_forme"
    if not ABOUT_DATES & set(said) and any(word.startswith(DELETING) for _, word in free):
        return "suppression"
    return None
