"""Mentions de licence des logiciels tiers livrés dans l'appli installée.

L'appli embarque Python et une cinquantaine de paquets (numpy, pypdfium2, pywebview…). Leurs
licences (MIT, BSD, Apache, LGPL) demandent de joindre leur texte et leurs mentions de
copyright quand on distribue l'appli : `write_notices` écrit THIRD_PARTY_NOTICES.txt, rangé
dans l'appli par build.py.

Seules les dépendances de `classeur[app]` sont listées, pas les outils de construction
(pytest, setuptools…). `forbidden_binaries` repère les bibliothèques sous GPL qui obligeraient
à publier toute l'appli sous GPL : build.py refuse alors de produire l'installeur.
"""

from __future__ import annotations

import ast
import logging
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

logger = logging.getLogger("build")

GPL_TEXT = Path(__file__).parent / "licences" / "GPL-3.0.txt"
OUTPUT_NAME = "THIRD_PARTY_NOTICES.txt"
RULE = "=" * 80
LISTING_TITLE = "Logiciels inclus / Included software :"
LICENCE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|ThirdPartyNotices)", re.IGNORECASE)
CODE_SUFFIXES = {".py", ".pyc", ".pyi", ".so", ".pyd", ".dylib", ".dll"}
# « LGPL » comme nom de licence, pas dans une adresse (why-not-lgpl.html, cité par la GPL)
LGPL_MARK = re.compile(r"(?<![\w/-])LGPL|GNU LESSER GENERAL PUBLIC LICENSE", re.IGNORECASE)
# Bibliothèques natives sous GPL : x265 (encodeur de pillow-heif), GNU readline (Python de conda)
FORBIDDEN = re.compile(r"^(lib)?(x265|readline)\b", re.IGNORECASE)
NATIVE = re.compile(r"\.(so|dylib|dll|pyd)(\.|$)", re.IGNORECASE)
MAX_LICENCE_FIELD = 80  # au-delà, le champ License contient tout le texte, pas un nom
# Livrés sans être des dépendances de classeur : le lanceur de PyInstaller, et ce que ses crochets
# ajoutent (packaging, setuptools pour distutils sous Windows). missing_notices vérifie la liste.
ALSO = ("pyinstaller", "packaging", "setuptools")
MODULE_KINDS = {"PYMODULE", "PYSOURCE", "EXTENSION"}

