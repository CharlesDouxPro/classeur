"""Extraction du contenu utile au classement, format par format.

Le principe vient du pipeline vision de hudex-data : on lit d'abord la couche
texte native (pdfium, python-docx...), et on ne passe par l'OCR que lorsqu'elle
manque (PDF scanné, image). Pour classer, inutile de tout lire : on s'arrête aux
premières pages et à quelques milliers de caractères.

Une image d'appareil photo (EXIF) sans texte est marquée `is_photo` : sa
description par un modèle de vision (Qwen3-VL) viendra en phase 2. Les logos,
images générées et captures ne sont pas des photos.
"""

from __future__ import annotations

import codecs
import functools
import re
import threading
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from classeur import ocr
from classeur.filetypes import Kind

# À incrémenter à chaque changement de ce qui est extrait : l'index relit alors les
# fichiers au lieu de réutiliser une extraction périmée.
EXTRACTOR_VERSION = 3
EXIF_MAKE, EXIF_MODEL, EXIF_DATETIME, EXIF_IFD, EXIF_DATETIME_ORIGINAL = 0x010F, 0x0110, 0x0132, 0x8769, 0x9003

MAX_CHARS = 4000
MAX_PAGES = 3
OCR_PAGES = 2
OCR_DPI = 200
MIN_CHARS_PER_PAGE = 50  # en dessous, la page est un scan (seuil repris de hudex)
MIN_PHOTO_TEXT = 25  # en dessous, une image est une photo plutôt qu'un document
# Type de source IPTC d'une image entièrement générée par IA, écrit dans le XMP ou le
# manifeste C2PA (Gemini, DALL·E, Firefly…). « compositeWithTrainedAlgorithmicMedia »,
# une photo retouchée par IA, ne correspond pas (majuscule) : elle reste une photo.
AI_SOURCE_TYPE = b"trainedAlgorithmicMedia"
MAX_PROVENANCE_BYTES = 64 * 1024 * 1024  # le manifeste peut être en fin de fichier
GENERATED_NAME = re.compile(
    r"^(Gemini_Generated_Image_|DALL[·.\- ]?E[ _]|ChatGPT Image|Firefly[ _]|ideogram[ _-]"
    r"|Leonardo_|grok[-_]image|Midjourney[ _])",
    re.I,
)


# pdfium refuse deux appels en même temps, même sur deux documents : dans un même processus,
# tout ce qui l'ouvre (lecture, aperçu) passe par ce verrou. Les processus de lecture ont chacun le leur.
PDFIUM_LOCK = threading.Lock()


@dataclass
class Extraction:
    kind: str
    text: str = ""
    method: str = "none"  # native | ocr | none
    pages_total: int | None = None
    pages_read: int = 0
    is_photo: bool = False
    is_generated: bool = False  # image générée par IA : un visuel, quel que soit son texte
    meta: dict[str, Any] = field(default_factory=dict)  # title, author, date (ISO)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "version": EXTRACTOR_VERSION}


def extract(path: Path, kind: Kind) -> Extraction:
    handler = _HANDLERS.get(kind)
    if handler is None:
        return Extraction(kind=kind.value, error=f"type {kind.value} pas encore lu")
    try:
        result = handler(path)
    except Exception as e:  # un fichier illisible ne bloque pas le scan
        return Extraction(kind=kind.value, error=f"{type(e).__name__}: {e}")
    result.text = _clean(result.text)[:MAX_CHARS]
    return result


# --------------------------------------------------------------------------
# Formats
# --------------------------------------------------------------------------


def _pdf(path: Path) -> Extraction:
    import pypdfium2 as pdfium

    with PDFIUM_LOCK:  # l'OCR se fait après, verrou rendu : il ne bloque pas un aperçu
        pdf = pdfium.PdfDocument(str(path))
        try:
            raw = pdf.get_metadata_dict()
            meta = {
                "title": raw.get("Title") or None,
                "author": raw.get("Author") or None,
                "date": _pdf_date(raw.get("CreationDate")),
            }
            total = len(pdf)
            pages = range(min(total, MAX_PAGES))
            texts = []
            for i in pages:
                textpage = pdf[i].get_textpage()
                texts.append(textpage.get_text_bounded())
                textpage.close()
            text = "\n".join(texts)
            scans = []
            if len(text.strip()) < MIN_CHARS_PER_PAGE * len(pages) and ocr.available():
                scans = [pdf[i].render(scale=OCR_DPI / 72).to_pil() for i in pages[:OCR_PAGES]]
        finally:
            pdf.close()
    method = "native"
    if scans:
        text = "\n".join(ocr.ocr_image(scan) for scan in scans)
        method = "ocr"
    return Extraction(
        kind=Kind.PDF.value,
        text=text,
        method=method,
        pages_total=total,
        pages_read=len(pages) if method == "native" else min(len(pages), OCR_PAGES),
        meta=meta,
    )


