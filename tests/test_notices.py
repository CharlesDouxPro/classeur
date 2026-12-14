"""Mentions de licence des logiciels tiers livrés dans l'appli installée (packaging/notices.py)."""

from __future__ import annotations

import importlib.util
import sys
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_notices():
    # Chargé par son chemin : le dossier packaging/ porte le nom d'une bibliothèque connue
    spec = importlib.util.spec_from_file_location("classeur_notices", ROOT / "packaging" / "notices.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass retrouve le module par son nom
    spec.loader.exec_module(module)
    return module


notices = _load_notices()


class FakeDistribution:
    """Paquet installé minimal : métadonnées, sans aucun fichier."""

    def __init__(self, **fields: str) -> None:
        self.metadata = Message()
        for key, value in fields.items():
            self.metadata[key.replace("_", "-")] = value
        self.files: list = []


def bundled_names() -> set[str]:
    return {dist.metadata["Name"].lower().replace("_", "-") for dist in notices.runtime_distributions()}


def test_only_runtime_dependencies_are_listed() -> None:
    names = bundled_names()

    assert {"numpy", "pypdfium2", "fpdf2", "pi-heif", "scikit-learn"} <= names
    assert names.isdisjoint({"pytest", "pluggy", "setuptools", "pyinstaller", "altgraph", "classeur"})


def test_no_package_with_a_gpl_encoder_is_shipped() -> None:
    # pillow-heif embarque x265 (GPL) : toute l'appli devrait passer sous GPL
    assert "pillow-heif" not in bundled_names()


def test_every_shipped_package_comes_with_a_licence_text() -> None:
    missing = [n.name for n in map(notices.notice_for, notices.runtime_distributions()) if not n.texts]

    assert missing == []


def test_package_without_licence_file_gets_the_standard_mit_text() -> None:
    dist = FakeDistribution(Name="proxy_tools", Version="0.1.0", License="MIT", Author="Jonathan Tushman")

    notice = notices.notice_for(dist)

    (title, text), = notice.texts
    assert notice.licence == "MIT"
    assert "Copyright (c) Jonathan Tushman" in text
    assert "Permission is hereby granted" in text


def test_licence_comes_from_classifiers_when_no_field_is_set() -> None:
    dist = FakeDistribution(Name="mdurl", Version="0.1.2", Classifier="License :: OSI Approved :: MIT License")

    assert notices.notice_for(dist).licence == "MIT License"


def test_notices_file_reproduces_licences_and_adds_the_gpl_for_lgpl(tmp_path: Path) -> None:
    path = notices.write_notices(tmp_path)

    text = path.read_text(encoding="utf-8")
    listing = text.split(notices.LISTING_TITLE, 1)[1].split(notices.RULE, 1)[0]
    assert path.name == "THIRD_PARTY_NOTICES.txt"
    assert "fpdf2 2." in listing
    assert "pytest" not in listing
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in text
    # La LGPL 3.0 oblige à joindre aussi le texte de la GPL 3.0
    assert "GNU GENERAL PUBLIC LICENSE\n                       Version 3, 29 June 2007" in text


def test_forbidden_gpl_binaries_are_found(tmp_path: Path) -> None:
    allowed = tmp_path / "Frameworks" / "libpng16.16.dylib"
    encoder = tmp_path / "Frameworks" / "pillow_heif" / ".dylibs" / "libx265.217.dylib"
    readline = tmp_path / "Frameworks" / "lib-dynload" / "readline.cpython-313-darwin.so"
    for path in (allowed, encoder, readline):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\0")

    found = notices.forbidden_binaries(tmp_path)

    assert sorted(found) == sorted([encoder, readline])


@pytest.mark.parametrize("name", ["libreadline.8.dylib", "x265.dll", "libx265.so.215"])
def test_forbidden_binary_names(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_bytes(b"\0")

    assert notices.forbidden_binaries(tmp_path) == [tmp_path / name]


def test_bundled_package_without_notice_is_reported(tmp_path: Path) -> None:
    # Fichier de travail de PyInstaller : la liste des modules mis dans l'appli
    toc = [("numpy", "/env/numpy/__init__.py", "PYMODULE"), ("_pytest.main", "/env/_pytest/main.py", "PYMODULE"),
           ("json", "/python/json/__init__.py", "PYMODULE")]  # fmt: skip
    (tmp_path / "PYZ-00.toc").write_text(repr(("PYZ-00.pyz", toc)), encoding="utf-8")

    assert notices.missing_notices(tmp_path) == ["pytest"]


def test_packages_added_by_pyinstaller_itself_are_covered() -> None:
    assert {"packaging", "pyinstaller"} <= set(notices.ALSO)


@pytest.mark.parametrize(
    ("text", "lgpl"),
    [
        ("License: LGPLv3", True),
        ("GNU LESSER GENERAL PUBLIC LICENSE\n  Version 3, 29 June 2007", True),
        ("**iconv**: LGPL 2.1, https://www.gnu.org/licenses/old-licenses/lgpl-2.1.en.html", True),
        ("Public License instead of this License.  But first, please read\n<https://www.gnu.org/licenses/why-not-lgpl.html>.", False),
        ("MIT License", False),
    ],
)
def test_lgpl_is_recognised_in_licence_texts(text: str, lgpl: bool) -> None:
    notice = notices.Notice("paquet", "1.0", "MIT", "https://example.org", (("LICENSE", text),))

    assert notice.is_lgpl is lgpl


def test_the_native_core_ships_the_same_licence_as_classeur() -> None:
    repository = Path(__file__).resolve().parents[1]
    assert (repository / "core" / "LICENSE").read_bytes() == (repository / "LICENSE").read_bytes()


def test_the_native_core_brings_the_licences_of_its_rust_crates() -> None:
    """THIRD-PARTY.txt (cargo about) part dans la roue de classeur-core, puis dans les mentions de l'appli."""
    from importlib import metadata

    notice = notices.notice_for(metadata.distribution("classeur-core"))

    origins = [origin for origin, _ in notice.texts]
    assert any(origin.endswith("THIRD-PARTY.txt") for origin in origins), origins
    rust = next(text for origin, text in notice.texts if origin.endswith("THIRD-PARTY.txt"))
    for crate in ("pyo3 ", "rayon ", "regex ", "sha2 ", "unicode-ident "):
        assert crate in rust, crate
