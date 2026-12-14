"""« Ajouter un dossier… » : faire entrer les fichiers d'un dossier dans le classeur suivi.

Toujours dans des bacs à sable : le classeur et la boîte d'arrivée sont des dossiers de test.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from classeur import plan as plan_mod
from classeur.plan import Move, Plan
from classeur.safety import MARKER, STATE_DIR
from classeur.scan import sha256_of

from .conftest import snapshot, write_file


def _sandboxed(root: Path) -> Path:
    (root / MARKER).write_text("", encoding="utf-8")
    return root


@pytest.fixture
def workspace(folder: Path) -> Path:
    return _sandboxed(folder)


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    """La boîte d'arrivée : à côté du classeur, sur le même disque."""
    root = tmp_path / "Boîte d'arrivée"
    write_file(root, "facture mars.txt", "Facture Électra Énergie mars 2025, 81 euros")
    write_file(root, "scans/devis toiture.txt", "Devis pour la réfection de la toiture, 4 200 euros")
    return _sandboxed(root.resolve())


def _import_plan(workspace: Path, inbox: Path, moves: dict[str, str]) -> Plan:
    return Plan(
        root=str(workspace),
        created_at="2026-12-14T10:00:00",
        moves=[Move(src=src, dst=dst, sha256=sha256_of(inbox / src), doc_type="") for src, dst in moves.items()],
        source=str(inbox),
    )


MOVES = {"facture mars.txt": "Factures/2025-03 Facture Électra.txt", "scans/devis toiture.txt": "Maison/Devis toiture.txt"}


def _journal_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ------------------------------------------------------------------ le plan


def test_arrivals_enter_by_rename_and_undo_puts_them_back(workspace: Path, inbox: Path) -> None:
    before_workspace, before_inbox = snapshot(workspace), snapshot(inbox)
    inode = (inbox / "facture mars.txt").stat().st_ino

    report = plan_mod.import_files(workspace, _import_plan(workspace, inbox, MOVES))

    assert report.moved == 2 and report.skipped == []
    arrived = workspace / "Factures/2025-03 Facture Électra.txt"
    assert arrived.stat().st_ino == inode  # déplacé, pas copié
    assert not (inbox / "facture mars.txt").exists()
    assert (inbox / "scans").is_dir()  # les dossiers d'origine restent, même vides
    entries = _journal_lines(report.journal)
    assert entries[0]["op"] == "begin" and entries[0]["kind"] == "import" and entries[-1] == {"op": "done"}
    assert plan_mod.unfinished(workspace) is None

    restored = plan_mod.undo(workspace).restored

    assert restored == 2
    assert snapshot(workspace) == before_workspace
    assert snapshot(inbox) == before_inbox
    assert not (workspace / "Maison").exists()  # le dossier créé pour l'arrivant est retiré


def test_undo_refuses_when_the_source_folder_was_replaced(workspace: Path, inbox: Path) -> None:
    plan_mod.import_files(workspace, _import_plan(workspace, inbox, MOVES))
    inbox.rename(inbox.with_name("Ancienne boîte"))
    inbox.mkdir()
    _sandboxed(inbox)  # un autre dossier, au même nom

    with pytest.raises(ValueError, match="n'est plus le même"):
        plan_mod.undo(workspace)

    assert (workspace / "Factures/2025-03 Facture Électra.txt").is_file()  # rien n'a bougé
    assert list((workspace / STATE_DIR).glob("journal-*.jsonl"))  # l'annulation reste possible plus tard


def test_arrivals_never_overwrite_and_skip_changed_files(workspace: Path, inbox: Path) -> None:
    the_plan = _import_plan(workspace, inbox, MOVES | {"facture mars.txt": "Factures/2025-01 Facture Électra.txt"})
    (inbox / "scans/devis toiture.txt").write_text("changé depuis le plan", encoding="utf-8")
    before = snapshot(workspace)

    report = plan_mod.import_files(workspace, the_plan)

    assert report.moved == 0
    assert any("existe déjà" in line for line in report.skipped)
    assert any("modifié depuis le plan" in line for line in report.skipped)
    assert snapshot(workspace) == before