MIT_TEXT = """MIT License

Copyright (c) {holder}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


@dataclass(frozen=True)
class Notice:
    name: str
    version: str
    licence: str
    homepage: str
    texts: tuple[tuple[str, str], ...]  # (d'où vient le texte, texte)

    @property
    def is_lgpl(self) -> bool:
        return bool(LGPL_MARK.search(self.licence)) or any(LGPL_MARK.search(text) for _, text in self.texts)


# --------------------------------------------------------------------------
# Quels paquets partent dans l'appli
# --------------------------------------------------------------------------


def runtime_distributions(root: str = "classeur", extras: Iterable[str] = ("app",)) -> list[metadata.Distribution]:
    """Les dépendances installées de `root[extras]`, sur ce système, sans `root` lui-même."""
    wanted: dict[str, set[str]] = {}
    found: dict[str, metadata.Distribution] = {}
    queue = [(root, frozenset(extras))]
    while queue:
        name, asked = queue.pop()
        key = canonicalize_name(name)
        if key in wanted and asked <= wanted[key]:
            continue
        wanted.setdefault(key, set()).update(asked)
        try:
            dist = found.get(key) or metadata.distribution(name)
        except metadata.PackageNotFoundError:
            logger.warning("Dépendance %s absente de l'environnement : elle ne sera pas dans l'appli.", name)
            continue
        found[key] = dist
        queue.extend(_requirements(dist, wanted[key]))
    found.pop(canonicalize_name(root), None)
    return sorted(found.values(), key=lambda dist: canonicalize_name(dist.metadata["Name"]))


def _requirements(dist: metadata.Distribution, extras: set[str]) -> list[tuple[str, frozenset[str]]]:
    environments = [{"extra": extra} for extra in extras | {""}]
    needed = []
    for line in dist.requires or []:
        requirement = Requirement(line)
        if requirement.marker is None or any(requirement.marker.evaluate(env) for env in environments):
            needed.append((requirement.name, frozenset(requirement.extras)))
    return needed


# --------------------------------------------------------------------------
# Une mention par paquet
# --------------------------------------------------------------------------


def notice_for(dist: metadata.Distribution) -> Notice:
    meta = dist.metadata
    name, licence = meta["Name"], declared_licence(meta)
    texts = _licence_texts(dist)
    if not texts and re.fullmatch(r"MIT( License)?", licence):
        holder = meta.get("Author") or meta.get("Maintainer") or f"les auteurs de {name}"
        texts = (("texte standard de la licence MIT (le paquet n'en fournit pas)", MIT_TEXT.format(holder=holder)),)
    if not texts:
        logger.warning("%s ne fournit aucun texte de licence (licence déclarée : %s).", name, licence)
    return Notice(name, meta["Version"], licence, _homepage(meta), texts)


def declared_licence(meta) -> str:
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return expression
    field = (meta.get("License") or "").strip()
    if field and len(field) <= MAX_LICENCE_FIELD and "\n" not in field:
        return field
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return ", ".join(classifiers) or "non déclarée"


def _licence_texts(dist: metadata.Distribution) -> tuple[tuple[str, str], ...]:
    texts: dict[str, str] = {}  # texte → origine : un même texte n'est reproduit qu'une fois
    for file in dist.files or []:
        in_licences_dir = "dist-info/licenses/" in file.as_posix()
        if not (in_licences_dir or LICENCE_FILE.match(file.name)) or file.suffix.lower() in CODE_SUFFIXES:
            continue
        try:
            text = Path(file.locate()).read_text(encoding="utf-8", errors="replace").strip()
        except OSError as error:
            logger.warning("Texte de licence illisible (%s) : %s", file, error)
            continue
        if text:
            texts.setdefault(text, file.as_posix())
    return tuple((origin, text) for text, origin in texts.items())


def _homepage(meta) -> str:
    for entry in meta.get_all("Project-URL") or []:
        label, _, url = entry.partition(",")
        if label.strip().lower() in ("source", "source code", "repository", "homepage", "home"):
            return url.strip()
    return (meta.get("Home-page") or "").strip() or f"https://pypi.org/project/{meta['Name']}/"


def python_notice() -> Notice:
    """L'interpréteur Python embarqué, avec sa licence (PSF) et celles des logiciels qu'il inclut."""
    version = ".".join(map(str, sys.version_info[:3]))
    short = f"python{sys.version_info.major}.{sys.version_info.minor}"
    base = Path(sys.base_prefix)
    for candidate in (base / "lib" / short / "LICENSE.txt", base / "LICENSE.txt"):
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8", errors="replace").strip()
            return Notice("Python", version, "PSF-2.0", "https://www.python.org/", ((candidate.name, text),))
    logger.warning("Licence de Python introuvable dans %s : seul le lien sera donné.", base)
    return Notice("Python", version, "PSF-2.0", "https://docs.python.org/3/license.html", ())


# --------------------------------------------------------------------------
# Le fichier THIRD_PARTY_NOTICES.txt
# --------------------------------------------------------------------------


def write_notices(
    out_dir: Path, root: str = "classeur", extras: Iterable[str] = ("app",), also: Iterable[str] = ALSO
) -> Path:
    """Écrit THIRD_PARTY_NOTICES.txt dans `out_dir`. `also` : paquets livrés sans être des
    dépendances (le lanceur de PyInstaller), ajoutés seulement s'ils sont installés."""
    dists = runtime_distributions(root, extras)
    for name in also:
        try:
            dists.append(metadata.distribution(name))
        except metadata.PackageNotFoundError:
            logger.debug("%s absent : non mentionné.", name)
    entries = [python_notice(), *map(notice_for, dists)]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / OUTPUT_NAME
    path.write_text(render(entries, root, metadata.version(root)), encoding="utf-8")
    return path


