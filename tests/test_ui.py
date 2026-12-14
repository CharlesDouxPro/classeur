"""La fenêtre de l'appli, pilotée par Playwright dans un Chrome invisible : retoucher le plan à la souris.

Sauté si Playwright n'est pas installé (la CI ordinaire) :

    uv run --with playwright pytest tests/test_ui.py
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from classeur import agent_install
from classeur import plan as plan_mod
from classeur.app import licence, server
from classeur.app.agent_desk import AgentDesk
from classeur.app.service import Service

from .conftest import snapshot
from .test_agent import MODEL, TO_ARCHIVES, _answering, _server

sync_api = pytest.importorskip("playwright.sync_api")

TIMEOUT_MS = 60_000  # l'analyse du bac de test prend quelques secondes


@pytest.fixture
def page(tmp_path: Path, sandbox: Path) -> Iterator[object]:
    service = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", real_folders=False)
    with _window(service, sandbox) as tab:
        yield tab


@contextmanager
def _window(service: Service, sandbox: Path) -> Iterator[object]:
    """La page de l'appli servie par *service*, le plan de *sandbox* déjà affiché."""
    local = server.start(service)
    with sync_api.sync_playwright() as p:
        browser = _launch(p)
        if browser is None:
            local.stop()
            pytest.skip("Ni Chromium de Playwright ni Chrome : `playwright install chromium`")
        # Assez haut pour tout voir : un glisser de Playwright qui fait défiler la page part d'une autre ligne
        tab = browser.new_page(viewport={"width": 1200, "height": 2400})
        errors: list[str] = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.goto(local.url)
        tab.fill("#folder", str(sandbox))
        tab.click("#analyse")
        tab.wait_for_selector("#result:not([hidden]) .file", timeout=TIMEOUT_MS)
        yield tab
        assert errors == [], errors
        browser.close()
    local.stop()


def _launch(p):
    """Le Chromium de Playwright, sinon le Chrome installé ; None si aucun des deux."""
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(headless=True, **options)
        except sync_api.Error:
            continue
    return None


def _planned(sandbox: Path) -> dict[str, str]:
    return {m.src: m.dst for m in plan_mod.Plan.load(sandbox).moves}


def _row(page, was: str):
    """La ligne du fichier qui était exactement à *was* (« vieux/facture.pdf » ne compte pas)."""
    return page.locator(".file", has=page.locator(".was", has_text=re.compile(rf"^{re.escape(was)}$"))).first


def test_dragging_a_file_onto_a_folder_rewrites_the_plan_only(page, sandbox: Path) -> None:
    before = snapshot(sandbox)
    target = page.locator("summary[data-folder]").last
    folder = target.get_attribute("data-folder")
    row = _row(page, "facture.pdf")
    name = row.locator(".name").inner_text()

    row.drag_to(target)

    page.wait_for_function("() => !document.querySelector('#edit-undo').disabled")
    assert _planned(sandbox)["facture.pdf"] == f"{folder}/{name}"
    assert snapshot(sandbox) == before


def test_select_several_then_leave_them_in_place_and_undo(page, sandbox: Path) -> None:
    first = page.locator("#tree .file").nth(0)
    second = page.locator("#tree .file").nth(1)
    first.click()
    second.click(modifiers=["Shift"])
    assert page.locator("#tree .file.selected").count() == 2

    page.click("button[data-drop='keep']")
    page.wait_for_selector("#kept:not([hidden])")
    assert page.locator("#kept .file").count() == 2

    page.keyboard.press("Meta+z")  # macOS ; Control+Z ailleurs : les deux sont écoutés
    page.wait_for_selector("#kept[hidden]", state="attached")
    assert page.locator("#kept .file").count() == 0


def test_move_to_a_new_folder_with_the_keyboard(page, sandbox: Path) -> None:
    row = _row(page, "facture.pdf")
    row.click()
    page.keyboard.press("Enter")
    page.fill("#move-filter", "Mes choix")
    page.keyboard.press("ArrowDown")  # aucun dossier ne correspond : la seule option est « Nouveau dossier »
    page.keyboard.press("Enter")

    page.wait_for_selector("summary[data-folder='Mes choix']")
    assert _planned(sandbox)["facture.pdf"].startswith("Mes choix/")