def test_a_folder_inside_the_workspace_or_on_another_disk_cannot_enter(
    workspace: Path, inbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inside = _sandboxed(workspace / "Factures")
    with pytest.raises(ValueError, match="dans ton classeur"):
        plan_mod.check_arrivals_folder(inside, workspace)
    with pytest.raises(ValueError, match="dans ton classeur"):
        plan_mod.check_arrivals_folder(workspace, inside)

    real_device = plan_mod._device
    monkeypatch.setattr(plan_mod, "_device", lambda path: real_device(path) + (path == inbox))
    with pytest.raises(ValueError, match="autre disque"):
        plan_mod.import_files(workspace, _import_plan(workspace, inbox, MOVES))
    assert (inbox / "facture mars.txt").is_file()


# ------------------------------------------------------- arrêt en route


class PowerCut(BaseException):
    """L'ordinateur s'éteint : le processus meurt, rien ne s'exécute après (pas de retour arrière)."""


@pytest.mark.parametrize("stop_at", ["déplacement", "journal"])
@pytest.mark.parametrize("step", [1, 2])
def test_a_rangement_stopped_halfway_is_spotted_and_undone(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, stop_at: str, step: int
) -> None:
    """Le journal est écrit avant chaque étape : arrêté net pendant un déplacement ou juste avant
    d'écrire une ligne, rien ne reste caché sous un nom temporaire."""
    from classeur import pipeline
    from classeur.scan import scan

    records, _ = scan(sandbox, pipeline.fiche_runner()[0])
    _, the_plan = pipeline.propose(sandbox, records)
    before = snapshot(sandbox)
    owner, name = (os, "rename") if stop_at == "déplacement" else (plan_mod._Journal, "write")
    real, calls = getattr(owner, name), []
    stop = 4 if step == 1 else len(the_plan.moves) + 4  # vers des noms temporaires, puis vers les dossiers

    def stopping(*args: object) -> None:
        calls.append(args)
        if len(calls) == stop:
            raise PowerCut
        real(*args)

    monkeypatch.setattr(owner, name, stopping)
    with pytest.raises(PowerCut):
        plan_mod.apply(sandbox, the_plan)
    monkeypatch.setattr(owner, name, real)

    assert plan_mod.unfinished(sandbox) is not None
    with pytest.raises(ValueError, match="arrêté en route"):  # rien d'autre avant de l'avoir défait
        plan_mod.apply(sandbox, the_plan)
    plan_mod.undo(sandbox)
    assert snapshot(sandbox) == before
    assert not list(sandbox.rglob(".classeur-tmp-*"))


@pytest.mark.parametrize("step", [1, 2])
def test_an_error_halfway_is_undone_at_once(sandbox: Path, monkeypatch: pytest.MonkeyPatch, step: int) -> None:
    """Disque plein, dossier en lecture seule… : l'erreur remonte, et tout est déjà remis comme avant."""
    from classeur import pipeline
    from classeur.scan import scan

    records, _ = scan(sandbox, pipeline.fiche_runner()[0])
    _, the_plan = pipeline.propose(sandbox, records)
    before = snapshot(sandbox)
    real, calls = os.rename, []
    stop = 4 if step == 1 else len(the_plan.moves) + 4

    def failing(*args: object) -> None:
        calls.append(args)
        if len(calls) == stop:
            raise OSError("disque plein")
        real(*args)

    monkeypatch.setattr(os, "rename", failing)
    with pytest.raises(OSError, match="disque plein"):
        plan_mod.apply(sandbox, the_plan)
    monkeypatch.setattr(os, "rename", real)

    assert snapshot(sandbox) == before
    assert plan_mod.unfinished(sandbox) is None
    assert not list(sandbox.rglob(".classeur-tmp-*"))


def test_destinations_differing_only_by_case_never_overwrite(sandbox: Path) -> None:
    """Sur APFS ou NTFS, « Docs/f.txt » et « docs/F.txt » sont la même place."""
    write_file(sandbox, "a.txt", "AAA")
    write_file(sandbox, "b.txt", "BBB")
    moves = [
        plan_mod.Move("a.txt", "Docs/f.txt", sha256_of(sandbox / "a.txt"), "note"),
        plan_mod.Move("b.txt", "docs/F.txt", sha256_of(sandbox / "b.txt"), "note"),
    ]
    the_plan = plan_mod.Plan(root=str(sandbox), created_at="2026-12-14", moves=moves)

    report = plan_mod.apply(sandbox, the_plan)

    assert report.moved == 1
    assert any("destination en double" in reason for reason in report.skipped)
    assert (sandbox / "b.txt").read_text(encoding="utf-8") == "BBB"


def test_a_file_that_cannot_come_back_is_named_and_undo_can_be_retried(workspace: Path, inbox: Path) -> None:
    """Un fichier du même nom est revenu dans la boîte d'arrivée : l'arrivant reste dans le classeur, nommé."""
    plan_mod.import_files(workspace, _import_plan(workspace, inbox, MOVES))
    write_file(inbox, "facture mars.txt", "nouvelle facture téléchargée depuis")  # la place est reprise

    report = plan_mod.undo(workspace)

    assert report.restored == 1
    assert report.left == ("Factures/2025-03 Facture Électra.txt : sa place d'origine est prise",)
    assert report.journal.exists()  # gardé : l'annulation se relance une fois la place libre
    (inbox / "facture mars.txt").unlink()
    again = plan_mod.undo(workspace)
    assert (again.restored, again.left) == (1, ())
    assert (inbox / "facture mars.txt").is_file()


def test_a_journal_that_cannot_start_leaves_nothing_behind(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(self: object, entry: dict) -> None:
        raise OSError("disque plein")

    monkeypatch.setattr(plan_mod._Journal, "write", full)
    with pytest.raises(OSError):
        plan_mod._Journal(sandbox, "plan")
    assert plan_mod.unfinished(sandbox) is None
    assert not list((sandbox / ".classeur").glob("journal-*"))


def test_old_journals_are_never_taken_for_unfinished(workspace: Path) -> None:
    journal = workspace / STATE_DIR / "journal-20250101-000000-000000.jsonl"
    journal.parent.mkdir(exist_ok=True)
    journal.write_text('{"op": "move", "src": "a.txt", "dst": "b.txt"}\n', encoding="utf-8")

    assert plan_mod.unfinished(workspace) is None


def test_a_last_line_cut_by_a_crash_is_ignored(workspace: Path, inbox: Path) -> None:
    report = plan_mod.import_files(workspace, _import_plan(workspace, inbox, MOVES))
    lines = report.journal.read_text(encoding="utf-8").splitlines()[:-1]  # sans « done »
    report.journal.write_text("\n".join(lines) + '\n{"op": "imp', encoding="utf-8")

    assert plan_mod.unfinished(workspace) == report.journal
    assert plan_mod.undo(workspace).restored == 2
    assert (inbox / "facture mars.txt").is_file()


# ------------------------------------------------------- dans l'appli


@pytest.fixture
def service(tmp_path: Path):
    from classeur.app import licence
    from classeur.app.service import Service

    app = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)
    yield app
    app.close()


def _arrivals_plan(service, workspace: Path, inbox: Path) -> dict:
    write_file(inbox, "copie des notes.txt", "Idées en vrac")  # identique à notes.txt du classeur
    service.follow(str(workspace))
    status = service.start_import(str(inbox))
    assert status["job"]["state"] == "done", status["job"]
    return status["job"]["result"]


def _files(node: dict) -> list[dict]:
    found = [file | {"folder": node["path"]} for file in node["files"]]
    for child in node["folders"]:
        found += _files(child)
    return found


def test_adding_a_folder_needs_a_followed_folder(service, inbox: Path) -> None:
    from classeur.app.service import ServiceError

    with pytest.raises(ServiceError, match="Suis d'abord un dossier"):
        service.start_import(str(inbox))


def test_a_folder_inside_the_followed_folder_cannot_be_added(service, workspace: Path) -> None:
    from classeur.app.service import ServiceError

    service.follow(str(workspace))
    with pytest.raises(ServiceError, match="dans ton classeur"):
        service.start_import(str(workspace / "Factures"))


def test_arrivals_join_their_neighbours_and_twins_stay_put(service, workspace: Path, inbox: Path) -> None:
    result = _arrivals_plan(service, workspace, inbox)

    assert result["arrivals"] == {"source": "Boîte d'arrivée", "count": 3, "present": 4}
    arrived = {file["was"]: file for file in _files(result["tree"])}
    invoice = arrived["Boîte d'arrivée/facture mars.txt"]
    assert invoice["folder"] == "Factures" and invoice["moved"]  # avec les deux autres factures Électra
    assert "Boîte d'arrivée/scans/devis toiture.txt" in arrived
    assert all(not file["name"].startswith("2025-01") for file in _files(result["tree"]))  # le classeur n'y est pas listé
    factures = next(node for node in result["tree"]["folders"] if node["path"] == "Factures")
    assert factures["pinned"] == 2
    (twin,) = result["kept"]
    assert twin["note"] == "déjà dans ton classeur : notes.txt"
    assert service.preview(invoice["id"])["was"] == "facture mars.txt"  # lu dans la boîte d'arrivée


def test_files_already_in_the_classeur_never_move_in_the_plan(service, workspace: Path, inbox: Path) -> None:
    from classeur.app import licence
    from classeur.app.service import ServiceError

    write_file(workspace, "Maison/Travaux/2025/Toiture/Devis/ancien devis.txt", "Ancien devis de toiture, 3 900 euros")
    result = _arrivals_plan(service, workspace, inbox)
    service.activate(licence.DEMO_KEY)
    devis = next(file for file in _files(result["tree"]) if "devis toiture" in file["was"])
    pinned_id = 0  # le premier fichier du classeur

    with pytest.raises(ServiceError, match="déjà rangé"):
        service.edit_plan({"op": "deplacer", "fichiers": [pinned_id], "dossier": "Divers"})
    with pytest.raises(ServiceError, match="déjà dans ton classeur"):
        service.edit_plan({"op": "renommer_dossier", "dossier": "Factures", "nom": "Mes factures"})
    deep = "Maison/Travaux/2025/Toiture/Devis"  # 5 niveaux : existe déjà, donc accepté
    status = service.edit_plan({"op": "deplacer", "fichiers": [devis["id"]], "dossier": deep})
    moved = {file["id"]: file for file in _files(status["job"]["result"]["tree"])}
    assert moved[devis["id"]]["folder"] == deep
    with pytest.raises(ServiceError, match="niveaux"):
        service.edit_plan({"op": "deplacer", "fichiers": [devis["id"]], "dossier": "A/B/C/D/E"})


def test_arrivals_are_brought_in_then_undone(service, workspace: Path, inbox: Path) -> None:
    from classeur.app import licence
    from classeur.app.service import ServiceError

    _arrivals_plan(service, workspace, inbox)
    before_workspace, before_inbox = snapshot(workspace), snapshot(inbox)
    with pytest.raises(ServiceError, match="licence"):
        service.apply(str(workspace))
    service.activate(licence.DEMO_KEY)

    report = service.apply(str(workspace))

    assert report == {"moved": 2, "skipped": []}
    assert (workspace / "Factures").is_dir() and len(list((workspace / "Factures").iterdir())) == 3
    assert sorted(snapshot(inbox).keys() - {MARKER}) == ["copie des notes.txt"]  # le double est resté
    changes = service.status()["workspace"]["changes"]
    assert changes[0]["kind"] == "tidied" and changes[0]["count"] == 2

    assert service.undo(str(workspace)) == {"restored": 2, "left": [], "message": ""}
    assert snapshot(workspace) == before_workspace
    assert snapshot(inbox) == before_inbox


def test_a_rangement_stopped_halfway_is_undone_at_the_next_launch(tmp_path: Path, workspace: Path, inbox: Path) -> None:
    from classeur.app import licence
    from classeur.app.service import Service

    first = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)
    _arrivals_plan(first, workspace, inbox)
    before_workspace, before_inbox = snapshot(workspace), snapshot(inbox)
    first.activate(licence.DEMO_KEY)
    report = plan_mod.import_files(workspace, plan_mod.Plan.load(workspace), real_folder=True)
    first.close()
    journal = report.journal
    journal.write_text("\n".join(journal.read_text(encoding="utf-8").splitlines()[:-1]) + "\n", encoding="utf-8")

    relaunched = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)
    relaunched.start_workspace()

    assert snapshot(workspace) == before_workspace
    assert snapshot(inbox) == before_inbox
    assert "remis comme avant" in relaunched.status()["notice"]
    assert plan_mod.unfinished(workspace) is None
    relaunched.close()