def _docx(path: Path) -> Extraction:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables[:5]:
        for row in table.rows[:30]:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return Extraction(
        kind=Kind.DOCX.value,
        text="\n".join(parts),
        method="native",
        meta=_core_meta(doc.core_properties),
    )


def _xlsx(path: Path) -> Extraction:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        parts = []
        for ws in wb.worksheets[:3]:
            parts.append(f"# Feuille : {ws.title}")
            for row in ws.iter_rows(max_row=40, values_only=True):
                cells = [str(v) for v in row if v is not None]
                if cells:
                    parts.append(" | ".join(cells))
        meta = _core_meta(wb.properties, author_attr="creator")
        return Extraction(
            kind=Kind.XLSX.value,
            text="\n".join(parts),
            method="native",
            pages_total=len(wb.worksheets),
            meta=meta,
        )
    finally:
        wb.close()


def _pptx(path: Path) -> Extraction:
    from pptx import Presentation

    prs = Presentation(str(path))
    parts = []
    for slide in list(prs.slides)[:15]:
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                parts.append(shape.text_frame.text)
    return Extraction(
        kind=Kind.PPTX.value,
        text="\n".join(parts),
        method="native",
        pages_total=len(prs.slides),
        meta=_core_meta(prs.core_properties),
    )


def _odf(path: Path) -> Extraction:
    with zipfile.ZipFile(path) as zf:
        xml = zf.read("content.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</text:(p|h)>", "\n", xml)
    return Extraction(kind=Kind.ODF.value, text=re.sub(r"<[^>]+>", " ", xml), method="native")


def _text(path: Path) -> Extraction:
    raw = path.read_bytes()[:65536]
    try:
        text = codecs.getincrementaldecoder("utf-8")().decode(raw, final=False)
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    if path.suffix.lower() in (".html", ".htm", ".xml"):
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
    return Extraction(kind=Kind.TEXT.value, text=text, method="native")


def _image(path: Path) -> Extraction:
    from PIL import Image, ImageOps

    _register_heif()
    with Image.open(path) as img:
        exif = img.getexif()
        original = exif.get_ifd(EXIF_IFD).get(EXIF_DATETIME_ORIGINAL)
        from_camera = bool(original or exif.get(EXIF_MAKE) or exif.get(EXIF_MODEL))
        meta: dict[str, Any] = {
            "date": _exif_date(original or exif.get(EXIF_DATETIME)),
            "size": list(img.size),
        }
        text, method = "", "none"
        if ocr.available():
            text = ocr.ocr_image(ImageOps.exif_transpose(img))
            method = "ocr"
    is_generated = looks_generated(path)
    is_photo = from_camera and not is_generated and len(text.strip()) < MIN_PHOTO_TEXT
    return Extraction(
        kind=Kind.IMAGE.value,
        text="" if is_photo else text,
        method=method,
        pages_total=1,
        pages_read=1,
        is_photo=is_photo,
        is_generated=is_generated,
        meta=meta,
    )


def looks_generated(path: Path) -> bool:
    """Vrai pour une image générée par IA : nom donné par l'outil, ou type de source IPTC."""
    if GENERATED_NAME.match(path.name):
        return True
    try:
        with open(path, "rb") as f:
            return AI_SOURCE_TYPE in f.read(MAX_PROVENANCE_BYTES)
    except OSError:
        return False


@functools.cache
def _register_heif() -> bool:
    """Apprend à Pillow à ouvrir les HEIC de l'iPhone, une seule fois.

    pi-heif plutôt que pillow-heif : il ne fait que décoder et n'embarque pas l'encodeur x265,
    sous GPL, qui obligerait à publier toute l'appli installée sous GPL.
    """
    try:
        from pi_heif import register_heif_opener
    except ImportError:
        return False
    register_heif_opener()
    return True


_HANDLERS = {
    Kind.PDF: _pdf,
    Kind.DOCX: _docx,
    Kind.XLSX: _xlsx,
    Kind.PPTX: _pptx,
    Kind.ODF: _odf,
    Kind.TEXT: _text,
    Kind.IMAGE: _image,
}


# --------------------------------------------------------------------------
# Utilitaires
# --------------------------------------------------------------------------


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _core_meta(props: Any, author_attr: str = "author") -> dict[str, Any]:
    created = getattr(props, "created", None)
    return {
        "title": getattr(props, "title", None) or None,
        "author": getattr(props, author_attr, None) or None,
        "date": created.date().isoformat() if isinstance(created, datetime) else None,
    }


def _pdf_date(value: str | None) -> str | None:
    match = re.match(r"D:(\d{4})(\d{2})(\d{2})", value or "")
    return f"{match[1]}-{match[2]}-{match[3]}" if match else None


def _exif_date(value: Any) -> str | None:
    match = re.match(r"(\d{4}):(\d{2}):(\d{2})", str(value or ""))
    return f"{match[1]}-{match[2]}-{match[3]}" if match else None
