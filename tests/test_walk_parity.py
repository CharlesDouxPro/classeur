"""Le parcours natif (`classeur_core`) rend exactement ce que rendait l'ancien parcours Python.

Sur des centaines d'arborescences tirées au hasard, faites pour tomber dans les cas limites :
noms qui se citent d'un niveau à l'autre, « ../ », paquets, marqueurs de projet, liens, dossiers
illisibles, identifiants, pages enregistrées, frontières de mots Unicode.
"""

from __future__ import annotations

import os
import random
from pathlib import Path

import classeur_core

from classeur import filetypes

from . import walk_reference as reference

TREES = 300
STEMS = ["data", "outils", "api", "notes", "page", "rapport (1)", "Été", "café", "lib", "x", "a+b", "v2"]
EXTENSIONS = [".py", ".js", ".ts", ".html", ".htm", ".txt", ".pdf", ".csv", ".PY", ".lrcat", ".pem", "", ".sh"]
DIR_ENDINGS = ["", "", "", "", "_files", "-Dateien", "_fichiers", ".app"]
SPECIAL_DIRS = ["node_modules", "venv", ".venv", "__pycache__", "Outil.app", ".cache", ".git", "Photos.photoslibrary"]
SPECIAL_FILES = ["package.json", "Cargo.toml", ".git", ".DS_Store", "credentials.txt", "id_rsa", ".env", ".eslintrc.js"]
CONTENTS = ["", "texte", "Total : 42 €", '{"client_secret": "x"}', "-----BEGIN RSA PRIVATE KEY-----", "\udcff\udcfe import data"]


def test_native_constants_match_the_python_ones() -> None:
    assert set(classeur_core.CODE_EXTENSIONS) == set(filetypes.CODE_EXTENSIONS)
    assert set(classeur_core.ATOMIC_DIR_NAMES) == reference.ATOMIC_DIR_NAMES
    for name in ("ATOMIC_DIR_SUFFIXES", "ATOMIC_DIR_MARKERS", "ATOMIC_FILE_SUFFIXES", "SAVED_PAGE_SUFFIXES"):
        assert getattr(classeur_core, name) == getattr(reference, name), name
    for name in ("MARKER", "STATE_DIR", "SCRIPT_HEAD_BYTES", "SECRET_SNIFF_BYTES"):
        assert getattr(classeur_core, name) == getattr(reference, name), name


def test_native_walk_matches_the_python_walk_on_random_trees(tmp_path: Path) -> None:
    for seed in range(TREES):
        root = tmp_path / f"arbre-{seed}"
        root.mkdir()
        locked = _grow(random.Random(seed), root)
        try:
            assert classeur_core.walk(root)[:2] == reference.walk(root), f"graine {seed}"
            for path in _everything(root):
                assert classeur_core.is_atomic_dir(path) == reference.is_atomic_dir(path), (seed, path)
                if not os.path.isdir(path):  # un lien vers un dossier fermé : pas une erreur
                    assert classeur_core.looks_secret(path) == reference.looks_secret(path), (seed, path)
        finally:
            for path in reversed(locked):
                path.chmod(0o755)


def test_native_walk_matches_the_python_walk_on_this_repository() -> None:
    repository = Path(__file__).resolve().parents[1]
    assert classeur_core.walk(repository)[:2] == reference.walk(repository)


def _grow(rng: random.Random, root: Path) -> list[Path]:
    """Remplit *root* au hasard ; rend les éléments rendus illisibles (à rouvrir après)."""
    names: list[str] = []
    files: list[Path] = []
    dirs: list[Path] = []

    def fill(here: Path, depth: int) -> None:
        for _ in range(rng.randint(0, 6)):
            roll = rng.random()
            if roll < 0.08:
                name, is_dir = rng.choice(SPECIAL_DIRS), True
            elif roll < 0.16:
                name, is_dir = rng.choice(SPECIAL_FILES), False
            elif roll < 0.42 and depth < 4:
                name, is_dir = rng.choice(STEMS) + rng.choice(DIR_ENDINGS), True
            else:
                name, is_dir = rng.choice(STEMS) + rng.choice(EXTENSIONS), False
            path = here / name
            if os.path.lexists(path):  # le disque du Mac ignore la casse : « x.py » = « x.PY »
                continue
            names.append(name)
            if is_dir:
                path.mkdir()
                dirs.append(path)
                if depth < 4:
                    fill(path, depth + 1)
            else:
                path.touch()
                files.append(path)
        if rng.random() < 0.2:
            _link(rng, here, [*dirs, *files])

    fill(root, 0)
    for path in files:
        path.write_text(_content(rng, names), encoding="utf-8", errors="surrogateescape")
    # les plus profonds d'abord : un dossier fermé ne laisse plus rien changer en dessous
    locked = sorted((p for p in [*dirs, *files] if rng.random() < 0.03), key=lambda p: -len(p.parts))
    for path in locked:
        path.chmod(0)
    return locked


def _link(rng: random.Random, here: Path, targets: list[Path]) -> None:
    name = rng.choice(["lien", "raccourci.py", "data", "page_files"])
    if os.path.lexists(here / name):
        return
    target = rng.choice(targets) if targets and rng.random() < 0.8 else here / "absent"
    (here / name).symlink_to(target)


def _content(rng: random.Random, names: list[str]) -> str:
    if rng.random() < 0.3:
        return rng.choice(CONTENTS)
    return "\n".join(_line(rng, rng.choice(names)) for _ in range(rng.randint(0, 5)))


def _line(rng: random.Random, name: str) -> str:
    stem = name.rsplit(".", 1)[0] if "." in name[1:] else name
    return rng.choice([
        f"import {stem}",
        f"   from {stem} import x",
        f"\x1cimport {stem}",
        f"import {stem}é",
        f"import {stem}²",
        f"import {stem}x",
        f"open('{name}')",
        f'open("{name}/x.csv")',
        f"require('./{stem}')",
        f"import x from './{stem}.js'",
        f"chemin = '~/{name}/'",
        "../" * rng.randint(1, 3) + "data",
        "print('rien')",
    ])  # fmt: skip


def _everything(root: Path) -> list[Path]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        found += [Path(dirpath) / name for name in [*dirnames, *filenames]]
    return found