def render(entries: list[Notice], product: str, version: str) -> str:
    lgpl = [entry.name for entry in entries if entry.is_lgpl]
    parts = [
        f"Logiciels tiers inclus dans {product} {version}\nThird-party software included in {product} {version}",
        f"{product} est distribué sous sa propre licence (fichier LICENSE, FSL-1.1-ALv2). L'appli\n"
        "installée embarque aussi les logiciels ci-dessous, chacun sous sa licence, reproduite en\n"
        "entier plus bas.",
    ]
    if lgpl:
        parts.append(
            f"Contiennent du code sous LGPL, selon le système : {', '.join(lgpl)}. Ce code est livré\n"
            "dans des fichiers séparés (bibliothèques natives, et fichiers source Python dans le\n"
            "dossier « fpdf » pour fpdf2), que tu peux remplacer par une autre version ; son code\n"
            "source est disponible aux adresses indiquées dans chaque licence. Le texte de la\n"
            "GPL 3.0, auquel renvoie la LGPL 3.0, est reproduit à la fin."
        )
    listing = "\n".join(f"- {e.name} {e.version} : {e.licence} ({e.homepage})" for e in entries)
    parts.append(f"{LISTING_TITLE}\n{listing}")
    for entry in entries:
        body = "\n\n".join(f"[{origin}]\n\n{text}" for origin, text in entry.texts) or (
            f"Texte non fourni par le paquet. Licence déclarée : {entry.licence}. Voir {entry.homepage}"
        )
        parts.append(f"{RULE}\n{entry.name} {entry.version} : {entry.licence}\n{entry.homepage}\n{'-' * 80}\n\n{body}")
    if lgpl:
        parts.append(f"{RULE}\nGNU General Public License, version 3\n{'-' * 80}\n\n{GPL_TEXT.read_text(encoding='utf-8')}")
    return "\n\n".join(parts).rstrip() + "\n"


# --------------------------------------------------------------------------
# Garde-fous sur l'appli construite
# --------------------------------------------------------------------------


def missing_notices(
    work_dir: Path, root: str = "classeur", extras: Iterable[str] = ("app",), also: Iterable[str] = ALSO
) -> list[str]:
    """Paquets que PyInstaller a mis dans l'appli sans qu'ils aient leur mention de licence.

    `work_dir` : le dossier de travail de PyInstaller, dont les fichiers .toc listent les modules.
    """
    covered = {canonicalize_name(d.metadata["Name"]) for d in runtime_distributions(root, extras)}
    covered |= {canonicalize_name(name) for name in (root, *also)}
    owners = metadata.packages_distributions()
    bundled = {canonicalize_name(dist) for top in _bundled_modules(work_dir) for dist in owners.get(top, [])}
    return sorted(bundled - covered)


def _bundled_modules(work_dir: Path) -> set[str]:
    tops: set[str] = set()
    for toc in sorted(work_dir.glob("*.toc")):
        try:
            data = ast.literal_eval(toc.read_text(encoding="utf-8"))
        except (OSError, ValueError, SyntaxError) as error:
            logger.warning("Liste de PyInstaller illisible (%s) : %s", toc.name, error)
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, tuple) and len(item) == 3 and item[2] in MODULE_KINDS and isinstance(item[0], str):
                tops.add(item[0].split(".")[0])
            elif isinstance(item, (list, tuple)):
                stack.extend(item)
    return tops


def forbidden_binaries(folder: Path) -> list[Path]:
    """Bibliothèques natives sous GPL trouvées dans l'appli construite (vide si tout va bien)."""
    return sorted(
        {path for path in folder.rglob("*") if NATIVE.search(path.name) and FORBIDDEN.match(path.name) and path.is_file()}
    )
