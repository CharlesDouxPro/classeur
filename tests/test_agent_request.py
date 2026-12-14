"""Lire la demande avant le modèle : dossiers nommés, numéros cités, refus sûrs, noms repris tels quels."""

from __future__ import annotations

import pytest

from classeur import agent
from classeur.agent_request import read, restore, same_name

FOLDERS = ("Banque", "Clients/Studio Brume", "Impôts", "Impôts/2024", "Photos", "Photos/Vacances", "Orange")


def _folders(text: str, count: int = 3) -> tuple[str, ...]:
    return read(text, FOLDERS, count).folders


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mets ça dans Impôts", ("Impôts",)),
        ("mets ça dans les impots", ("Impôts",)),  # sans majuscule ni accent
        ("range-les avec la banque", ("Banque",)),
        ("mets ce devis chez Studio Brume", ("Clients/Studio Brume",)),
        ("regroupe 2024 avec Impôts", ("Impôts/2024", "Impôts")),  # dans l'ordre de la phrase
        ("range ces photos dans Vacances", ("Photos/Vacances",)),  # « ces photos » : les fichiers choisis
        ("mets le dossier Photos dans Banque", ("Photos", "Banque")),
        ("range ça ailleurs", ()),
    ],
)
def test_the_folders_a_request_names(text: str, expected: tuple[str, ...]) -> None:
    assert _folders(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("déplace le fichier 2 dans Banque", (2,)),
        ("mets le 1 et le 3 dans Photos", (1, 3)),
        ("laisse les fichiers 1, 2 à leur place", (1, 2)),
        ("mets les 2 dans Banque", ()),  # « les deux »
        ("mets les 1 et 3 dans Banque", (1, 3)),
        ("mets le 7 dans Banque", ()),  # hors de la sélection
        ("regroupe 2024 avec Impôts", ()),
        ("range ces 3 fichiers", ()),
    ],
)
def test_the_file_numbers_a_request_names(text: str, expected: tuple[int, ...]) -> None:
    assert read(text, FOLDERS, 3).numbers == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mets la date en gras", "mise_en_forme"),
        ("écris le dossier Impôts en rouge", "mise_en_forme"),
        ("souligne les noms", "mise_en_forme"),
        ("mets ça dans Orange", None),  # un dossier qui s'appelle Orange
        ("crée un dossier Rose pour ce fichier", None),  # une couleur sans « en »
        ("supprime les doublons", "suppression"),
        ("efface ces photos", "suppression"),
        ("jette la facture", "suppression"),
        ("supprime la date des noms", None),  # un style de noms
        ("mets ça dans Banque", None),
    ],
)
def test_what_is_refused_without_the_model(text: str, expected: str | None) -> None:
    assert read(text, FOLDERS, 1).refusal == expected
    assert expected is None or expected in agent.REFUSALS


def test_a_name_comes_back_as_the_user_typed_it() -> None:
    assert restore("programme du voyage", "renomme-le en Programme du Voyage") == "Programme du Voyage"
    assert restore("factures electricite", "un dossier Factures Électricité") == "Factures Électricité"
    assert restore("Facture", "range avec les factures") == "factures"  # singulier et pluriel


def test_a_name_the_user_never_typed_is_refused() -> None:
    assert restore("Archives 2025", "range ça dans Archives") is None
    assert restore("   ", "range ça") is None


def test_a_folder_already_called_that_way_is_found_once() -> None:
    assert same_name("studio brume", FOLDERS) == "Clients/Studio Brume"
    assert same_name("Vacances", FOLDERS) == "Photos/Vacances"
    assert same_name("Archives", FOLDERS) is None
    assert same_name("Photos", (*FOLDERS, "Archives/Photos")) is None  # deux dossiers : on ne devine pas
