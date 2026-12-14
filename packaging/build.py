"""Construit l'appli installable du système courant : .dmg (macOS), installeur .exe (Windows), .tar.gz (Linux).

    UV_PROJECT_ENVIRONMENT=.venv-build uv sync --frozen --extra app --extra agent --no-dev
    UV_PROJECT_ENVIRONMENT=.venv-build uv run --frozen --no-dev --with pyinstaller python packaging/build.py

Dans un environnement à part, sans les modèles (torch, mlx…) : l'appli installée garde le
moteur léger (règles, TF-IDF, OCR du système) et reste petite. Le moteur de l'agent classeur
(llama.cpp, quelques Mo) y est ; son modèle (530 Mo) se télécharge depuis l'appli, au clic.
Construite sans l'extra `agent`, l'appli marche aussi : la carte de l'agent dit qu'il n'est pas
inclus. La CI (.github/workflows/release.yml) fait la même chose sur les trois systèmes.

Licences : l'appli contient LICENSE et THIRD_PARTY_NOTICES.txt (dossier « licences »), écrit
par notices.py ; fpdf2 (LGPL) y est en fichiers source remplaçables (hooks/hook-fpdf.py). La
construction échoue si une bibliothèque sous GPL (x265, readline) s'y trouve.

Signature, seulement si ces variables existent (sinon l'appli n'est pas signée) :
- macOS : MACOS_SIGN_IDENTITY (« Developer ID Application: … ») signe l'appli ;
  APPLE_ID, APPLE_TEAM_ID et APPLE_APP_PASSWORD la font notariser par Apple.
- Windows : pas encore (SmartScreen avertira au premier lancement).
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import notices  # packaging/notices.py, à côté de ce script
from PIL import Image, ImageDraw

logger = logging.getLogger("build")

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
ENTRY = PACKAGING / "classeur_app.py"
STATIC = ROOT / "src" / "classeur" / "app" / "static"
HOOKS = PACKAGING / "hooks"
OWN_LICENCE = ROOT / "LICENSE"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
APP_NAME = "classeur"
BUNDLE_ID = "io.github.charlesdouxpro.classeur"  # identifiant de l'appli Mac : ne plus le changer après la 1re version
ENTITLEMENTS = PACKAGING / "macos" / "entitlements.plist"
INNO_SCRIPT = PACKAGING / "windows" / "classeur.iss"
INNO_DEFAULT = Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe")
# Les extras de pyproject.toml embarqués dans l'appli (leurs licences vont dans THIRD_PARTY_NOTICES)
EXTRAS = ("app", "agent")
# Garde-fou si on construit depuis l'environnement de développement : jamais les modèles dans l'appli
EXCLUDED = ("torch", "torchvision", "transformers", "sentence_transformers", "mlx", "mlx_lm",
            "gliner2", "tensorflow", "matplotlib", "IPython", "pytest", "_pytest", "tkinter",
            "readline", "curses",  # GNU readline (GPL) arrive avec le Python de conda ; inutile dans une fenêtre
            "pillow_heif")  # son encodeur x265 est sous GPL : l'appli lit les HEIC avec pi-heif  # fmt: skip
ICON_SIZE = 1024
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
GREEN, FOLDER_BACK, FOLDER_FRONT = "#2d6a58", "#d9982b", "#f3c552"


class BuildError(RuntimeError):
    """Une étape de construction a échoué ; le message dit laquelle."""


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def target() -> str:
    """macos-arm64, windows-x64, linux-x64… : le système et le processeur de l'appli construite."""
    system = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    return f"{system}-{'arm64' if machine in ('arm64', 'aarch64') else 'x64'}"


# --------------------------------------------------------------------------
# Icône : un dossier jaune sur fond vert, les couleurs de l'appli
# --------------------------------------------------------------------------


