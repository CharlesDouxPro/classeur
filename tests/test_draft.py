"""Le brouillon du plan : chaque retouche (glisser-déposer, menu, agent) rend un nouveau brouillon validé."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from classeur import draft as draft_mod
from classeur.draft import Draft, DraftError, Entry
from classeur.embed import TfidfEmbedder, document_text
from classeur.organize import NameParts, compose, organize
from classeur.plan import build
from classeur.scan import scan
from classeur.understand import heuristic

INVOICE = NameParts(
    date="2025-01", label="Facture Électra Énergie", kind_label="Facture", stem="facture(1)", extension=".pdf", keep=False
)


def _entry(id_: int, src: str, folder: str, parts: NameParts = INVOICE, **changes: Any) -> Entry:
    entry = Entry(id=id_, src=src, sha256=f"sha-{id_}", kind="pdf", doc_type="facture", folder=folder, name="", parts=parts)
    return replace(entry, **changes)


def _draft(*entries: Entry) -> Draft:
    return draft_mod.settle(Draft(root="/bac", entries=tuple(entries)))


def _edit(draft: Draft, **raw: Any) -> Draft:
    return draft_mod.apply_edit(draft, draft_mod.parse_edit(raw))


def _where(draft: Draft, id_: int) -> str:
    entry = draft.entries[id_]
    return f"{entry.folder}/{entry.name}" if entry.folder else entry.name


def _small() -> Draft:
    other = NameParts(date="2024", label="Avis d'impôt", kind_label="Avis", stem="impots", extension=".pdf", keep=False)
    return _draft(
        _entry(0, "facture(1).pdf", "Finances/Factures"),
        _entry(1, "vieux/facture.pdf", "Finances/Factures"),
        _entry(2, "impots.pdf", "Impôts", parts=other),
        _entry(3, "impots-2023.pdf", "Impôts/Anciens", parts=other),
    )


# --------------------------------------------------------------------------
# Noms
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("style", "expected"),
    [
        ("complet", "2025-01 Facture Électra Énergie.pdf"),
        ("court", "2025-01 Facture.pdf"),
        ("sans_date", "Facture Électra Énergie.pdf"),
        ("date_a_la_fin", "Facture Électra Énergie 2025-01.pdf"),
        ("original", "facture(1).pdf"),
    ],
)
def test_each_naming_style(style: str, expected: str) -> None:
    assert compose(INVOICE, style) == expected


def test_a_kept_name_stays_whatever_the_style() -> None:
    code = NameParts(date="", label="", kind_label="", stem="script", extension=".py", keep=True)
    assert {compose(code, style) for style in draft_mod.STYLES} == {"script.py"}


def test_the_first_draft_is_exactly_the_proposed_plan(sandbox: Path) -> None:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    placements = organize(records, TfidfEmbedder().embed([document_text(r) for r in records]))

    draft = draft_mod.from_analysis(sandbox, records, placements)

    assert [(e.folder, e.name) for e in draft.entries] == [(p.folder, p.name) for p in placements]
    assert draft_mod.to_plan(draft).moves == build(sandbox, records, placements).moves


# --------------------------------------------------------------------------
# Retouches
# --------------------------------------------------------------------------


def test_moving_a_file_gives_a_new_draft_and_leaves_the_old_one() -> None:
    before = _small()
    after = _edit(before, op="deplacer", fichiers=[2], dossier="Finances")

    assert _where(after, 2) == "Finances/2024 Avis d'impôt.pdf"
    assert _where(before, 2) == "Impôts/2024 Avis d'impôt.pdf"


def test_two_files_with_the_same_name_never_collide() -> None:
    draft = _edit(_small(), op="deplacer", fichiers=[0, 1], dossier="Électricité")

    assert {_where(draft, 0), _where(draft, 1)} == {
        "Électricité/2025-01 Facture Électra Énergie.pdf",
        "Électricité/2025-01 Facture Électra Énergie (2).pdf",
    }


def test_a_file_moved_away_gets_its_plain_name_back() -> None:
    draft = _edit(_small(), op="deplacer", fichiers=[1], dossier="Électricité")

    assert _where(draft, 1) == "Électricité/2025-01 Facture Électra Énergie.pdf"
    assert _where(draft, 0) == "Finances/Factures/2025-01 Facture Électra Énergie.pdf"


@pytest.mark.parametrize("folder", ["../dehors", "Factures/../../x", ".classeur/x", ".cache", "a/b/c/d/e", "a//b"])
def test_unsafe_or_too_deep_folders_are_refused(folder: str) -> None:
    with pytest.raises(DraftError):
        _edit(_small(), op="deplacer", fichiers=[0], dossier=folder)


def test_folder_names_are_cleaned_and_the_root_is_allowed() -> None:
    draft = _edit(_small(), op="deplacer", fichiers=[0], dossier="Fact:ures ")
    assert draft.entries[0].folder == "Fact ures"

    draft = _edit(draft, op="deplacer", fichiers=[0], dossier="")
    assert _where(draft, 0) == "2025-01 Facture Électra Énergie.pdf"


def test_unknown_files_are_refused() -> None:
    with pytest.raises(DraftError, match="introuvable"):
        _edit(_small(), op="deplacer", fichiers=[99], dossier="X")


def test_a_file_left_in_place_does_not_move_and_can_come_back() -> None:
    draft = _edit(_small(), op="laisser", fichiers=[1])

    assert _where(draft, 1) == "vieux/facture.pdf"
    assert [m.src for m in draft_mod.to_plan(draft).moves] == ["facture(1).pdf", "impots.pdf", "impots-2023.pdf"]
    shown = draft_mod.tree(draft)
    assert [k["id"] for k in shown["kept"]] == [1]
    assert 1 not in _ids(shown["tree"])

    back = _edit(draft, op="deplacer", fichiers=[1], dossier="Finances")
    assert back.entries[1].kept is False
    assert _where(back, 1) == "Finances/2025-01 Facture Électra Énergie.pdf"


def test_merging_a_folder_moves_its_files_and_subfolders() -> None:
    draft = _edit(_small(), op="regrouper", source="Impôts", cible="Finances")

    assert draft.entries[2].folder == "Finances"
    assert draft.entries[3].folder == "Finances/Anciens"


def test_moving_a_folder_inside_another() -> None:
    draft = _edit(_small(), op="deplacer_dossier", dossier="Impôts", dans="Finances")

    assert draft.entries[2].folder == "Finances/Impôts"
    assert draft.entries[3].folder == "Finances/Impôts/Anciens"


@pytest.mark.parametrize(
    "raw",
    [
        {"op": "regrouper", "source": "Inconnu", "cible": "Finances"},
        {"op": "regrouper", "source": "Finances", "cible": "Finances/Factures"},
        {"op": "deplacer_dossier", "dossier": "Finances", "dans": "Finances/Factures"},
        {"op": "renommer_dossier", "dossier": "Impôts", "nom": "a/b"},
        {"op": "renommer_dossier", "dossier": "Impôts", "nom": "Finances"},
    ],
)
def test_impossible_folder_changes_are_refused(raw: dict[str, Any]) -> None:
    with pytest.raises(DraftError):
        _edit(_small(), **raw)


def test_renaming_a_folder_keeps_its_place() -> None:
    draft = _edit(_small(), op="renommer_dossier", dossier="Finances/Factures", nom="Électricité")

    assert draft.entries[0].folder == "Finances/Électricité"


def test_renaming_a_file_never_changes_its_extension() -> None:
    draft = _edit(_small(), op="renommer_fichier", fichier=0, nom="Ma facture")
    assert draft.entries[0].name == "Ma facture.pdf"

    draft = _edit(draft, op="renommer_fichier", fichier=0, nom="Ma facture.pdf")
    assert draft.entries[0].name == "Ma facture.pdf"

    draft = _edit(draft, op="renommer_fichier", fichier=0, nom="virus.exe")
    assert draft.entries[0].name == "virus.exe.pdf"


def test_the_naming_style_spares_names_chosen_by_hand() -> None:
    draft = _edit(_small(), op="renommer_fichier", fichier=0, nom="Ma facture")
    draft = _edit(draft, op="style_noms", style="court")

    assert draft.entries[0].name == "Ma facture.pdf"
    assert draft.entries[1].name == "2025-01 Facture.pdf"
    assert draft.style == "court"


@pytest.mark.parametrize(
    "raw",
    [
        {"op": "supprimer", "fichiers": [0]},
        {"op": "deplacer", "fichiers": [0]},
        {"op": "deplacer", "fichiers": "tous", "dossier": "X"},
        {"op": "deplacer", "fichiers": [0], "dossier": "X", "en_plus": 1},
        {"op": "style_noms", "style": "gras"},
        {"op": "renommer_fichier", "fichier": 0, "nom": ""},
    ],
)
def test_malformed_edits_are_refused_before_anything_changes(raw: dict[str, Any]) -> None:
    with pytest.raises(DraftError):
        draft_mod.parse_edit(raw)


def test_only_renames_are_paid() -> None:
    assert draft_mod.PAID_OPS == {"renommer_dossier", "renommer_fichier", "style_noms"}


def test_styles_are_the_same_everywhere() -> None:
    from classeur import organize

    assert draft_mod.STYLES == organize.NAME_STYLES


# --------------------------------------------------------------------------
# Affichage
# --------------------------------------------------------------------------


def _ids(node: dict[str, Any]) -> list[int]:
    return [f["id"] for f in node["files"]] + [i for child in node["folders"] for i in _ids(child)]


def test_the_tree_carries_ids_and_folder_paths() -> None:
    shown = draft_mod.tree(_small())

    finances = shown["tree"]["folders"][0]
    assert finances["path"] == "Finances"
    assert finances["folders"][0]["path"] == "Finances/Factures"
    assert sorted(_ids(shown["tree"])) == [0, 1, 2, 3]
    assert shown["files"] == 4 and shown["moves"] == 4 and shown["folders"] == 2


def test_folders_are_listed_for_menus_and_the_agent() -> None:
    assert draft_mod.folders(_small()) == [
        ("Finances", 2),
        ("Finances/Factures", 2),
        ("Impôts", 2),
        ("Impôts/Anciens", 1),
    ]


def test_a_folder_typed_with_other_capitals_is_the_same_folder() -> None:
    draft = _edit(_small(), op="deplacer", fichiers=[2], dossier="finances/factures")
    assert draft.entries[2].folder == "Finances/Factures"

    draft = _edit(_small(), op="regrouper", source="impôts", cible="FINANCES")
    assert draft.entries[3].folder == "Finances/Anciens"