def test_renaming_without_a_licence_opens_the_licence_window(page) -> None:
    page.locator("#tree .file").first.dblclick()
    page.wait_for_selector("#licence-dialog[open]")
    assert "Renommer demande une licence" in page.inner_text("#licence-lead")


def test_tree_view_shows_folders_then_files_and_takes_drops(page, sandbox: Path) -> None:
    page.click("#result [data-view='graph']")
    page.wait_for_selector(".graph .gfolder")
    assert page.locator(".graph .file").count() == 0  # fichiers repliés : « 12 fichiers ▸ »

    chip = page.locator(".graph .chip").first
    folder = chip.get_attribute("data-folder")
    chip.click()
    leaf = page.locator(".graph .file").first
    leaf_id = int(leaf.get_attribute("data-id"))
    was = leaf.get_attribute("title").split("\nAvant : ")[1]
    target = page.locator(".graph .gfolder").last
    destination = target.get_attribute("data-folder")
    assert destination != folder

    leaf.drag_to(target)

    page.wait_for_function("() => !document.querySelector('#edit-undo').disabled")
    moved = page.locator(f".graph .file[data-id='{leaf_id}']")
    assert moved.count() == 1  # le dossier qui l'a reçu montre ses fichiers
    assert _planned(sandbox)[was].startswith(f"{destination}/")
    page.reload()
    page.wait_for_selector(".graph .gfolder")  # le choix de vue est gardé


def test_preview_is_blurred_then_sharp_once_the_licence_is_active(page) -> None:
    _row(page, "facture.pdf").click()
    page.wait_for_selector("#preview-figure img")
    assert page.is_visible("#preview-lock")
    assert page.inner_text("#preview-was") == "Avant : facture.pdf"
    blurred = page.get_attribute("#preview-figure img", "src")

    page.click("#preview-unlock")
    page.fill("#licence-key", licence.DEMO_KEY)
    page.click("#licence-submit")

    page.wait_for_selector("#preview-lock", state="hidden")
    assert page.get_attribute("#preview-figure img", "src") != blurred
    assert page.is_visible("#preview-open")


def test_the_agent_installs_then_its_proposal_is_applied_in_one_click(
    tmp_path: Path, sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_install, "MODEL_SIZE", len(MODEL))
    monkeypatch.setattr(agent_install, "MODEL_SHA256", hashlib.sha256(MODEL).hexdigest())
    desk = AgentDesk(tmp_path / "appli", load_chat=lambda path: _answering(TO_ARCHIVES), opener=_server(MODEL))
    desk.engine = True  # le moteur llama.cpp n'est pas forcément installé pour les tests
    service = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", real_folders=False, agent=desk)
    service.activate(licence.DEMO_KEY)
    before = snapshot(sandbox)

    with _window(service, sandbox) as page:
        page.click("#agent-install")
        page.wait_for_selector("#agent-form:not([hidden])")
        _row(page, "facture.pdf").click()
        assert "1 fichier choisi" in page.inner_text("#agent-scope")
        page.fill("#agent-input", "range ça dans un dossier Archives de l'agent")
        page.press("#agent-input", "Enter")
        page.wait_for_selector("#agent-answer:not([hidden])")
        assert "Archives de l'agent" in page.inner_text("#agent-lines")
        page.click("#agent-apply")
        page.wait_for_selector("#agent-answer", state="hidden")

    assert _planned(sandbox)["facture.pdf"].startswith("Archives de l'agent/")
    assert snapshot(sandbox) == before


