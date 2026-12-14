"""L'ancien parcours en Python, gardé tel quel comme référence pour le cœur Rust.

Copié de `scan.py` et `safety.py` avant le passage à `classeur_core` : `test_walk_parity.py`
vérifie que le parcours natif rend exactement la même chose, dans le même ordre.
"""

# ruff: noqa: FURB167  (copie fidèle de l'ancien code, alias `re.M` compris)
from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

CODE_EXTENSIONS = (
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".sh", ".sql", ".rb", ".go", ".rs", ".java",
    ".kt", ".swift", ".c", ".cpp", ".h", ".hpp", ".cs", ".php", ".r", ".ipynb",
)  # fmt: skip
MARKER = ".classeur-sandbox"
STATE_DIR = ".classeur"
SECRET_NAME = re.compile(
    r"backup[-_ ]?codes?|recovery[-_ ]?codes?|codes?[-_ ]de[-_ ]secours|client[-_]secret"
    r"|credentials?|secrets?\b|passwords?|mots?[-_ ]de[-_ ]passe|^id_(rsa|dsa|ecdsa|ed25519)"
    r"|\.(pem|p12|pfx|kdbx|ovpn)$|^\.env",
    re.I,
)
SECRET_CONTENT = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|\"client_secret\"\s*:|aws_secret_access_key"
    rb"|\bsk-[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{30,}|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    rb"|\bhf_[A-Za-z0-9]{30,}"
)
SECRET_SNIFF_BYTES = 16 * 1024
ATOMIC_DIR_SUFFIXES = (".app", ".photoslibrary", ".lrdata", ".fcpbundle", ".logicx", ".xcodeproj")
ATOMIC_DIR_NAMES = {"node_modules", "__pycache__", "venv", ".venv"}
ATOMIC_DIR_MARKERS = (
    ".git", "package.json", "pyproject.toml", "setup.py", "requirements.txt", "Pipfile",
    "environment.yml", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "Gemfile",
    "composer.json", "Makefile", "CMakeLists.txt", "Dockerfile", "tsconfig.json",
    "Package.swift", "pubspec.yaml",
)  # fmt: skip
ATOMIC_FILE_SUFFIXES = (".lrcat",)
SCRIPT_HEAD_BYTES = 64 * 1024
LINKING_EXTENSIONS = (*CODE_EXTENSIONS, ".html", ".htm")
SAVED_PAGE_SUFFIXES = ("_files", "-Dateien", "_fichiers")


def looks_secret(path: Path) -> bool:
    if SECRET_NAME.search(path.name):
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(SECRET_SNIFF_BYTES)
    except OSError:
        return True  # illisible : dans le doute, laissé en place
    return SECRET_CONTENT.search(head) is not None


def walk(root: Path) -> tuple[list[Path], list[Path]]:
    files: list[Path] = []
    ignored: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirs: list[Path] = []
        for d in sorted(dirnames):
            path = here / d
            if d.startswith(".") or d == STATE_DIR:
                continue
            if path.is_symlink() or is_atomic_dir(path):
                ignored.append(path)
                continue
            dirs.append(path)
        candidates: list[Path] = []
        for name in sorted(filenames):
            path = here / name
            if name.startswith(".") or name == MARKER:
                continue
            if path.is_symlink() or name.endswith(ATOMIC_FILE_SUFFIXES) or looks_secret(path):
                ignored.append(path)
                continue
            candidates.append(path)
        tied = tied_to_scripts(candidates, dirs)
        ignored.extend(p for p in [*dirs, *candidates] if p in tied)
        dirnames[:] = [p.name for p in dirs if p not in tied]
        files.extend(p for p in candidates if p not in tied)
    return files, ignored


def tied_to_scripts(files: list[Path], dirs: list[Path] | None = None) -> set[Path]:
    neighbours = [*files, *(dirs or [])]
    tied = _saved_pages(files, dirs or [])
    for script in (p for p in files if p.suffix.lower() in LINKING_EXTENSIONS):
        text = _script_head(script)
        used = {p for p in neighbours if p != script and _mentions(text, p)}
        if used or _climbs(text):
            tied |= used | {script}
    return tied


def _saved_pages(files: list[Path], dirs: list[Path]) -> set[Path]:
    pages = {p.stem: p for p in files if p.suffix.lower() in (".html", ".htm")}
    tied: set[Path] = set()
    for d in dirs:
        stem = next((d.name.removesuffix(s) for s in SAVED_PAGE_SUFFIXES if d.name.endswith(s)), None)
        if stem in pages:
            tied |= {d, pages[stem]}
    return tied


def _script_head(script: Path) -> str:
    try:
        with open(script, "rb") as f:
            return f.read(SCRIPT_HEAD_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return ""


def _mentions(text: str, path: Path) -> bool:
    if path.is_dir():
        name = re.escape(path.name)
        pattern = rf"(['\"]|\./){name}(/|['\"])|^\s*(from|import)\s+{name}\b"
        return re.search(pattern, text, re.M) is not None
    if path.name in text:
        return True
    stem = re.escape(path.stem)
    suffix = path.suffix.lower()
    if suffix == ".py":
        return re.search(rf"^\s*(from|import)\s+{stem}\b", text, re.M) is not None
    if suffix in (".js", ".mjs", ".ts", ".tsx", ".jsx"):
        return re.search(rf"['\"]\./{stem}(\.\w+)?['\"]", text) is not None
    return False


def is_atomic_dir(path: Path) -> bool:
    if path.name in ATOMIC_DIR_NAMES or path.name.endswith(ATOMIC_DIR_SUFFIXES):
        return True
    return is_code_tree(path)


def is_code_tree(path: Path) -> bool:
    try:
        children = [c for c in path.iterdir() if not c.name.startswith(".") or c.name == ".git"]
    except OSError:
        return True
    names = {c.name for c in children}
    if names & (set(ATOMIC_DIR_MARKERS) | ATOMIC_DIR_NAMES):
        return True
    for script, depth in _scripts_below(path):
        if depth == 0:
            continue
        text = _script_head(script)
        if _climbs(text) >= depth:
            return True
        if any(c != script and _mentions(text, c) for c in children):
            return True
    return False


def _scripts_below(path: Path) -> Iterator[tuple[Path, int]]:
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ATOMIC_DIR_NAMES]
        depth = len(here.relative_to(path).parts)
        for name in filenames:
            if name.lower().endswith(LINKING_EXTENSIONS):
                yield here / name, depth


def _climbs(text: str) -> int:
    return max((len(m) // 3 for m in re.findall(r"(?:\.\./)+", text)), default=0)
