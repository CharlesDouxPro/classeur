"""L'espace de travail dans l'appli : le suivre, le retrouver au lancement, le voir changer.

La logique des changements est testée dans test_workspace.py ; ici, le service, les réglages, la
surveillance (watchfiles) et l'API.
"""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from classeur.app import licence, server
from classeur.app import settings as settings_mod
from classeur.app.live import LiveWorkspace
from classeur.app.service import Service, ServiceError

from .conftest import write_file

WATCH_TIMEOUT_S = 10  # FSEvents prévient en moins d'une seconde ; de la marge pour la CI


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)


def test_following_a_folder_shows_it_in_the_status(service: Service, folder: Path) -> None:
    status = service.follow(str(folder))

    workspace = status["workspace"]
    assert (workspace["folder"], workspace["name"], workspace["state"]) == (str(folder), "Mon classeur", "ready")
    assert (workspace["files"], workspace["folders"]) == (4, 2)
    assert [c["kind"] for c in workspace["changes"]] == ["followed"]


def test_the_followed_folder_comes_back_at_the_next_launch(tmp_path: Path, folder: Path) -> None:
    Service(tmp_path / "appli", background=False).follow(str(folder))
    (folder / "notes.txt").unlink()

    relaunched = Service(tmp_path / "appli", background=False)
    relaunched.start_workspace()

    workspace = relaunched.status()["workspace"]
    assert workspace["folder"] == str(folder)
    assert [(c["kind"], c["path"], c["offline"]) for c in workspace["changes"]][:1] == [("removed", "notes.txt", True)]


def test_unfollowing_forgets_the_folder(tmp_path: Path, folder: Path) -> None:
    service = Service(tmp_path / "appli", background=False)
    service.follow(str(folder))

    status = service.unfollow()

    assert status["workspace"] is None
    relaunched = Service(tmp_path / "appli", background=False)
    relaunched.start_workspace()
    assert relaunched.status()["workspace"] is None


def test_a_folder_the_app_would_not_tidy_cannot_be_followed(tmp_path: Path, folder: Path) -> None:
    sandboxes_only = Service(tmp_path / "appli", background=False, real_folders=False)

    with pytest.raises(ServiceError, match="bacs à sable"):
        sandboxes_only.follow(str(folder))
    with pytest.raises(ServiceError, match="n'existe pas"):
        sandboxes_only.follow(str(tmp_path / "absent"))
    assert sandboxes_only.status()["workspace"] is None


def test_the_tree_of_the_followed_folder(service: Service, folder: Path) -> None:
    with pytest.raises(ServiceError, match="Suis d'abord"):
        service.workspace_tree()
    service.follow(str(folder))

    tree = service.workspace_tree()

    assert (tree["root"], tree["files"]) == ("Mon classeur", 4)


def test_a_rangement_in_the_followed_folder_is_one_change(service: Service, sandbox: Path) -> None:
    service.follow(str(sandbox))
    service.start_analysis(str(sandbox))
    service.activate(licence.DEMO_KEY)

    moved = service.apply(str(sandbox))["moved"]
    after_apply = service.status()["workspace"]["changes"]
    restored = service.undo(str(sandbox))["restored"]
    after_undo = service.status()["workspace"]["changes"]

    assert [(c["kind"], c["count"]) for c in after_apply[:1]] == [("tidied", moved)]
    assert [(c["kind"], c["count"]) for c in after_undo[:2]] == [("tidied", restored), ("tidied", moved)]
    assert len(after_undo) == 3  # suivi, rangement, annulation : aucun déplacement compté un par un


def test_the_watcher_sees_a_new_file_within_seconds(folder: Path) -> None:
    live = LiveWorkspace(folder, watch=True)
    live.start()
    try:
        _wait(lambda: live.status()["state"] == "ready")  # la première vérification suit la mise en route
        version = live.status()["version"]

        write_file(folder, "Projet Atlas/Budget.txt", "Budget du projet Atlas")

        _wait(lambda: live.status()["version"] > version)
        assert [(c["kind"], c["path"]) for c in live.status()["changes"][:1]] == [("added", "Projet Atlas/Budget.txt")]
    finally:
        live.stop()


def test_a_missing_folder_is_reported_and_kept(folder: Path, tmp_path: Path) -> None:
    live = LiveWorkspace(folder, watch=False)
    live.start()
    away = folder.rename(tmp_path / "ailleurs")

    live.check()

    status = live.status()
    assert (status["state"], status["files"]) == ("missing", 4)
    away.rename(folder)
    live.check()
    assert live.status()["state"] == "ready"


def test_the_watcher_ignores_what_classeur_writes_for_itself(folder: Path) -> None:
    live = LiveWorkspace(folder, watch=False)

    assert not live.wanted(str(folder / ".classeur" / "espace.db-journal"))
    assert not live.wanted(str(folder / "Factures" / ".DS_Store"))
    assert live.wanted(str(folder / "Factures" / "2025-03 Facture.pdf"))


def test_unreadable_settings_count_as_none(tmp_path: Path) -> None:
    (tmp_path / settings_mod.SETTINGS).write_text("{pas du json", encoding="utf-8")

    assert settings_mod.load(tmp_path) == {}

    settings_mod.save(tmp_path, workspace="/un/dossier")
    assert settings_mod.load(tmp_path) == {"workspace": "/un/dossier"}


def test_following_through_the_api(service: Service, folder: Path) -> None:
    local = server.start(service)
    try:
        followed = _post(local, "/api/workspace", {"folder": str(folder)})
        tree = _post(local, "/api/workspace/tree", {})
        forgotten = _post(local, "/api/workspace/forget", {})
    finally:
        local.stop()

    assert followed["workspace"]["files"] == 4
    assert tree["files"] == 4
    assert forgotten["workspace"] is None


def _post(local: server.LocalServer, path: str, body: dict[str, Any]) -> Any:
    request = urllib.request.Request(
        f"http://127.0.0.1:{local.port}{path}",
        data=json.dumps(body).encode(),
        headers={server.TOKEN_HEADER: local.token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        payload = json.loads(response.read())
    assert payload["ok"], payload["error"]
    return payload["data"]


def _wait(condition, timeout: float = WATCH_TIMEOUT_S) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("délai dépassé")
        time.sleep(0.05)
