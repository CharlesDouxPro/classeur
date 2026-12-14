"""L'application de bureau, sans fenêtre : licence, service (analyser, appliquer, annuler), serveur local."""

from __future__ import annotations

import http.client
import json
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from classeur import pipeline, safety
from classeur import plan as plan_mod
from classeur import sandbox as sandbox_mod
from classeur.app import licence, server
from classeur.app.service import Service, ServiceError, app_dir

from .conftest import snapshot

ORG = "11111111-2222-3333-4444-555555555555"


class FakePolar:
    """Rejoue les réponses de l'API Polar et garde les appels reçus."""

    def __init__(self, *responses: tuple[int, dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.calls.append((url, payload))
        return self.responses.pop(0)


def selling(post: FakePolar) -> licence.Vendor:
    return licence.Vendor(organization_id=ORG, api_base="https://polar.test", post=post)


def offline(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    raise licence.LicenceError(licence.NETWORK_MESSAGE)


# --------------------------------------------------------------------------
# Licence
# --------------------------------------------------------------------------


def test_prototype_accepts_only_the_demo_key(tmp_path: Path) -> None:
    with pytest.raises(licence.LicenceError, match="démonstration"):
        licence.activate(tmp_path, "ABCD-EFGH-IJKL", licence.Vendor())
    assert licence.current(tmp_path) is None

    activated = licence.activate(tmp_path, " clsr-demo-2026 ", licence.Vendor())

    assert activated.key == licence.DEMO_KEY
    assert licence.current(tmp_path) == activated


def test_polar_activation_is_stored_without_the_computer_name(tmp_path: Path) -> None:
    polar = FakePolar((200, {"id": "act-1", "license_key": {"status": "granted"}}))

    activated = licence.activate(tmp_path, "CLASSEUR-KEY-1", selling(polar))

    url, payload = polar.calls[0]
    assert url == "https://polar.test/v1/customer-portal/license-keys/activate"
    assert payload == {
        "key": "CLASSEUR-KEY-1",
        "organization_id": ORG,
        "label": licence.ACTIVATION_LABEL,
        "conditions": {"machine": licence.machine_fingerprint()},
    }
    assert activated.activation_id == "act-1"
    assert licence.current(tmp_path) == activated


@pytest.mark.parametrize(("status", "message"), [(404, "n'existe pas"), (403, "2 ordinateurs"), (422, "format")])
def test_refused_keys_say_why_and_store_nothing(tmp_path: Path, status: int, message: str) -> None:
    with pytest.raises(licence.LicenceError, match=message):
        licence.activate(tmp_path, "CLASSEUR-KEY-1", selling(FakePolar((status, {"error": "x"}))))
    assert licence.current(tmp_path) is None


def test_activation_needs_the_network_once(tmp_path: Path) -> None:
    vendor = licence.Vendor(organization_id=ORG, post=offline)
    with pytest.raises(licence.LicenceError, match="une seule fois"):
        licence.activate(tmp_path, "CLASSEUR-KEY-1", vendor)


def test_revoked_licence_is_removed_but_offline_keeps_it(tmp_path: Path) -> None:
    licence.activate(tmp_path, "CLASSEUR-KEY-1", selling(FakePolar((200, {"id": "act-1"}))))

    later = datetime.now() + licence.CHECK_EVERY + timedelta(days=1)
    assert licence.revalidate(tmp_path, licence.Vendor(organization_id=ORG, post=offline), now=later) is not None
    polar = FakePolar((404, {"error": "ResourceNotFound"}))
    assert licence.revalidate(tmp_path, selling(polar), now=later) is None

    assert polar.calls[0][1]["activation_id"] == "act-1"
    assert licence.current(tmp_path) is None


def test_demo_licence_stops_working_once_sales_open(tmp_path: Path) -> None:
    licence.activate(tmp_path, licence.DEMO_KEY, licence.Vendor())
    assert licence.revalidate(tmp_path, selling(FakePolar())) is None


def test_keys_with_accents_or_typographic_dashes_are_refused_cleanly(tmp_path: Path) -> None:
    with pytest.raises(licence.LicenceError, match="refusée"):
        licence.activate(tmp_path, "CLSR–DÉMO–2026", licence.Vendor())


def test_revalidation_never_removes_a_key_activated_meanwhile(tmp_path: Path) -> None:
    licence.activate(tmp_path, "OLD-KEY", selling(FakePolar((200, {"id": "act-old"}))))

    def new_key_activated_during_the_check(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        licence.activate(tmp_path, "NEW-KEY", selling(FakePolar((200, {"id": "act-new"}))))
        return 404, {"error": "ResourceNotFound"}

    later = datetime.now() + licence.CHECK_EVERY + timedelta(days=1)
    licence.revalidate(tmp_path, licence.Vendor(organization_id=ORG, post=new_key_activated_during_the_check), now=later)

    kept = licence.current(tmp_path)
    assert kept is not None and kept.activation_id == "act-new"


def test_broken_http_answers_count_as_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(urllib.request, "urlopen", broken)
    with pytest.raises(licence.LicenceError, match="une seule fois"):
        licence._http_post("https://polar.test/x", {})


@pytest.mark.skipif(sys.platform == "win32", reason="droits POSIX")
def test_licence_file_is_private_to_the_user(tmp_path: Path) -> None:
    licence.activate(tmp_path, licence.DEMO_KEY, licence.Vendor())
    assert (tmp_path / licence.LICENCE_FILE).stat().st_mode & 0o777 == 0o600


def test_unreadable_licence_file_counts_as_no_licence(tmp_path: Path) -> None:
    (tmp_path / licence.LICENCE_FILE).write_text("{pas du json", encoding="utf-8")
    assert licence.current(tmp_path) is None


# --------------------------------------------------------------------------
# Service
# --------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)


def test_analysis_shows_every_file_once_and_moves_nothing(service: Service, sandbox: Path) -> None:
    before = snapshot(sandbox)

    status = service.start_analysis(str(sandbox))

    result = status["job"]["result"]
    assert status["job"]["state"] == "done"
    names = _all_files(result["tree"])
    assert len(names) == result["files"] > 0
    assert result["moves"] == sum(1 for f in names if f["moved"])
    assert "mon-site" in result["left_in_place"]
    assert snapshot(sandbox) == before
    assert (sandbox / ".classeur" / "plan.json").is_file()


def test_sandbox_mode_refuses_other_folders_untouched(tmp_path: Path) -> None:
    service = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False, real_folders=False)
    real = tmp_path / "Mes documents"
    real.mkdir()
    (real / "facture.pdf").write_bytes(b"%PDF-1.4")

    with pytest.raises(ServiceError, match="bacs à sable"):
        service.start_analysis(str(real))
    with pytest.raises(ServiceError, match="n'existe pas"):
        service.start_analysis(str(tmp_path / "absent"))

    assert sorted(p.name for p in real.iterdir()) == ["facture.pdf"]


def test_applying_needs_a_licence_and_undo_restores_everything(service: Service, sandbox: Path) -> None:
    before = snapshot(sandbox)
    service.start_analysis(str(sandbox))

    with pytest.raises(ServiceError, match="licence"):
        service.apply(str(sandbox))
    assert snapshot(sandbox) == before

    service.activate(licence.DEMO_KEY)
    report = service.apply(str(sandbox))
    assert report["moved"] > 0
    assert snapshot(sandbox) != before

    restored = service.undo(str(sandbox))
    assert restored["restored"] == report["moved"]
    assert snapshot(sandbox) == before


def test_apply_refuses_a_folder_that_was_not_analysed(service: Service, sandbox: Path) -> None:
    service.activate(licence.DEMO_KEY)
    with pytest.raises(ServiceError, match="Analyse"):
        service.apply(str(sandbox))


def test_undo_without_history_says_so(service: Service, sandbox: Path) -> None:
    with pytest.raises(ServiceError, match="Rien à annuler"):
        service.undo(str(sandbox))


def test_demo_sandbox_lives_in_the_app_folder(service: Service) -> None:
    demo = service.create_demo()

    folder = Path(demo["folder"])
    assert folder.parent == service.directory.resolve()
    assert demo["files"] > 10
    again = service.create_demo()
    assert again["folder"] == demo["folder"]


def test_the_demo_works_where_the_installed_app_keeps_its_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # L'appli installée range ses données sous ~/Library (Mac), APPDATA (Windows) ou ~/.local (Linux),
    # des dossiers que require_folder refuse à raison : le bac de démonstration doit marcher quand même.
    system = tmp_path / "Library"
    monkeypatch.setattr(safety, "_system_dirs", lambda: [system])
    service = Service(
        system / "classeur", vendor=licence.Vendor(), checkout_url="", background=False, real_folders=True
    )
    licence.activate(service.directory, licence.DEMO_KEY, licence.Vendor())

    demo = service.create_demo()["folder"]
    analysed = service.start_analysis(demo)
    applied = service.apply(demo)
    restored = service.undo(demo)

    assert analysed["job"]["state"] == "done"
    assert applied["moved"] > 0 and restored["restored"] == applied["moved"]


def test_only_the_demo_itself_is_accepted_in_the_app_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    system = tmp_path / "Library"
    monkeypatch.setattr(safety, "_system_dirs", lambda: [system])
    service = Service(
        system / "classeur", vendor=licence.Vendor(), checkout_url="", background=False, real_folders=True
    )
    other = sandbox_mod.create(system / "classeur" / "autre-bac")
    (system / "classeur" / "lien").symlink_to(other)

    for folder in (other, system / "classeur" / "lien", system / "classeur"):
        with pytest.raises(ServiceError, match="refusé"):
            service.start_analysis(str(folder))


def test_nothing_else_runs_while_a_rangement_is_moving_files(
    service: Service, sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.start_analysis(str(sandbox))
    service.activate(licence.DEMO_KEY)
    real_apply = plan_mod.apply
    refused: list[str] = []

    def apply_while_user_double_clicks(root: Path, the_plan: plan_mod.Plan, **options: Any) -> plan_mod.ApplyReport:
        for name, action in (
            ("apply", lambda: service.apply(str(sandbox))),
            ("undo", lambda: service.undo(str(sandbox))),
            ("analyse", lambda: service.start_analysis(str(sandbox))),
        ):
            with pytest.raises(ServiceError, match="en cours"):
                action()
            refused.append(name)
        return real_apply(root, the_plan, **options)

    monkeypatch.setattr(plan_mod, "apply", apply_while_user_double_clicks)
    report = service.apply(str(sandbox))

    assert refused == ["apply", "undo", "analyse"]
    assert report["moved"] > 0
    assert service.status()["job"]["state"] == "idle"


def test_apply_and_undo_wait_for_the_analysis(service: Service, sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service.activate(licence.DEMO_KEY)
    real_propose = pipeline.propose

    def propose_while_user_clicks(*args: Any, **kwargs: Any) -> Any:
        for action in (lambda: service.apply(str(sandbox)), lambda: service.undo(str(sandbox))):
            with pytest.raises(ServiceError, match="en cours"):
                action()
        return real_propose(*args, **kwargs)

    monkeypatch.setattr(pipeline, "propose", propose_while_user_clicks)
    assert service.start_analysis(str(sandbox))["job"]["state"] == "done"


def test_a_rangement_stopped_halfway_points_to_undo(service: Service, sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service.start_analysis(str(sandbox))
    service.activate(licence.DEMO_KEY)

    def locked_file(root: Path, the_plan: plan_mod.Plan, **options: Any) -> plan_mod.ApplyReport:
        raise PermissionError("facture.pdf est ouvert dans un autre programme")

    monkeypatch.setattr(plan_mod, "apply", locked_file)
    with pytest.raises(ServiceError, match="Annuler le dernier rangement"):
        service.apply(str(sandbox))

    assert service.status()["job"]["state"] == "error"
    monkeypatch.undo()
    assert service.start_analysis(str(sandbox))["job"]["state"] == "done"


def test_a_damaged_plan_is_refused_with_a_message(service: Service, sandbox: Path) -> None:
    service.start_analysis(str(sandbox))
    service.activate(licence.DEMO_KEY)
    (sandbox / ".classeur" / "plan.json").write_text("{abîmé", encoding="utf-8")

    with pytest.raises(ServiceError, match="Relance l'analyse"):
        service.apply(str(sandbox))
    assert service.status()["job"]["state"] == "done"


def test_a_failed_analysis_frees_the_app(service: Service, sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("modèle introuvable")

    monkeypatch.setattr(pipeline, "propose", crash)
    status = service.start_analysis(str(sandbox))
    assert status["job"]["state"] == "error"
    assert "modèle introuvable" in status["job"]["error"]

    monkeypatch.undo()
    assert service.start_analysis(str(sandbox))["job"]["state"] == "done"


def test_buying_without_a_checkout_link_is_explained(service: Service) -> None:
    with pytest.raises(ServiceError, match="pas encore ouverte"):
        service.buy()


def test_app_dir_can_be_redirected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLASSEUR_APP_DIR", str(tmp_path / "ailleurs"))
    assert app_dir() == tmp_path / "ailleurs"


def _all_files(node: dict[str, Any]) -> list[dict[str, Any]]:
    return node["files"] + [f for child in node["folders"] for f in _all_files(child)]


# --------------------------------------------------------------------------
# Serveur local
# --------------------------------------------------------------------------


@pytest.fixture
def local(service: Service):
    running = server.start(service)
    yield running
    running.stop()


SLOW_REQUEST_SECONDS = 300  # le Mac Intel de GitHub met plus de 10 s à analyser le bac de test


def _request(
    local: server.LocalServer,
    method: str,
    path: str,
    body: bytes | None = None,
    token: str | None = None,
    host: str | None = None,
    timeout: float = 10,
) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", local.port, timeout=timeout)
    headers = {"Host": host or f"127.0.0.1:{local.port}"}
    if token is not None:
        headers[server.TOKEN_HEADER] = token
    if body is not None:
        headers["Content-Type"] = "application/json"
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response.status, dict(response.getheaders()), data


def test_starting_never_waits_on_a_dns_lookup(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    """HTTPServer résout son nom (getfqdn) avant d'écouter : bloquant dans l'appli macOS non signée."""
    import socket

    def no_dns(*args: Any) -> str:
        raise AssertionError("résolution DNS au démarrage")

    monkeypatch.setattr(socket, "getfqdn", no_dns)
    running = server.start(service)
    try:
        assert _request(running, "GET", "/")[0] == 200
    finally:
        running.stop()


def test_api_needs_the_token(local: server.LocalServer) -> None:
    assert _request(local, "GET", "/api/status")[0] == 403
    assert _request(local, "GET", "/api/status", token="faux")[0] == 403
    assert _request(local, "POST", "/api/demo", body=b"{}")[0] == 403

    status, _, body = _request(local, "GET", "/api/status", token=local.token)

    payload = json.loads(body)
    assert status == 200 and payload["ok"] is True
    assert payload["data"]["job"]["state"] == "idle"


def test_a_token_with_accents_is_refused_not_crashed(local: server.LocalServer) -> None:
    assert _request(local, "GET", "/api/status", token="jéton")[0] == 403


def test_foreign_host_is_refused_against_dns_rebinding(local: server.LocalServer) -> None:
    status, _, _ = _request(local, "GET", "/api/status", token=local.token, host=f"attaquant.example:{local.port}")
    assert status == 403


def test_page_is_served_with_a_strict_policy(local: server.LocalServer) -> None:
    status, headers, body = _request(local, "GET", "/")

    assert status == 200
    assert b"<title>classeur</title>" in body
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    for module in ("/app.js", "/api.js", "/dom.js", "/tree.js", "/graph.js", "/edit.js", "/preview.js"):
        status, headers, _ = _request(local, "GET", module)
        assert status == 200 and headers["Content-Type"].startswith("text/javascript"), module


@pytest.mark.parametrize("path", ["/../pyproject.toml", "/%2e%2e/service.py", "/server.py", "/static/app.js"])
def test_only_the_page_files_are_served(local: server.LocalServer, path: str) -> None:
    assert _request(local, "GET", path)[0] == 404


def test_refusals_come_back_as_readable_errors(local: server.LocalServer) -> None:
    status, _, body = _request(local, "POST", "/api/analyse", body=b'{"folder": ""}', token=local.token)

    assert status == 400
    assert json.loads(body) == {"ok": False, "data": None, "error": "Choisis d'abord un dossier."}


def test_bad_bodies_are_rejected(local: server.LocalServer) -> None:
    too_big = b'{"folder": "' + b"x" * (server.MAX_BODY_BYTES + 1) + b'"}'
    assert _request(local, "POST", "/api/analyse", body=too_big, token=local.token)[0] == 413
    assert _request(local, "POST", "/api/analyse", body=b"[1, 2]", token=local.token)[0] == 400
    assert _request(local, "POST", "/api/analyse", body=b"{oups", token=local.token)[0] == 400
    assert _request(local, "POST", "/api/inconnu", body=b"{}", token=local.token)[0] == 404


def test_full_flow_through_the_api(local: server.LocalServer, sandbox: Path) -> None:
    def post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
        # Ici l'analyse se fait pendant la requête (pas de thread) : lente sur les machines de CI
        status, _, body = _request(
            local, "POST", path, body=json.dumps(payload).encode(), token=local.token, timeout=SLOW_REQUEST_SECONDS
        )
        data = json.loads(body)
        assert status == 200, data
        return data["data"]

    before = snapshot(sandbox)
    assert post("/api/analyse", {"folder": str(sandbox)})["job"]["state"] == "done"
    post("/api/licence", {"key": licence.DEMO_KEY})
    assert post("/api/apply", {"folder": str(sandbox)})["moved"] > 0
    post("/api/undo", {"folder": str(sandbox)})
    assert snapshot(sandbox) == before
