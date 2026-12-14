"""L'espace de travail : classeur suit un dossier rangé et dit ce qui y change.

Les changements sont trouvés en comparant deux états du dossier (pas en croyant les événements
du système, qui regroupent, perdent et ne relient pas les renommages) : ces tests appellent
`check()` directement, sans surveillance.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import classeur_core
import pytest

from classeur import workspace as workspace_mod
from classeur.safety import STATE_DIR
from classeur.workspace import Workspace, WorkspaceMissing

from .conftest import needs_inode
from .conftest import write_file as _write


def _kinds(changes: list[workspace_mod.Change]) -> list[tuple[str, str, str | None]]:
    return sorted((c.kind, c.path, c.was) for c in changes)


def test_the_first_check_follows_the_folder_without_calling_every_file_new(folder: Path) -> None:
    changes = Workspace(folder).check()

    assert [(c.kind, c.count) for c in changes] == [("followed", 4)]


def test_an_untouched_folder_has_no_change(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()

    assert workspace.check() == []


def test_a_new_file_is_added(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    _write(folder, "Factures/2025-03 Facture Électra.txt", "Facture Électra Énergie mars 2025")

    assert _kinds(workspace.check()) == [("added", "Factures/2025-03 Facture Électra.txt", None)]


def test_new_content_at_the_same_place_is_a_replacement(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    _write(folder, "notes.txt", "Idées en vrac, complétées")

    assert _kinds(workspace.check()) == [("replaced", "notes.txt", None)]


def test_a_file_touched_without_changing_its_content_is_not_a_change(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    os.utime(folder / "notes.txt", ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))

    assert workspace.check() == []


def test_a_renamed_file_is_one_change(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    (folder / "notes.txt").rename(folder / "Notes en vrac.txt")

    assert _kinds(workspace.check()) == [("renamed", "Notes en vrac.txt", "notes.txt")]


def test_a_file_moved_to_another_folder_is_one_change(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    (folder / "notes.txt").rename(folder / "Projet Atlas" / "notes.txt")

    assert _kinds(workspace.check()) == [("moved", "Projet Atlas/notes.txt", "notes.txt")]


def test_a_renamed_folder_is_one_change_for_all_its_files(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    (folder / "Factures").rename(folder / "Factures Électra")

    changes = workspace.check()

    assert [(c.kind, c.path, c.was, c.count) for c in changes] == [
        ("folder_renamed", "Factures Électra", "Factures", 2)
    ]


def test_a_folder_moved_into_another_is_one_change(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    (folder / "Administratif").mkdir()
    (folder / "Factures").rename(folder / "Administratif" / "Factures")

    changes = workspace.check()

    assert [(c.kind, c.path, c.was, c.count) for c in changes] == [
        ("folder_moved", "Administratif/Factures", "Factures", 2)
    ]


@needs_inode
@pytest.mark.usefixtures("settled")
def test_the_files_of_a_renamed_folder_are_not_read_again(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Renommer un dossier ne touche pas ses fichiers : leur empreinte se reprend par l'inode."""
    workspace = Workspace(folder)
    workspace.check()
    (folder / "Factures").rename(folder / "Factures Électra")
    reused = _spy_on_hashing(monkeypatch)

    workspace.check()

    assert reused == [4]  # aucun des 4 fichiers n'est relu, y compris les 2 déplacés


