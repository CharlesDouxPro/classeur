"""L'aperçu d'un fichier du plan, et l'ouvrir ou le montrer avec le système.

Ce qu'on montre : la première page d'un PDF, l'image elle-même, ou le début du texte déjà lu
pendant l'analyse. Rien n'est écrit sur le disque : l'image part en `data:` dans la réponse.

Sans licence, l'aperçu est flouté ici, côté serveur (un filtre dans la page se retirerait d'un
clic) : l'image est réduite puis floutée ; d'un texte, seule la première ligne reste lisible,
les autres sont brouillées (même longueur de mots, autres lettres).

« Ouvrir » ne vaut que pour les documents et les images dont le contenu correspond à
l'extension : un script, un exécutable ou un raccourci n'a droit qu'à « Montrer dans le
Finder ». Les chemins arrivent déjà vérifiés par `safety.ensure_inside`.
"""

from __future__ import annotations

import base64
import io
import logging
import os
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image

logger = logging.getLogger(__name__)

PREVIEW_PX = 900  # plus grand côté de l'aperçu net
LOCKED_PX = 420  # plus grand côté de l'aperçu flouté
BLUR_RADIUS = 5  # léger : on devine le document, on ne le lit pas
MAX_SOURCE_PIXELS = 60_000_000  # au-delà, on ne décode pas (image piégée ou démesurée)
MAX_PDF_SCALE = 3.0
JPEG_QUALITY = 82
MAX_LINES = 40
LINE_CHARS = 90
SCRAMBLE = "eaisnrtulodcmpv"  # des lettres courantes : le texte brouillé a l'air d'un texte
LAUNCH_TIMEOUT_SECONDS = 10

OPENABLE = frozenset(
    {
        ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".rtf",
        ".txt", ".md", ".csv",
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".tif", ".tiff", ".bmp",
    }
)  # fmt: skip

if sys.platform == "darwin":
    REVEAL_LABEL = "Montrer dans le Finder"
elif sys.platform == "win32":
    REVEAL_LABEL = "Montrer dans l'Explorateur"
else:
    REVEAL_LABEL = "Montrer dans le dossier"


@dataclass(frozen=True)
class Preview:
    image: str | None  # data:image/jpeg;base64,…
    lines: tuple[str, ...]  # début du texte, ligne par ligne
    locked: bool
    note: str | None = None  # pourquoi il n'y a pas d'aperçu


def make(path: Path, kind: str, text: str, locked: bool) -> Preview:
    """L'aperçu de *path* ; jamais d'exception pour un fichier abîmé : une note à la place."""
    picture, note = _picture(path, kind) if kind in ("pdf", "image") else (None, None)
    lines = _lines(text)
    if picture is None and not lines:
        return Preview(image=None, lines=(), locked=locked, note=note or "Pas d'aperçu pour ce type de fichier.")
    if locked:
        return Preview(
            image=_encode(_blur(picture)) if picture else None,
            lines=lines[:1] + tuple(scramble(line) for line in lines[1:]),
            locked=True,
            note=note,
        )
    return Preview(image=_encode(picture) if picture else None, lines=lines, locked=False, note=note)


def can_open(path: Path, ext_mismatch: bool) -> bool:
    """Vrai pour un document ou une image dont le contenu correspond à l'extension."""
    return not ext_mismatch and path.suffix.lower() in OPENABLE


def open_with_default(path: Path) -> None:
    """Ouvre *path* avec l'application par défaut du système ; OSError si c'est impossible."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]  # n'existe que sous Windows
        return
    _launch(["/usr/bin/open", str(path)] if sys.platform == "darwin" else ["xdg-open", str(path)])


def reveal(path: Path) -> None:
    """Montre *path* dans le Finder ou l'Explorateur, sinon ouvre son dossier ; OSError si c'est impossible."""
    if sys.platform == "darwin":
        _launch(["/usr/bin/open", "-R", str(path)])
    elif sys.platform == "win32":
        _launch(["explorer", f"/select,{path}"])
    else:
        _launch(["xdg-open", str(path.parent)])


def scramble(line: str) -> str:
    """Les mêmes mots, de la même longueur, mais illisibles ; espaces et ponctuation gardés."""
    out = []
    for i, char in enumerate(line):
        if char.isdigit():
            out.append("0")
        elif char.isalpha():
            letter = SCRAMBLE[(i * 7 + ord(char)) % len(SCRAMBLE)]
            out.append(letter.upper() if char.isupper() else letter)
        else:
            out.append(char)
    scrambled = "".join(out)
    return scrambled if scrambled != line else "·" * len(line)


# --------------------------------------------------------------------------
# Images
# --------------------------------------------------------------------------


class _TooLarge(Exception):
    pass


def _picture(path: Path, kind: str) -> tuple[Image | None, str | None]:
    try:
        return (_pdf_page(path) if kind == "pdf" else _photo(path)), None
    except _TooLarge:
        return None, "Image trop grande pour un aperçu : ouvre-la."
    except Exception as error:  # noqa: BLE001 (pdfium et Pillow lèvent de tout pour un fichier abîmé)
        logger.info("Aperçu impossible pour %s : %s", path.name, error)
        return None, "Aperçu impossible : le fichier semble abîmé ou d'un format inhabituel."


def _pdf_page(path: Path) -> Image:
    import pypdfium2 as pdfium

    from classeur.extract import PDFIUM_LOCK

    with PDFIUM_LOCK:  # pdfium refuse deux appels en même temps : une lecture peut tourner à côté
        pdf = pdfium.PdfDocument(str(path))
        try:
            page = pdf[0]
            width, height = page.get_size()
            scale = min(MAX_PDF_SCALE, PREVIEW_PX / max(width, height, 1))
            return page.render(scale=scale).to_pil().convert("RGB")
        finally:
            pdf.close()


def _photo(path: Path) -> Image:
    from PIL import Image as PilImage
    from PIL import ImageOps

    from classeur.extract import _register_heif

    _register_heif()
    with PilImage.open(path) as img:
        if img.size[0] * img.size[1] > MAX_SOURCE_PIXELS:
            raise _TooLarge
        img.draft("RGB", (PREVIEW_PX, PREVIEW_PX))  # JPEG : décode directement en petit
        picture = ImageOps.exif_transpose(img).convert("RGB")
    picture.thumbnail((PREVIEW_PX, PREVIEW_PX))
    return picture


def _blur(picture: Image) -> Image:
    from PIL import ImageFilter

    small = picture.copy()
    small.thumbnail((LOCKED_PX, LOCKED_PX))
    return small.filter(ImageFilter.GaussianBlur(BLUR_RADIUS))


def _encode(picture: Image) -> str:
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


# --------------------------------------------------------------------------
# Texte et système
# --------------------------------------------------------------------------


def _lines(text: str) -> tuple[str, ...]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if lines and lines[-1]:
                lines.append("")
            continue
        lines.extend(textwrap.wrap(line, LINE_CHARS) or [line])
        if len(lines) >= MAX_LINES:
            break
    return tuple(lines[:MAX_LINES])


def _launch(argv: list[str]) -> None:
    """Lance une commande du système, sans shell ; OSError si elle échoue."""
    try:
        completed = subprocess.run(argv, check=False, timeout=LAUNCH_TIMEOUT_SECONDS, capture_output=True)
    except subprocess.TimeoutExpired as error:
        raise OSError("le système ne répond pas") from error
    if completed.returncode != 0:
        raise OSError(completed.stderr.decode("utf-8", "replace").strip() or f"code {completed.returncode}")
