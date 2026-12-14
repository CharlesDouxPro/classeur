"""Garde-fous : où classeur a le droit d'écrire.

Un bac à sable est un dossier qui contient le fichier marqueur `.classeur-sandbox`.
La ligne de commande passe par `require_sandbox`. L'appli peut aussi ranger un vrai
dossier choisi par l'utilisateur, après `require_folder` : jamais la racine du disque,
le dossier personnel lui-même, un dossier système, d'applications ou caché, ni un
projet de code entier. Dans les deux cas, chaque déplacement passe par `ensure_inside` :
un chemin qui sortirait du dossier (`..`, lien symbolique) est refusé avant toute
écriture. Seule `sandbox import` lit un dossier extérieur, et elle ne fait que copier.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

MARKER = ".classeur-sandbox"
STATE_DIR = ".classeur"

# Fichiers d'identifiants : classeur ne les lit pas, ne les copie pas, ne les déplace pas.
# Pas de « .key » : c'est aussi l'extension des présentations Keynote.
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


class UnsafePathError(Exception):
    """Un dossier ou un chemin interdit a été refusé."""


def _system_dirs() -> list[Path]:
    """Les dossiers du système et des applications, jamais rangés."""
    if sys.platform == "win32":
        names = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA")
        return [Path(value) for name in names if (value := os.environ.get(name))]
    folders = ["/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/opt", "/boot", "/dev", "/proc", "/sys", "/run",
               "/snap", "/var/lib"]  # fmt: skip
    if sys.platform == "darwin":
        folders += ["/System", "/Library", "/Applications", "/cores", "/private/etc", "/private/var/db"]
        home = Path.home()
        return [Path(f) for f in folders] + [home / "Library", home / "Applications"]
    return [Path(f) for f in folders]


def require_folder(root: Path) -> Path:
    """Un dossier choisi par l'utilisateur, résolu, ou une erreur s'il ne doit pas être rangé."""
    root = Path(root).expanduser()
    if not root.is_dir():
        raise UnsafePathError(f"{root} n'est pas un dossier.")
    root = root.resolve(strict=True)
    home = Path.home().resolve()
    if root == Path(root.anchor) or root == home or root in home.parents:
        raise UnsafePathError(f"{root} est la racine du disque ou ton dossier personnel : refusé.")
    if any(root == d or root.is_relative_to(d) for d in (p.resolve() for p in _system_dirs())):
        raise UnsafePathError(f"{root} est un dossier système ou d'applications : refusé.")
    if root.is_relative_to(home) and any(part.startswith(".") for part in root.relative_to(home).parts):
        raise UnsafePathError(f"{root} est un dossier caché (réglages d'applications) : refusé.")
    from classeur.scan import is_atomic_dir  # scan dépend de ce module : import au moment de l'appel

    if is_atomic_dir(root):
        raise UnsafePathError(f"{root} est un projet de code ou un paquet : le ranger casserait ses chemins. Refusé.")
    return root


def require_sandbox(root: Path) -> Path:
    """Le bac à sable *root*, résolu, ou une erreur si ce n'en est pas un."""
    root = Path(root).expanduser()
    if not root.exists():
        raise UnsafePathError(
            f"{root} n'existe pas. Crée un bac à sable avec `classeur sandbox create`."
        )
    root = require_folder(root)
    if not (root / MARKER).is_file():
        raise UnsafePathError(
            f"{root} n'est pas un bac à sable classeur (fichier {MARKER} absent). "
            "Le prototype ne travaille que dans un bac à sable : "
            "`classeur sandbox create`, puis `classeur sandbox import` pour y copier des fichiers."
        )
    return root


def require_app_sandbox(root: Path, expected: Path) -> Path:
    """Le bac de démonstration de l'appli, à l'endroit exact où elle l'a créé, ou une erreur.

    L'appli installée garde ses données sous ~/Library, APPDATA ou ~/.local, que `require_folder`
    refuse à raison : seul ce bac à sable-là, marqué et sans lien symbolique, y est accepté.
    """
    root = Path(root).expanduser()
    if root.is_symlink() or not root.is_dir():
        raise UnsafePathError(f"{root} n'est pas le bac de démonstration de classeur : refusé.")
    root = root.resolve(strict=True)
    if root != Path(expected).expanduser().resolve() or not (root / MARKER).is_file():
        raise UnsafePathError(f"{root} n'est pas le bac de démonstration de classeur : refusé.")
    return root


def ensure_inside(root: Path, path: Path) -> Path:
    """*path* résolu, s'il est bien dans *root* (et pas dans son état interne)."""
    resolved = Path(path).resolve(strict=False)
    if not resolved.is_relative_to(root) or resolved == root:
        raise UnsafePathError(f"{path} sort du bac à sable {root} : refusé.")
    relative = resolved.relative_to(root)
    if relative.parts[0] in (STATE_DIR, MARKER):
        raise UnsafePathError(f"{path} touche l'état interne de classeur : refusé.")
    return resolved


def state_dir(root: Path) -> Path:
    path = root / STATE_DIR
    path.mkdir(exist_ok=True)
    return path


def looks_secret(path: Path) -> bool:
    """Vrai pour un fichier qui ressemble à des identifiants, d'après son nom ou ses premiers octets.

    Mieux vaut laisser en place un fichier anodin que lire, indexer ou copier des
    codes de secours, une clé privée ou un secret OAuth.
    """
    if SECRET_NAME.search(path.name):
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(SECRET_SNIFF_BYTES)
    except OSError:
        return False
    return SECRET_CONTENT.search(head) is not None