def test_a_deleted_file_is_removed(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    (folder / "Projet Atlas" / "Compte rendu.txt").unlink()

    assert _kinds(workspace.check()) == [("removed", "Projet Atlas/Compte rendu.txt", None)]


def test_changes_made_while_classeur_was_closed_are_caught_up(folder: Path) -> None:
    Workspace(folder).check()
    (folder / "notes.txt").unlink()
    _write(folder, "Projet Atlas/Budget.txt", "Budget du projet Atlas")

    changes = Workspace(folder).check()  # au lancement suivant : l'état d'avant est relu sur le disque

    assert _kinds(changes) == [("added", "Projet Atlas/Budget.txt", None), ("removed", "notes.txt", None)]
    assert all(c.offline for c in changes)


def test_a_folder_that_went_missing_keeps_its_last_known_state(folder: Path, tmp_path: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    away = folder.rename(tmp_path / "ailleurs")

    with pytest.raises(WorkspaceMissing):
        workspace.check()  # un disque débranché n'efface pas l'espace de travail

    away.rename(folder)
    assert workspace.check() == []
    assert len(workspace.files) == 4


def test_a_folder_missing_at_launch_finds_its_journal_once_back(folder: Path, tmp_path: Path) -> None:
    Workspace(folder).check()
    away = folder.rename(tmp_path / "ailleurs")
    workspace = Workspace(folder)  # au lancement, le disque n'est pas encore branché
    away.rename(folder)
    (folder / "notes.txt").unlink()

    changes = workspace.check()

    assert _kinds(changes) == [("removed", "notes.txt", None)]


def test_what_classeur_leaves_alone_is_not_followed(folder: Path) -> None:
    _write(folder, "passwords.txt", "rien à voir ici")
    _write(folder, ".cache/index", "caché")
    _write(folder, "outil/pyproject.toml", "[project]\nname = 'outil'\n")
    _write(folder, "outil/main.py", "print('bonjour')\n")
    workspace = Workspace(folder)

    workspace.check()

    assert sorted(workspace.files) == [
        "Factures/2025-01 Facture Électra.txt",
        "Factures/2025-02 Facture Électra.txt",
        "Projet Atlas/Compte rendu.txt",
        "notes.txt",
    ]
    assert workspace.ignored == 2  # le projet de code et le fichier d'identifiants


def test_a_tidy_up_by_classeur_is_summed_up_in_one_change(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    (folder / "Notes").mkdir()
    (folder / "notes.txt").rename(folder / "Notes" / "2025 Idées.txt")
    (folder / "Projet Atlas" / "Compte rendu.txt").rename(folder / "Projet Atlas" / "2025-03 Compte rendu.txt")

    changes = workspace.check(summary=True)

    assert [(c.kind, c.count) for c in changes] == [("tidied", 2)]


def test_the_journal_keeps_the_latest_changes_only(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workspace_mod, "MAX_CHANGES", 3)
    workspace = Workspace(folder)
    workspace.check()
    for n in range(4):
        _write(folder, f"nouveau-{n}.txt", f"document {n}")
        workspace.check()

    assert [c.path for c in workspace.changes] == ["nouveau-1.txt", "nouveau-2.txt", "nouveau-3.txt"]
    assert [c.path for c in Workspace(folder).changes] == ["nouveau-1.txt", "nouveau-2.txt", "nouveau-3.txt"]


def test_the_tree_shows_folders_and_files_with_what_just_changed(folder: Path) -> None:
    workspace = Workspace(folder)
    workspace.check()
    _write(folder, "Factures/2024/Facture décembre.txt", "Facture Électra Énergie décembre 2024")
    workspace.check()

    tree = workspace.tree()

    assert tree["root"] == "Mon classeur"
    assert (tree["files"], tree["folders"]) == (5, 2)
    top = tree["tree"]
    assert [f["name"] for f in top["files"]] == ["notes.txt"]
    assert [d["name"] for d in top["folders"]] == ["Factures", "Projet Atlas"]
    factures = top["folders"][0]
    assert [d["path"] for d in factures["folders"]] == ["Factures/2024"]
    assert factures["folders"][0]["files"][0] | {"id": 0} == {
        "id": 0,
        "name": "Facture décembre.txt",
        "was": "Factures/2024/Facture décembre.txt",
        "moved": False,
        "kind": "",
        "change": "added",
    }


def test_the_state_lives_in_the_folder_of_classeur(folder: Path) -> None:
    Workspace(folder).check()

    assert (folder / STATE_DIR / workspace_mod.STORE).is_file()


def test_a_copy_of_the_folder_elsewhere_starts_its_own_journal(folder: Path, tmp_path: Path) -> None:
    Workspace(folder).check()
    copy = shutil.copytree(folder, tmp_path / "copie")

    changes = Workspace(copy).check()

    assert [(c.kind, c.count) for c in changes] == [("followed", 4)]


def _spy_on_hashing(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Pour chaque appel à `stat_and_hash`, le nombre de fichiers dont l'état connu est encore le bon
    (leur empreinte est reprise sans relire le fichier)."""
    reused: list[int] = []
    hash_files = classeur_core.stat_and_hash

    def spying(paths: list[Path], states: list) -> list:
        result = hash_files(paths, states)
        pairs = zip(states, result, strict=True)
        reused.append(sum(state is not None and tuple(state) == tuple(now) for state, now in pairs))
        return result

    monkeypatch.setattr(classeur_core, "stat_and_hash", spying)
    return reused
