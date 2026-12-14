from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from classeur import sandbox as sandbox_mod
from classeur.safety import STATE_DIR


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


def snapshot(root: Path) -> dict[str, str]:
    """{chemin relatif: sha256} de tous les fichiers hors état interne."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink() and STATE_DIR not in p.relative_to(root).parts
    }