def test_undo_in_the_app_says_which_files_stayed(service, workspace: Path, inbox: Path) -> None:
    from classeur.app import licence

    _arrivals_plan(service, workspace, inbox)
    service.activate(licence.DEMO_KEY)
    service.apply(str(workspace))
    write_file(inbox, "facture mars.txt", "une autre facture, arrivée depuis")

    report = service.undo(str(workspace))

    assert report["restored"] == 1
    assert "1 fichier(s) n'ont pas pu revenir" in report["message"]
    assert "sa place d'origine est prise" in report["message"]


def test_a_damaged_journal_at_launch_is_reported_and_the_folder_still_followed(tmp_path: Path, workspace: Path) -> None:
    from classeur.app import licence, settings
    from classeur.app.service import Service

    journal = workspace / STATE_DIR / "journal-20261214-120000-000000.jsonl"
    journal.parent.mkdir(exist_ok=True)
    journal.write_text('{"op": "begin", "version": 2, "kind": "plan"}\n{"op": "move"}\n', encoding="utf-8")
    settings.save(tmp_path / "appli", workspace=str(workspace))

    app = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)
    try:
        app.start_workspace()
        status = app.status()
    finally:
        app.close()

    assert "n'a pas pu tout remettre" in status["notice"]
    assert status["workspace"]["state"] == "ready"