def test_my_classeur_shows_the_followed_folder_and_what_arrives(tmp_path: Path, sandbox: Path) -> None:
    """La carte « Mon classeur » : suivre un dossier, le voir en liste et en arbre, puis voir arriver
    un fichier posé dans le Finder (surveillance réelle, sans recharger la page)."""
    service = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", real_folders=False)
    local = server.start(service)
    try:
        with sync_api.sync_playwright() as p:
            browser = _launch(p)
            if browser is None:
                pytest.skip("Ni Chromium de Playwright ni Chrome : `playwright install chromium`")
            tab = browser.new_page(viewport={"width": 1200, "height": 1600})
            errors: list[str] = []
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.goto(local.url)

            tab.fill("#ws-folder", str(sandbox))
            tab.click("#ws-follow")
            tab.wait_for_selector('#ws-state[data-state="ready"]', timeout=TIMEOUT_MS)
            tab.wait_for_selector("#ws-tree summary")
            assert sandbox.name in tab.inner_text("#ws-name")
            assert "classeur suit ce dossier" in tab.inner_text("#ws-changes")

            (sandbox / "Bon de commande Atlas.txt").write_text("Bon de commande du projet Atlas", encoding="utf-8")
            tab.wait_for_selector("#ws-changes li:has-text('Arrivé : Bon de commande Atlas.txt')", timeout=TIMEOUT_MS)
            tab.wait_for_selector("#ws-tree .file:has-text('Bon de commande Atlas.txt') .badge-change")

            tab.click("#workspace .view[data-view='graph']")
            tab.wait_for_selector("#ws-tree .graph.readonly")
            assert tab.locator("#ws-tree [draggable='true']").count() == 0
            assert tab.locator("#ws-tree .folder-actions").count() == 0
            assert errors == [], errors
            browser.close()
    finally:
        local.stop()
        service.close()


def test_a_folder_added_to_my_classeur_joins_its_neighbours_then_comes_back(tmp_path: Path, folder: Path) -> None:
    """« Ajouter un dossier… » : préparer, voir où va chaque arrivant, ranger, puis tout remettre."""
    from classeur.safety import MARKER

    from .conftest import write_file

    inbox = tmp_path / "Boîte d'arrivée"
    write_file(inbox, "facture mars.txt", "Facture Électra Énergie mars 2025, 81 euros")
    for root in (folder, inbox):
        (root / MARKER).write_text("", encoding="utf-8")
    before = snapshot(inbox)
    service = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", real_folders=False)
    service.activate(licence.DEMO_KEY)
    local = server.start(service)
    try:
        with sync_api.sync_playwright() as p:
            browser = _launch(p)
            if browser is None:
                pytest.skip("Ni Chromium de Playwright ni Chrome : `playwright install chromium`")
            tab = browser.new_page(viewport={"width": 1200, "height": 2000})
            errors: list[str] = []
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.goto(local.url)
            tab.fill("#ws-folder", str(folder))
            tab.click("#ws-follow")
            tab.wait_for_selector('#ws-state[data-state="ready"]', timeout=TIMEOUT_MS)

            tab.click("#ws-add")
            tab.fill("#ws-add-folder", str(inbox.resolve()))
            tab.click("#ws-add-go")
            tab.wait_for_selector("#result:not([hidden]) .file", timeout=TIMEOUT_MS)
            assert "Arrivants de « Boîte d'arrivée »" in tab.inner_text("#result-title")
            factures = tab.locator("#tree details", has=tab.locator("summary .name", has_text="Factures"))
            assert "2 déjà rangés" in factures.locator("summary").inner_text()
            assert factures.locator(".file").count() == 1
            assert tab.inner_text("#apply") == "Ranger les arrivants"

            tab.click("#apply")
            assert "faire entrer 1 fichier" in tab.inner_text("#confirm-text")
            tab.click("#confirm-form button[type='submit']")
            tab.wait_for_selector("#message:has-text('entrés dans ton classeur')", timeout=TIMEOUT_MS)
            assert not (inbox / "facture mars.txt").exists()

            tab.click("#undo")
            tab.wait_for_selector("#message:has-text('remis à leur place')", timeout=TIMEOUT_MS)
            assert errors == [], errors
            browser.close()
    finally:
        local.stop()
        service.close()
    assert snapshot(inbox) == before
