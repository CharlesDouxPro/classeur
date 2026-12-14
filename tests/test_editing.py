"""Retoucher le plan dans l'appli : chaque retouche réécrit plan.json, s'annule, et « Ranger » l'exécute."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from classeur import plan as plan_mod
from classeur.app import licence, server
from classeur.app.service import Service, ServiceError

from .conftest import snapshot
from .test_app import _all_files, _request


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)


def _analysed(service: Service, sandbox: Path) -> dict[str, Any]:
    return service.start_analysis(str(sandbox))["job"]["result"]


def _file(result: dict[str, Any], was: str) -> dict[str, Any]:
    return next(f for f in _all_files(result["tree"]) if f["was"] == was)


def _planned(sandbox: Path, src: str) -> str | None:
    return next((m.dst for m in plan_mod.Plan.load(sandbox).moves if m.src == src), None)


def test_moving_a_file_rewrites_the_plan_and_nothing_on_disk(service: Service, sandbox: Path) -> None:
    before = snapshot(sandbox)
    invoice = _file(_analysed(service, sandbox), "facture.pdf")

    status = service.edit_plan({"op": "deplacer", "fichiers": [invoice["id"]], "dossier": "Mes choix"})

    assert _planned(sandbox, "facture.pdf") == f"Mes choix/{invoice['name']}"
    assert _file(status["job"]["result"], "facture.pdf")["name"] == invoice["name"]
    assert status["job"]["result"]["edited"] is True
    assert snapshot(sandbox) == before


def test_edits_wait_for_an_analysis(service: Service) -> None:
    with pytest.raises(ServiceError, match="Analyse"):
        service.edit_plan({"op": "deplacer", "fichiers": [0], "dossier": "A"})


def test_renaming_needs_a_licence_but_moving_does_not(service: Service, sandbox: Path) -> None:
    invoice = _file(_analysed(service, sandbox), "facture.pdf")

    with pytest.raises(ServiceError, match="licence"):
        service.edit_plan({"op": "renommer_fichier", "fichier": invoice["id"], "nom": "Ma facture"})
    service.edit_plan({"op": "laisser", "fichiers": [invoice["id"]]})

    service.activate(licence.DEMO_KEY)
    service.edit_plan({"op": "style_noms", "style": "court"})
    assert service.status()["job"]["result"]["style"] == "court"


def test_a_refused_edit_says_why_and_changes_nothing(service: Service, sandbox: Path) -> None:
    _analysed(service, sandbox)
    plan_before = (sandbox / ".classeur" / "plan.json").read_text(encoding="utf-8")

    with pytest.raises(ServiceError, match="dossier"):
        service.edit_plan({"op": "deplacer", "fichiers": [0], "dossier": "../dehors"})
    with pytest.raises(ServiceError, match="pas possible"):
        service.edit_plan({"op": "supprimer", "fichiers": [0]})

    assert (sandbox / ".classeur" / "plan.json").read_text(encoding="utf-8") == plan_before


def test_undo_and_reset_bring_back_the_plan(service: Service, sandbox: Path) -> None:
    invoice = _file(_analysed(service, sandbox), "facture.pdf")
    proposed = _planned(sandbox, "facture.pdf")

    service.edit_plan({"op": "deplacer", "fichiers": [invoice["id"]], "dossier": "A"})
    service.edit_plan({"op": "deplacer", "fichiers": [invoice["id"]], "dossier": "B"})
    service.undo_edit()
    assert _planned(sandbox, "facture.pdf") == f"A/{invoice['name']}"

    status = service.reset_plan()
    assert _planned(sandbox, "facture.pdf") == proposed
    assert status["job"]["result"]["edited"] is False

    service.undo_edit()  # revenir au plan proposé s'annule aussi
    assert _planned(sandbox, "facture.pdf") == f"A/{invoice['name']}"


def test_nothing_to_undo_is_said_plainly(service: Service, sandbox: Path) -> None:
    _analysed(service, sandbox)
    with pytest.raises(ServiceError, match="Aucune modification"):
        service.undo_edit()


def test_rangement_follows_the_edited_plan_and_undo_restores(service: Service, sandbox: Path) -> None:
    before = snapshot(sandbox)
    result = _analysed(service, sandbox)
    invoice = _file(result, "facture.pdf")
    photo = _file(result, "IMG_2041.jpg")
    service.edit_plan({"op": "deplacer", "fichiers": [invoice["id"]], "dossier": "Mes choix"})
    service.edit_plan({"op": "laisser", "fichiers": [photo["id"]]})
    service.activate(licence.DEMO_KEY)

    service.apply(str(sandbox))

    assert (sandbox / "Mes choix" / invoice["name"]).is_file()
    assert (sandbox / "IMG_2041.jpg").is_file()
    service.undo(str(sandbox))
    assert snapshot(sandbox) == before


def test_edits_go_through_the_local_api(service: Service, sandbox: Path) -> None:
    invoice = _file(_analysed(service, sandbox), "facture.pdf")
    local = server.start(service)
    try:
        edit = {"edit": {"op": "deplacer", "fichiers": [invoice["id"]], "dossier": "Mes choix"}}
        status, _, raw = _request(local, "POST", "/api/plan/edit", json.dumps(edit).encode(), token=local.token)
        assert status == 200 and json.loads(raw)["ok"] is True
        status, _, raw = _request(local, "POST", "/api/plan/undo", b"{}", token=local.token)
        assert status == 200
        status, _, raw = _request(local, "POST", "/api/plan/reset", b"{}", token=local.token)
        assert status == 200
    finally:
        local.stop()
