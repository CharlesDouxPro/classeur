"""Le mode « vrais dossiers » de l'appli : les dossiers refusés, et l'aller-retour appliquer puis annuler.

Tout se passe dans tmp_path, avec un faux dossier personnel : aucun vrai fichier n'est touché.
La ligne de commande et le cœur (plan.apply, plan.undo) restent limités aux bacs à sable
tant que l'appelant ne le demande pas explicitement.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from classeur import plan as plan_mod
from classeur.app import licence
from classeur.app.service import Service, ServiceError
from classeur.safety import MARKER, UnsafePathError, require_folder, require_sandbox

from .conftest import snapshot


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake = (tmp_path / "maison").resolve()
    fake.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake)
    return fake


@pytest.fixture
def messy(home: Path, corpus_template: Path) -> Path:
    """Un vrai dossier en désordre : les fichiers fictifs du bac à sable, sans son marqueur."""
    target = home / "Documents" / "En vrac"
    shutil.copytree(corpus_template, target, symlinks=True)
    (target / MARKER).unlink()
    return target.resolve()


def _service(tmp_path: Path, **options: bool) -> Service:
    return Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False, **options)


def test_a_plain_folder_is_accepted_but_is_not_a_sandbox(home: Path) -> None:
    downloads = home / "Téléchargements"
    downloads.mkdir()
    (downloads / "facture.pdf").write_bytes(b"%PDF-1.4")

    assert require_folder(downloads) == downloads.resolve()
    with pytest.raises(UnsafePathError, match="pas un bac à sable"):
        require_sandbox(downloads)


def test_home_disk_root_and_hidden_folders_are_refused(home: Path) -> None:
    hidden = home / ".config" / "outil"
    hidden.mkdir(parents=True)
    for folder in (home, Path(home.anchor), hidden):
        with pytest.raises(UnsafePathError):
            require_folder(folder)


SYSTEM_FOLDERS = [os.environ.get("SystemRoot", r"C:\Windows")] if sys.platform == "win32" else ["/usr", "/etc"]


@pytest.mark.parametrize("folder", SYSTEM_FOLDERS)
def test_system_folders_are_refused(folder: str) -> None:
    with pytest.raises(UnsafePathError, match="système"):
        require_folder(Path(folder))


def test_a_code_project_is_refused_whole(home: Path) -> None:
    project = home / "code" / "site"
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\nname = 'site'\n", encoding="utf-8")

    with pytest.raises(UnsafePathError, match="projet"):
        require_folder(project)


def test_the_core_stays_sandbox_only_unless_asked(messy: Path) -> None:
    the_plan = plan_mod.Plan(root=str(messy), created_at="", moves=[])
    with pytest.raises(UnsafePathError, match="pas un bac à sable"):
        plan_mod.apply(messy, the_plan)
    with pytest.raises(UnsafePathError, match="pas un bac à sable"):
        plan_mod.undo(messy)


def test_the_app_sorts_a_real_folder_and_undo_restores_it(messy: Path, tmp_path: Path) -> None:
    service = _service(tmp_path)
    before = snapshot(messy)

    assert service.start_analysis(str(messy))["job"]["state"] == "done"
    assert snapshot(messy) == before

    service.activate(licence.DEMO_KEY)
    assert service.apply(str(messy))["moved"] > 0
    assert snapshot(messy) != before

    service.undo(str(messy))
    assert snapshot(messy) == before


def test_sandbox_only_mode_refuses_real_folders(messy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ServiceError, match="bacs à sable"):
        _service(tmp_path, real_folders=False).start_analysis(str(messy))

    monkeypatch.setenv("CLASSEUR_SANDBOX_ONLY", "1")
    with pytest.raises(ServiceError, match="bacs à sable"):
        _service(tmp_path).start_analysis(str(messy))


def test_a_refused_folder_says_why(home: Path, tmp_path: Path) -> None:
    with pytest.raises(ServiceError, match="dossier personnel"):
        _service(tmp_path).start_analysis(str(home))
