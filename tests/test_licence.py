"""Licence liée à l'ordinateur : une activation, presque plus de réseau, et une place qu'on peut libérer."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from classeur.app import licence

from .test_app import ORG, FakePolar, offline, selling

HERE = "machine-ici"
ELSEWHERE = "machine-du-collegue"
DAY = timedelta(days=1)


def _activate(tmp_path: Path, polar: FakePolar | None = None) -> licence.Licence:
    polar = polar or FakePolar((200, {"id": "act-1"}))
    return licence.activate(tmp_path, "CLASSEUR-KEY-1", selling(polar), machine=HERE)


def _checked(tmp_path: Path) -> datetime:
    data = json.loads((tmp_path / licence.LICENCE_FILE).read_text(encoding="utf-8"))
    return datetime.fromisoformat(data["checked_at"])


def test_a_licence_file_copied_to_another_computer_does_not_work(tmp_path: Path) -> None:
    activated = _activate(tmp_path)

    assert licence.current(tmp_path, machine=HERE) == activated
    assert licence.current(tmp_path, machine=ELSEWHERE) is None


def test_activation_binds_the_key_to_this_computer_at_polar(tmp_path: Path) -> None:
    polar = FakePolar((200, {"id": "act-1"}))

    _activate(tmp_path, polar)

    _, payload = polar.calls[0]
    assert payload["conditions"] == {"machine": HERE}
    assert HERE not in payload["label"]


def test_the_fingerprint_is_a_hash_never_the_raw_identifier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(licence, "_raw_machine_id", lambda: "RAW-SERIAL-1234")
    licence.machine_fingerprint.cache_clear()
    try:
        fingerprint = licence.machine_fingerprint()
    finally:
        licence.machine_fingerprint.cache_clear()

    assert len(fingerprint) == 32
    assert int(fingerprint, 16) >= 0
    assert "RAW" not in fingerprint and "1234" not in fingerprint


def test_the_real_fingerprint_is_stable() -> None:
    licence.machine_fingerprint.cache_clear()
    first = licence.machine_fingerprint()
    licence.machine_fingerprint.cache_clear()
    assert licence.machine_fingerprint() == first


def test_no_network_check_within_thirty_days(tmp_path: Path) -> None:
    activated = _activate(tmp_path)
    polar = FakePolar()  # aucune réponse prévue : un appel ferait échouer le test

    soon = datetime.fromisoformat(activated.checked_at) + 29 * DAY
    kept = licence.revalidate(tmp_path, selling(polar), now=soon, machine=HERE)

    assert kept == activated
    assert polar.calls == []


def test_after_thirty_days_a_silent_check_uses_the_same_conditions(tmp_path: Path) -> None:
    activated = _activate(tmp_path)
    polar = FakePolar((200, {"id": "act-1", "status": "granted"}))

    later = datetime.fromisoformat(activated.checked_at) + 31 * DAY
    kept = licence.revalidate(tmp_path, selling(polar), now=later, machine=HERE)

    url, payload = polar.calls[0]
    assert url.endswith("/v1/customer-portal/license-keys/validate")
    assert payload["activation_id"] == "act-1"
    assert payload["conditions"] == {"machine": HERE}
    assert kept is not None
    assert _checked(tmp_path) == later.replace(microsecond=0)


def test_offline_after_thirty_days_keeps_the_licence_and_retries_next_time(tmp_path: Path) -> None:
    activated = _activate(tmp_path)

    later = datetime.fromisoformat(activated.checked_at) + 45 * DAY
    kept = licence.revalidate(tmp_path, licence.Vendor(organization_id=ORG, post=offline), now=later, machine=HERE)

    assert kept == activated
    assert _checked(tmp_path) == datetime.fromisoformat(activated.checked_at)


def test_a_refunded_key_stops_at_the_next_monthly_check(tmp_path: Path) -> None:
    activated = _activate(tmp_path)

    later = datetime.fromisoformat(activated.checked_at) + 31 * DAY
    polar = FakePolar((404, {"error": "ResourceNotFound"}))

    assert licence.revalidate(tmp_path, selling(polar), now=later, machine=HERE) is None
    assert licence.current(tmp_path, machine=HERE) is None


def test_releasing_this_computer_frees_the_place_at_polar(tmp_path: Path) -> None:
    _activate(tmp_path)
    polar = FakePolar((204, {}))

    licence.release(tmp_path, selling(polar), machine=HERE)

    url, payload = polar.calls[0]
    assert url.endswith("/v1/customer-portal/license-keys/deactivate")
    assert payload == {"key": "CLASSEUR-KEY-1", "organization_id": ORG, "activation_id": "act-1"}
    assert licence.current(tmp_path, machine=HERE) is None


def test_releasing_needs_the_network_and_keeps_the_licence_offline(tmp_path: Path) -> None:
    activated = _activate(tmp_path)

    with pytest.raises(licence.LicenceError, match="connexion"):
        licence.release(tmp_path, licence.Vendor(organization_id=ORG, post=offline), machine=HERE)

    assert licence.current(tmp_path, machine=HERE) == activated


def test_an_activation_already_gone_at_polar_is_forgotten_locally(tmp_path: Path) -> None:
    _activate(tmp_path)

    licence.release(tmp_path, selling(FakePolar((404, {"error": "ResourceNotFound"}))), machine=HERE)

    assert licence.current(tmp_path, machine=HERE) is None


def test_the_demo_licence_is_released_without_network(tmp_path: Path) -> None:
    licence.activate(tmp_path, licence.DEMO_KEY, licence.Vendor(), machine=HERE)

    licence.release(tmp_path, licence.Vendor(), machine=HERE)

    assert licence.current(tmp_path, machine=HERE) is None


def test_the_limit_message_says_how_to_change_computer(tmp_path: Path) -> None:
    with pytest.raises(licence.LicenceError, match="2 ordinateurs") as refused:
        _activate(tmp_path, FakePolar((403, {"error": "NotPermitted"})))
    assert "Libérer cet ordinateur" in str(refused.value)


def test_an_old_licence_file_without_computer_is_ignored(tmp_path: Path) -> None:
    old: dict[str, Any] = {"key": "K", "activation_id": "act-0", "activated_at": "2026-01-01T00:00:00"}
    (tmp_path / licence.LICENCE_FILE).write_text(json.dumps(old), encoding="utf-8")

    assert licence.current(tmp_path, machine=HERE) is None


def test_the_app_shows_since_when_and_can_release_this_computer(tmp_path: Path) -> None:
    from classeur.app.service import Service

    service = Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)
    service.activate(licence.DEMO_KEY)
    status = service.status()
    assert status["licensed"] is True
    assert status["licence_since"] == licence.current(tmp_path / "appli").activated_at[:10]

    released = service.release_licence()

    assert released["licensed"] is False
    assert released["licence_since"] is None


def test_only_known_links_can_be_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from classeur.app import service as service_mod

    opened: list[str] = []
    monkeypatch.setattr(service_mod.webbrowser, "open", opened.append)
    service = service_mod.Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)

    service.open_link("code")
    with pytest.raises(service_mod.ServiceError, match="inconnu"):
        service.open_link("https://exemple.invalid")

    assert opened == [service_mod.LINKS["code"]]
