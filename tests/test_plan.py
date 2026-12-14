from __future__ import annotations

from pathlib import Path

import pytest

from classeur import extract as extract_mod
from classeur.embed import TfidfEmbedder, document_text
from classeur.organize import Placement, organize
from classeur.plan import Move, Plan, apply, build, undo
from classeur.scan import Record, scan
from classeur.understand import heuristic

from .conftest import snapshot


def _plan(sandbox: Path) -> tuple[list[Record], list[Placement], Plan]:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    vectors = TfidfEmbedder().embed([document_text(r) for r in records])
    placements = organize(records, vectors)
    return records, placements, build(sandbox, records, placements)


def _folder_of(records: list[Record], placements: list[Placement], path: str) -> str:
    return next(p.folder for r, p in zip(records, placements) if r.path == path)


def test_groups_documents_by_meaning(sandbox: Path) -> None:
    records, placements, _ = _plan(sandbox)
    energy = {_folder_of(records, placements, p) for p in ("facture.pdf", "facture(1).pdf", "vieux trucs/facture_old.pdf")}
    atlas = {_folder_of(records, placements, p) for p in ("CR reunion 12-03.docx", "export.xlsx", "notes.md", "cahier_des_charges.pdf")}
    photos = {_folder_of(records, placements, f"IMG_{n}.jpg") for n in (2041, 2042, 2043)}
    assert len(energy) == 1 and "Électra Énergie" in energy.pop()
    assert atlas == {"Projet Atlas"}
    assert photos == {"Photos"}


def test_names_files_from_their_content(sandbox: Path) -> None:
    records, placements, _ = _plan(sandbox)
    names = {r.path: p.name for r, p in zip(records, placements)}
    assert names["facture.pdf"] == "2025-01-15 Facture Électra Énergie.pdf"
    assert names["telechargement"].endswith(".pdf")  # extension retrouvée
    assert names["document.pdf"] == "2025-01 Bulletin de paie Orion Conseil.pdf"
    assert "Camille Martin" not in names["releve.pdf"]  # le propriétaire ne nomme rien


def test_plan_moves_nothing(sandbox: Path) -> None:
    before = snapshot(sandbox)
    _plan(sandbox)
    assert snapshot(sandbox) == before


def test_apply_then_undo_restores_everything(sandbox: Path) -> None:
    before = snapshot(sandbox)
    dirs_before = sorted(str(p.relative_to(sandbox)) for p in sandbox.rglob("*") if p.is_dir() and ".classeur" not in p.parts)
    _, _, the_plan = _plan(sandbox)

    report = apply(sandbox, the_plan)
    assert report.moved == len(the_plan.moves) > 0
    after = snapshot(sandbox)
    assert sorted(after.values()) == sorted(before.values())  # mêmes contenus, rien perdu
    assert after != before
    assert not (sandbox / "vieux trucs").exists()  # dossier vidé par le rangement

    restored, _ = undo(sandbox)
    assert restored == report.moved
    assert snapshot(sandbox) == before
    dirs_after = sorted(str(p.relative_to(sandbox)) for p in sandbox.rglob("*") if p.is_dir() and ".classeur" not in p.parts)
    assert dirs_after == dirs_before


def test_apply_skips_files_changed_since_plan(sandbox: Path) -> None:
    _, _, the_plan = _plan(sandbox)
    (sandbox / "notes.md").write_text("modifié entre-temps")
    report = apply(sandbox, the_plan)
    assert any("notes.md" in line and "modifié" in line for line in report.skipped)
    assert (sandbox / "notes.md").read_text() == "modifié entre-temps"


def test_apply_never_overwrites(sandbox: Path) -> None:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    sha = {r.path: r.sha256 for r in records}
    plan = Plan(str(sandbox), "now", [Move("facture.pdf", "notes.md", sha["facture.pdf"], "facture")])
    before = snapshot(sandbox)
    report = apply(sandbox, plan)
    assert report.moved == 0
    assert snapshot(sandbox) == before


def test_apply_handles_swaps(sandbox: Path) -> None:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    sha = {r.path: r.sha256 for r in records}
    plan = Plan(
        str(sandbox),
        "now",
        [Move("crepes.md", "notes.md", sha["crepes.md"], "x"), Move("notes.md", "crepes.md", sha["notes.md"], "x")],
    )
    before = snapshot(sandbox)
    assert apply(sandbox, plan).moved == 2
    assert snapshot(sandbox)["notes.md"] == before["crepes.md"]
    undo(sandbox)
    assert snapshot(sandbox) == before


def test_apply_refuses_plan_made_for_another_folder(sandbox: Path, tmp_path: Path) -> None:
    plan = Plan(str(tmp_path / "ailleurs"), "now", [])
    with pytest.raises(ValueError):
        apply(sandbox, plan)


def test_rescan_rereads_files_when_the_extractor_changes(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[str] = []
    scan(sandbox, progress=read.append)
    count = len(read)
    read.clear()

    scan(sandbox, progress=read.append)
    assert read == []  # même extracteur : l'index suffit

    monkeypatch.setattr(extract_mod, "EXTRACTOR_VERSION", extract_mod.EXTRACTOR_VERSION + 1)
    scan(sandbox, progress=read.append)
    assert len(read) == count  # extracteur corrigé : tout est relu


def test_rescan_after_apply_reuses_the_index(sandbox: Path) -> None:
    _, _, the_plan = _plan(sandbox)
    apply(sandbox, the_plan)
    calls: list[int] = []

    def counting(records):
        calls.append(len(records))
        return heuristic(records)

    scan(sandbox, understand=counting, backend_name="h")
    assert calls == []  # fichiers déplacés mais identiques : rien à relire
