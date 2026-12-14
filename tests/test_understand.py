"""Règles autour des modèles : normalisation des fiches LLM, entités GLiNER, regroupement.

Aucun modèle n'est chargé : les sorties des modèles sont simulées.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from classeur.organize import file_name, organize, plural
from classeur.scan import Record
from classeur.understand import (
    Fiche,
    _restore_case,
    canonical_type,
    clean_entities,
    clean_folder_name,
    finalize,
    find_date,
    gliner_entities,
    heuristic_fiche,
    parse_fiche,
)


def raw(
    path: str,
    kind: str = "text",
    text: str = "",
    is_photo: bool = False,
    date: str | None = None,
    is_generated: bool = False,
) -> Record:
    """Un fichier lu mais pas encore compris."""
    return Record(
        path=path,
        sha256=path,
        size=1,
        kind=kind,
        ext_mismatch=False,
        extraction={"text": text, "is_photo": is_photo, "is_generated": is_generated, "meta": {"date": date}},
        fiche=None,
        fiche_backend=None,
    )


def record(path: str, doc_type: str, entities: tuple[str, ...] = (), title: str = "") -> Record:
    return Record(
        path=path,
        sha256=path,
        size=1,
        kind="pdf",
        ext_mismatch=False,
        extraction={"text": "", "meta": {}},
        fiche={"doc_type": doc_type, "title": title, "date": None, "entities": list(entities), "summary": ""},
        fiche_backend="test",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("facture électricité", "facture"),
        ("Facture internet", "facture"),
        ("curriculum vitae", "CV"),
        ("bulletin de salaire", "bulletin de paie"),
        ("confirmation de réservation", "réservation"),
        ("relevé de compte", "relevé de compte"),
        ("inventaire", "inventaire"),
    ],
)
def test_canonical_type(raw: str, expected: str) -> None:
    assert canonical_type(raw) == expected


TEXT = "ÉLECTRA ÉNERGIE\nFacture du 15/01/2025\nOrion Conseil SAS, Lyon. Électra Énergie vous remercie."


def _llm(**fields: object) -> str:
    base = {"doc_type": "facture électricité", "title": "facture", "date": None, "entities": [], "summary": "s"}
    return "Voici le JSON : " + json.dumps({**base, **fields}, ensure_ascii=False)


def test_parse_fiche_restores_entity_case_and_strips_legal_suffix() -> None:
    fiche = parse_fiche(_llm(entities=["électra énergie", "orion conseil sas"]), Fiche(), TEXT)
    assert fiche.entities == ["Électra Énergie", "Orion Conseil"]
    assert fiche.doc_type == "facture"


def test_parse_fiche_keeps_rule_date_over_model_date() -> None:
    fiche = parse_fiche(_llm(date="2025-02-01"), Fiche(date="2025-01-15"), TEXT)
    assert fiche.date == "2025-01-15"


def test_parse_fiche_rejects_invented_date() -> None:
    fiche = parse_fiche(_llm(date="2019-04-01"), Fiche(), TEXT)  # 2019 n'est pas dans le texte
    assert fiche.date is None


def test_parse_fiche_caps_entities_and_falls_back_on_garbage() -> None:
    fiche = parse_fiche(_llm(entities=["Lyon", "Électra Énergie", "Orion Conseil", "Paris"]), Fiche(), TEXT)
    assert len(fiche.entities) == 3
    fallback = Fiche(doc_type="facture", title="repli")
    assert parse_fiche("pas de JSON ici", fallback, TEXT) == fallback


def test_restore_case_only_touches_proper_nouns() -> None:
    text = "Lisbonne – juillet 2025. Vol pour Lisbonne en mars, retour fin mars."
    assert _restore_case("visite de lisbonne en mars", text) == "visite de Lisbonne en mars"


def test_gliner_entities_drop_addresses_and_codes() -> None:
    found = {"organization": ["AIR AZUR"], "location": ["Lisbonne", "LIS", "8 avenue des Volts"]}
    assert gliner_entities(found) == ["Air Azur", "Lisbonne"]


def test_type_rules_split_a_mixed_cluster() -> None:
    """Un seul groupe sémantique (vecteurs identiques) : les fiches le corrigent."""
    records = (
        [record(f"e{i}.pdf", "facture", ("Électra Énergie",)) for i in range(5)]
        + [record(f"f{i}.pdf", "facture", ("Fibra Télécom",)) for i in range(2)]
        + [record(f"r{i}.pdf", "relevé de compte", ("Banque Lumière",)) for i in range(2)]
        + [record("cv.docx", "CV", ("Orion Conseil",), title="CV")]
    )
    placements = organize(records, np.ones((len(records), 4)), (0.5, 0.65))
    folders = {r.path: p.folder for r, p in zip(records, placements)}
    assert folders["e0.pdf"] == "Finances/Factures/Électra Énergie"
    assert folders["f0.pdf"] == "Finances/Factures/Fibra Télécom"
    assert folders["r0.pdf"] == "Finances/Relevés de compte Banque Lumière"
    assert folders["cv.docx"] == "Personnel"  # seul de son type : rangé dans sa famille


def test_namer_is_asked_only_for_thematic_groups() -> None:
    trip = [
        record("billet.pdf", "billet", ("Air Azur",), "Billet Lyon Lisbonne"),
        record("hotel.txt", "réservation", ("Hôtel Miradouro",), "Hôtel à Lisbonne"),
        record("plan.md", "itinéraire", (), "Lisbonne en juillet"),
    ]
    bills = [record(f"e{i}.pdf", "facture", ("Électra Énergie",)) for i in range(3)]
    vectors = np.array([[1.0, 0.0]] * 3 + [[0.0, 1.0]] * 3)
    asked: list[list[str]] = []

    def namer(groups: list[list[Record]]) -> list[str | None]:
        asked.extend([r.path for r in group] for group in groups)
        return ["Voyage à Lisbonne"] * len(groups)

    placements = organize(trip + bills, vectors, (0.5, 0.65), namer=namer)
    assert asked == [["billet.pdf", "hotel.txt", "plan.md"]]
    assert {p.folder for p in placements[:3]} == {"Voyage à Lisbonne"}
    assert {p.folder for p in placements[3:]} == {"Factures Électra Énergie"}


# --------------------------------------------------------------------------
# Défauts trouvés sur de vrais fichiers
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "claimed", "expected"),
    [
        ("export.csv", "compte rendu", "données"),
        ("logs.jsonl", "présentation", "données"),
        ("rapport.xml", "chat", "données"),
        ("setup_data.py", "script de génération", "code"),
        ("exercices.ts", "exercice", "code"),
        ("synthese.txt", "compte rendu", "compte rendu"),
    ],
)
def test_format_decides_type_of_data_and_code(path: str, claimed: str, expected: str) -> None:
    assert finalize(raw(path), Fiche(doc_type=claimed)).doc_type == expected


def test_photo_needs_a_camera() -> None:
    screenshot = raw("Design sans titre.png", kind="image", text="Coon Tmo")
    assert finalize(screenshot, Fiche(doc_type="photo")).doc_type == "image"
    camera = raw("IMG_1094.jpg", kind="image", is_photo=True, date="2025-12-18")
    assert finalize(camera, Fiche(doc_type="photo")).doc_type == "photo"


def test_image_with_little_text_is_an_image_and_keeps_its_name() -> None:
    image = raw("Gemini_Generated_Image_67c3.jpeg", kind="image", text="Tinou Le Tout Nu")

    fiche = heuristic_fiche(image)

    assert (fiche.doc_type, fiche.entities) == ("image", [])
    named = Record(**{**image.__dict__, "fiche": fiche.model_dump()})
    assert file_name(named, set()) == "Gemini_Generated_Image_67c3.jpeg"


@pytest.mark.parametrize("path", ["setup_data.py", "PDEC.csv"])
def test_code_and_data_files_keep_their_name(path: str) -> None:
    doc_type = "code" if path.endswith(".py") else "données"
    named = record(path, doc_type, ("Ministère De L’Intérieur",), "Courrier du ministère")
    named.fiche["date"] = "2020-06-26"
    assert file_name(named, set()) == path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Né le 04/08/1960 à Dakar. Fait à Paris le 12/03/2025.", "2025-03-12"),  # pas la naissance
        ("Fin du prêt : 15/03/2031. Offre du 02/02/2026.", "2026-02-02"),  # pas l'échéance future
        ("Dernière échéance : mars 2031", None),
    ],
)
def test_find_date_ignores_implausible_dates(text: str, expected: str | None) -> None:
    assert find_date(text) == expected


def test_finalize_drops_implausible_model_date() -> None:
    assert finalize(raw("simulation.pdf", kind="pdf"), Fiche(date="2031-03")).date is None
    assert finalize(raw("cerfa.pdf", kind="pdf"), Fiche(date="1960-08-04")).date is None


def test_clean_entities_keeps_names_only() -> None:
    found = [
        "HUggjV2bN7OyH7uh2w", "project", "processing_task_run.views.detailed", "g.co", "__Macosx",
        "War is in the air more than peace these days, cloud capital keeps flowing",
        "50 posts longs pour réseaux sociaux", "Banque Lumière", "Colibri.ai",
        "星河示例科技有限公司", "Decathlon France S.A.S", "Banque Lumière",
    ]  # fmt: skip
    assert clean_entities(found) == ["Banque Lumière", "Colibri.ai", "星河示例科技有限公司"]


def test_clean_entities_drops_addresses_and_reference_numbers() -> None:
    found = ["Rue Réaumur", "12 avenue des Volts", "Numéro D-2026-112", "La Poste", "Claude Opus 4.6"]
    assert clean_entities(found) == ["La Poste", "Claude Opus 4.6"]


def test_clean_entities_strips_legal_suffix() -> None:
    assert clean_entities(["Decathlon France S.A.S", "Orion Conseil SAS"]) == ["Decathlon France", "Orion Conseil"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("IA", "IA"), ("PROJET ATLAS", "Projet Atlas"), ("**Logement**", "Logement"), ("", None)],
)
def test_clean_folder_name(answer: str, expected: str | None) -> None:
    members = [record("a.pdf", "notes", ("Projet Atlas",))]
    assert clean_folder_name(answer, members) == expected


def test_clean_folder_name_restores_proper_nouns_in_lowercase() -> None:
    trip = [record("billet.pdf", "billet", ("Air Azur", "Lisbonne Humberto Delgado"))]
    assert clean_folder_name("voyage à lisbonne", trip) == "Voyage à Lisbonne"


def test_clean_folder_name_finds_proper_nouns_in_titles() -> None:
    trip = [
        record("billet.pdf", "billet", ("Air Azur",), "AIR AZUR – Carte d'embarquement"),
        record("lisbonne.md", "itinéraire", ("Alfama",), "Lisbonne – juillet 2025"),
        record("notes.md", "notes", (), "Préparer le voyage"),  # « voyage » s'écrit en minuscules
    ]
    assert clean_folder_name("VOYAGE À LISBONNE", trip) == "Voyage à Lisbonne"
    assert clean_folder_name("lisbonne en voyage", trip) == "Lisbonne en voyage"


def test_namer_is_not_asked_about_groups_without_content() -> None:
    empty = [raw("IMG_1815.HEIC", kind="image"), raw("IMG_7915.HEIC", kind="image")]
    for r in empty:
        r.fiche = Fiche(title=r.name).model_dump()
    asked: list[list[Record]] = []

    def namer(groups: list[list[Record]]) -> list[str | None]:
        asked.extend(groups)
        return ["Voyage"] * len(groups)

    placements = organize(empty, np.ones((2, 3)), (0.5, 0.65), namer=namer)
    assert asked == []
    assert {p.folder for p in placements} != {"Voyage"}


def test_photo_does_not_join_a_mixed_thematic_group() -> None:
    mixed = (
        [record(f"r{i}.pdf", "rapport", ("Colibri AI",)) for i in range(3)]
        + [record(f"d{i}.json", "données") for i in range(3)]
        + [record("IMG_7915.HEIC", "photo")]
    )
    def namer(groups: list[list[Record]]) -> list[str | None]:
        return ["Projet Colibri"] * len(groups)

    placements = organize(mixed, np.ones((len(mixed), 3)), (0.5, 0.65), namer=namer)
    folders = {r.path: p.folder for r, p in zip(mixed, placements)}
    assert folders["IMG_7915.HEIC"] == "Images"
    assert {folders[r.path] for r in mixed[:6]} == {"Projet Colibri"}


# --------------------------------------------------------------------------
# Fichiers isolés : rangés par type plutôt que dans Divers
# --------------------------------------------------------------------------


def test_lone_files_are_filed_by_type() -> None:
    lone = [
        record("devis-1.pdf", "devis", ("Colibri AI",)),
        record("devis-2.pdf", "devis", ("Plomberie Durand",)),
        record("inconnu.bin", "document"),
        record("IMG_1.HEIC", "photo"),
        record("IMG_2.HEIC", "photo"),
    ]
    placements = organize(lone, np.eye(5), (0.5, 0.65))
    assert [p.folder for p in placements] == ["Devis", "Devis", "Divers", "Photos", "Photos"]


def test_type_folder_holds_lone_files_and_same_type_groups() -> None:
    reports = [record(f"cr{i}.pdf", "compte rendu", ("Dnrt",)) for i in range(3)]
    lone = record("worst_doc_ever.pdf", "compte rendu", ("Data Science",))
    placements = organize([*reports, lone], np.array([[1.0, 0.0]] * 3 + [[0.0, 1.0]]), (0.5, 0.65))
    assert {p.folder for p in placements[:3]} == {"Comptes rendus/Dnrt"}
    assert placements[3].folder == "Comptes rendus"


def test_files_of_an_unnamed_group_are_filed_by_type() -> None:
    mixed = [record(f"r{i}.pdf", "rapport") for i in range(2)] + [record(f"g{i}.html", "guide") for i in range(2)]
    placements = organize(mixed, np.ones((4, 3)), (0.5, 0.65))  # ni type, ni entité, ni nom communs
    assert [p.folder for p in placements] == ["Travail/Rapports"] * 2 + ["Travail/Guides"] * 2


@pytest.mark.parametrize(
    ("doc_type", "expected"),
    [
        ("facture", "Factures"),
        ("devis", "Devis"),
        ("documentation technique", "Documentations techniques"),
        ("étude de financement", "Études de financement"),
        ("log d'inférence", "Logs d'inférence"),
        ("journal", "Journaux"),
        ("CV", "CV"),
        ("compte rendu", "Comptes rendus"),
    ],
)
def test_plural(doc_type: str, expected: str) -> None:
    assert plural(doc_type) == expected


def test_single_file_type_folders_merge_into_families() -> None:
    files = [
        record("devis.pdf", "devis", ("Colibri AI",)),
        record("cerfa.pdf", "attestation", ("Île-de-France",)),
        record("manuel.pdf", "manuel", ("Media Configuration Tool",)),
        record("configuration.html", "configuration", ("Tenants",)),
        record("billet.pdf", "billet", ("Air Azur",)),
        record("cv.docx", "CV", ("Orion Conseil",)),
        record("IMG_7915.HEIC", "photo"),
        record("inventaire.pdf", "inventaire", ("Cave",)),
        *[record(f"logo{i}.png", "image") for i in range(2)],
    ]
    vectors = np.vstack([np.eye(10)[:8], np.eye(10)[[8, 8]]])
    folders = [p.folder for p in organize(files, vectors, (0.5, 0.65))]
    assert folders == [
        "Finances", "Administratif", "Travail", "Technique", "Voyages et réservations", "Personnel",
        "Images",  # rejoint le dossier Images des deux logos
        "Inventaires",  # pas de famille connue : garde son dossier de type
        "Images", "Images",
    ]  # fmt: skip


def test_lone_file_joins_a_group_folder_of_its_type() -> None:
    bills = [record(f"f{i}.pdf", "facture") for i in range(2)]  # groupe « Factures », sans émetteur
    lone = record("facture-seule.pdf", "facture", ("Decathlon",))
    placements = organize([*bills, lone], np.array([[1.0, 0.0]] * 2 + [[0.0, 1.0]]), (0.5, 0.65))
    assert {p.folder for p in placements} == {"Factures"}


def test_type_folders_nest_under_their_family() -> None:
    bills = [record(f"e{i}.pdf", "facture", ("Électra Énergie",)) for i in range(2)]
    payslips = [record(f"p{i}.pdf", "bulletin de paie", ("Orion Conseil",)) for i in range(2)]
    quote = record("devis.pdf", "devis", ("Plomberie Durand",))
    vectors = np.array([[1.0, 0.0, 0.0]] * 2 + [[0.0, 1.0, 0.0]] * 2 + [[0.0, 0.0, 1.0]])

    folders = [p.folder for p in organize([*bills, *payslips, quote], vectors, (0.5, 0.65))]

    assert folders == [
        "Finances/Factures Électra Énergie", "Finances/Factures Électra Énergie",
        "Finances/Bulletins de paie Orion Conseil", "Finances/Bulletins de paie Orion Conseil",
        "Finances",  # seul de son type : posé dans la famille, à côté des sous-dossiers
    ]  # fmt: skip


def test_family_holding_a_single_folder_is_not_created() -> None:
    bills = [record(f"e{i}.pdf", "facture", ("Électra Énergie",)) for i in range(2)]
    placements = organize(bills, np.ones((2, 3)), (0.5, 0.65))
    assert {p.folder for p in placements} == {"Factures Électra Énergie"}  # pas « Finances/… »


def test_photos_nest_in_images_next_to_other_images() -> None:
    files = [record(f"IMG_{i}.HEIC", "photo") for i in range(2)] + [
        record(f"logo{i}.png", "image") for i in range(2)
    ]
    folders = [p.folder for p in organize(files, np.eye(4), (0.5, 0.65))]
    assert folders == ["Images/Photos", "Images/Photos", "Images", "Images"]


def test_thematic_group_stays_at_the_top() -> None:
    trip = [
        record("billet.pdf", "billet", ("Air Azur",), "Billet Lyon Lisbonne"),
        record("hotel.txt", "réservation", ("Hôtel Miradouro",), "Hôtel à Lisbonne"),
    ]
    tickets = [record(f"b{i}.pdf", "billet", ("Rail Express",)) for i in range(2)]
    quote = record("resa.pdf", "réservation", ("Gîte des Pins",))
    vectors = np.array([[1.0, 0.0, 0.0]] * 2 + [[0.0, 1.0, 0.0]] * 2 + [[0.0, 0.0, 1.0]])

    placements = organize([*trip, *tickets, quote], vectors, (0.5, 0.65), namer=lambda g: ["Voyage à Lisbonne"] * len(g))

    assert [p.folder for p in placements] == [
        "Voyage à Lisbonne", "Voyage à Lisbonne",
        "Voyages et réservations/Billets Rail Express", "Voyages et réservations/Billets Rail Express",
        "Voyages et réservations",
    ]  # fmt: skip


WANTED = "WANTED TINOU LE TOUT NU REWARD $12,000 - Flatmate Nudity Watcher - Velib Jacking and Dangerous Driving"


def test_ai_generated_image_is_an_image_whatever_its_text_says() -> None:
    poster = raw("Gemini_Generated_Image_67c3.jpeg", kind="image", text=WANTED * 3, is_generated=True)

    fiche = heuristic_fiche(poster)

    assert fiche.doc_type == "image"
    assert fiche.entities == []
    assert finalize(poster, Fiche(doc_type="rapport", entities=["Tinou Le Tout Nu"])).doc_type == "image"


def test_ai_generated_image_keeps_its_name_and_goes_to_images() -> None:
    files = [record("Gemini_Generated_Image_67c3.jpeg", "image"), record("logo.png", "image")]
    placements = organize(files, np.eye(2), (0.5, 0.65))
    assert [(p.folder, p.name) for p in placements] == [
        ("Images", "Gemini_Generated_Image_67c3.jpeg"), ("Images", "logo.png"),
    ]  # fmt: skip
