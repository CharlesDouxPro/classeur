from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

from classeur import sandbox as sandbox_mod
from classeur import scan as scan_mod
from classeur.safety import STATE_DIR

# Le cœur natif ne lit l'inode que sous macOS et Linux (sous Windows, la bibliothèque standard de
# Rust ne le donne qu'en version instable) : un fichier déplacé y est relu, même empreinte, plus lent.
needs_inode = pytest.mark.skipif(
    sys.platform == "win32", reason="sans inode (Windows) : un fichier déplacé est relu, même résultat"
)


@pytest.fixture(scope="session")
def corpus_template(tmp_path_factory) -> Path:
    """Le corpus du bac à sable, généré une seule fois pour toute la session."""
    return sandbox_mod.create(tmp_path_factory.mktemp("template") / "sb")


@pytest.fixture
def sandbox(corpus_template: Path, tmp_path: Path) -> Path:
    """Une copie fraîche du bac à sable, propre à chaque test."""
    import shutil

    target = tmp_path / "sb"
    shutil.copytree(corpus_template, target, symlinks=True)
    return target.resolve()


@pytest.fixture
def settled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Les fichiers du test viennent d'être écrits : sans ça, leur état serait trop récent pour
    être retenu (`RACY_WINDOW_NS`), comme celui de vrais fichiers modifiés à l'instant."""
    monkeypatch.setattr(scan_mod, "RACY_WINDOW_NS", 0)


def write_file(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """Un petit dossier déjà rangé, à suivre comme espace de travail : deux dossiers, quatre documents."""
    root = tmp_path / "Mon classeur"
    write_file(root, "Factures/2025-01 Facture Électra.txt", "Facture Électra Énergie janvier 2025, 84 euros")
    write_file(root, "Factures/2025-02 Facture Électra.txt", "Facture Électra Énergie février 2025, 79 euros")
    write_file(root, "Projet Atlas/Compte rendu.txt", "Réunion du projet Atlas : planning et budget")
    write_file(root, "notes.txt", "Idées en vrac")
    return root.resolve()


def snapshot(root: Path) -> dict[str, str]:
    """{chemin relatif: sha256} de tous les fichiers hors état interne."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink() and STATE_DIR not in p.relative_to(root).parts
    }