def make_icons(out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    s = ICON_SIZE / 1024
    image = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((40 * s, 40 * s, 984 * s, 984 * s), radius=210 * s, fill=GREEN)
    draw.rounded_rectangle((220 * s, 275 * s, 480 * s, 400 * s), radius=40 * s, fill=FOLDER_BACK)
    draw.rounded_rectangle((220 * s, 330 * s, 804 * s, 760 * s), radius=48 * s, fill=FOLDER_BACK)
    draw.rounded_rectangle((220 * s, 410 * s, 804 * s, 770 * s), radius=48 * s, fill=FOLDER_FRONT)
    paths = {"png": out / "classeur.png", "ico": out / "classeur.ico", "icns": out / "classeur.icns"}
    image.save(paths["png"])
    image.save(paths["ico"], sizes=ICO_SIZES)
    image.save(paths["icns"])
    return paths


# --------------------------------------------------------------------------
# PyInstaller : un dossier (pas un exécutable unique : démarrage rapide, moins d'alertes antivirus)
# --------------------------------------------------------------------------


def write_licences(out: Path) -> Path:
    """Le dossier « licences » de l'appli : notre LICENSE et les mentions des logiciels tiers."""
    shutil.rmtree(out, ignore_errors=True)
    path = notices.write_notices(out, extras=_installed_extras())
    shutil.copyfile(OWN_LICENCE, out / "LICENSE")
    logger.info("Mentions de licence : %s (%.1f Mo)", path, path.stat().st_size / 1_000_000)
    return out


def _has_agent_engine() -> bool:
    import importlib.util

    return importlib.util.find_spec("llama_cpp") is not None


def _installed_extras() -> tuple[str, ...]:
    """EXTRAS, sans l'agent si l'environnement de construction n'a pas son moteur."""
    return EXTRAS if _has_agent_engine() else tuple(extra for extra in EXTRAS if extra != "agent")


def run_pyinstaller(icons: dict[str, Path], licences: Path) -> Path:
    import PyInstaller.__main__  # fourni par `uv run --with pyinstaller`

    args = [
        str(ENTRY), "--name", APP_NAME, "--windowed", "--noconfirm", "--clean", "--log-level", "WARN",
        "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"), "--specpath", str(BUILD),
        "--paths", str(ROOT / "src"),
        "--add-data", f"{STATIC}{os.pathsep}classeur/app/static",
        "--add-data", f"{licences}{os.pathsep}licences",
        "--additional-hooks-dir", str(HOOKS),
        "--icon", str(icons["icns"] if sys.platform == "darwin" else icons["ico"]),
    ]  # fmt: skip
    for module in EXCLUDED:
        args += ["--exclude-module", module]
    if sys.platform == "darwin":
        args += ["--osx-bundle-identifier", BUNDLE_ID]
    else:
        args += ["--collect-all", "rapidocr"]  # modèles ONNX et réglages de l'OCR hors Mac
    if _has_agent_engine():
        args += ["--collect-all", "llama_cpp"]  # ses bibliothèques natives (libllama, ggml, Metal)
    PyInstaller.__main__.run(args)
    built = DIST / (f"{APP_NAME}.app" if sys.platform == "darwin" else APP_NAME)
    if not built.exists():
        raise BuildError(f"PyInstaller n'a pas produit {built}.")
    unlisted = notices.missing_notices(BUILD / "pyinstaller" / APP_NAME, extras=_installed_extras())
    if unlisted:
        raise BuildError(f"paquets embarqués sans mention de licence ({', '.join(unlisted)}) : ajoute-les à ALSO dans notices.py.")
    forbidden = notices.forbidden_binaries(built)
    if forbidden:
        names = ", ".join(sorted({path.name for path in forbidden}))
        raise BuildError(f"bibliothèques sous GPL dans l'appli ({names}) : toute l'appli devrait passer sous GPL.")
    return built


# --------------------------------------------------------------------------
# Paquets par système
# --------------------------------------------------------------------------


def package_macos(app: Path, name: str) -> Path:
    identity = os.environ.get("MACOS_SIGN_IDENTITY", "").strip()
    if identity:
        _run(["codesign", "--force", "--deep", "--options", "runtime", "--timestamp",
              "--entitlements", str(ENTITLEMENTS), "--sign", identity, str(app)])  # fmt: skip
    else:
        logger.warning("Appli non signée (MACOS_SIGN_IDENTITY absent) : clic droit → Ouvrir au premier lancement.")
    staging = BUILD / "dmg"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    shutil.copytree(app, staging / app.name, symlinks=True)
    (staging / "Applications").symlink_to("/Applications")
    dmg = DIST / f"{name}.dmg"
    _run(["hdiutil", "create", "-volname", APP_NAME, "-srcfolder", str(staging), "-ov", "-format", "UDZO", str(dmg)])
    if identity:
        _run(["codesign", "--sign", identity, "--timestamp", str(dmg)])
        _notarize(dmg)
    return dmg


def _notarize(dmg: Path) -> None:
    apple = {key: os.environ.get(key, "").strip() for key in ("APPLE_ID", "APPLE_TEAM_ID", "APPLE_APP_PASSWORD")}
    if not all(apple.values()):
        logger.warning("Pas de notarisation (APPLE_ID, APPLE_TEAM_ID ou APPLE_APP_PASSWORD absent).")
        return
    _run(["xcrun", "notarytool", "submit", str(dmg), "--apple-id", apple["APPLE_ID"], "--team-id",
          apple["APPLE_TEAM_ID"], "--password", apple["APPLE_APP_PASSWORD"], "--wait"])  # fmt: skip
    _run(["xcrun", "stapler", "staple", str(dmg)])


def package_windows(folder: Path, name: str, icon: Path) -> Path:
    iscc = shutil.which("iscc") or (str(INNO_DEFAULT) if INNO_DEFAULT.exists() else None)
    if iscc is None:
        raise BuildError("Inno Setup (iscc) introuvable : `choco install innosetup`.")
    _run([iscc, f"/DAppVersion={version()}", f"/DSourceDir={folder}", f"/DOutputDir={DIST}",
          f"/DOutputName={name}-setup", f"/DIconFile={icon}", str(INNO_SCRIPT)])  # fmt: skip
    return DIST / f"{name}-setup.exe"


def package_linux(folder: Path, name: str) -> Path:
    archive = DIST / f"{name}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(folder, arcname=APP_NAME)
    return archive


def _run(command: list[str]) -> None:
    shown = [part if "PASSWORD" not in part.upper() else "***" for part in command]
    logger.info("$ %s", " ".join(shown))
    try:
        subprocess.run(command, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise BuildError(f"Échec de {command[0]} : {error}") from error


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    name = f"{APP_NAME}-{version()}-{target()}"
    try:
        icons = make_icons(BUILD / "icones")
        built = run_pyinstaller(icons, write_licences(BUILD / "licences"))
        if sys.platform == "darwin":
            artifact = package_macos(built, name)
        elif sys.platform == "win32":
            artifact = package_windows(built, name, icons["ico"])
        else:
            artifact = package_linux(built, name)
    except BuildError as error:
        logger.error("ÉCHEC : %s", error)
        return 1
    size_mb = artifact.stat().st_size / 1_000_000
    logger.info("Prêt : %s (%.0f Mo)", artifact, size_mb)
    return 0


if __name__ == "__main__":
    sys.exit(main())
