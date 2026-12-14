"""« classeur-app --verifier » : l'appli installée se vérifie elle-même (lancé par release.yml)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from classeur.app import selfcheck


def test_the_app_checks_itself_and_writes_a_report(tmp_path: Path) -> None:
    report = tmp_path / "rapport.json"

    code = selfcheck.run(report)

    result = json.loads(report.read_text(encoding="utf-8"))
    assert code == 0, result
    assert result["ok"] is True
    assert result["files"] >= selfcheck.EXTRA_NOTES  # assez pour la lecture en parallèle
    assert result["moves"] > 0
    assert result["read_in_workers"] == selfcheck.WORKERS * 2
    assert result["workspace"] == "ready"
    assert not list(tmp_path.glob("classeur-verification-*"))  # rien laissé derrière


def test_a_failed_check_says_why_and_exits_with_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from classeur.app.service import Service

    def broken(self, folder: str, use_models: bool = False) -> dict:
        raise RuntimeError("lecteur introuvable")

    monkeypatch.setattr(Service, "start_analysis", broken)
    report = tmp_path / "rapport.json"

    code = selfcheck.run(report)

    result = json.loads(report.read_text(encoding="utf-8"))
    assert code == 1
    assert result["ok"] is False
    assert "lecteur introuvable" in result["error"]


@pytest.fixture
def restored_logging():
    """--verifier règle la journalisation de tout le processus : on la remet comme avant."""
    import logging

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restored_logging")
def test_the_verifier_option_runs_the_check_without_a_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from classeur.app import window

    seen: list[Path] = []
    monkeypatch.setattr(selfcheck, "run", lambda report: seen.append(report) or 0)

    with pytest.raises(SystemExit) as stop:
        window.main(["--verifier", str(tmp_path / "rapport.json")])

    assert stop.value.code == 0
    assert seen == [tmp_path / "rapport.json"]
    assert (tmp_path / "rapport.log").exists()
