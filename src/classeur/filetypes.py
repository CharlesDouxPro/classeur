"""Détection du vrai type d'un fichier par son contenu (magic bytes).

Repris du principe d'`EXTENSION_MAP` de hudex-data : on ne fait pas confiance à
l'extension. Un PDF nommé `telechargement` est un PDF ; un `.docx` est un zip
qui contient `word/document.xml`.
"""

from __future__ import annotations

import zipfile
from enum import Enum
from pathlib import Path


class Kind(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"
    PPTX = "pptx"
    ODF = "odf"
    OLE2 = "ole2"  # .doc / .xls anciens : pas encore lus (phase 2)
    IMAGE = "image"
    TEXT = "text"
    ARCHIVE = "archive"
    UNKNOWN = "unknown"


# Sous-familles de fichiers texte, reconnues à l'extension.
DATA_EXTENSIONS = (".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".xml")
CODE_EXTENSIONS = (
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".sh", ".sql", ".rb", ".go", ".rs", ".java",
    ".kt", ".swift", ".c", ".cpp", ".h", ".hpp", ".cs", ".php", ".r", ".ipynb",
)  # fmt: skip

EXPECTED_EXTENSIONS: dict[Kind, set[str]] = {
    Kind.PDF: {".pdf"},
    Kind.DOCX: {".docx"},
    Kind.XLSX: {".xlsx"},
    Kind.PPTX: {".pptx"},
    Kind.ODF: {".odt", ".ods", ".odp"},
    Kind.OLE2: {".doc", ".xls", ".ppt"},
    Kind.IMAGE: {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".heic"},
    Kind.TEXT: {".txt", ".md", ".markdown", ".csv", ".json", ".xml", ".html", ".htm", ".rtf", ".eml"},
    Kind.ARCHIVE: {".zip"},
}

# Extension canonique à donner à un fichier qui n'en a pas (ou une fausse).
CANONICAL_EXTENSION: dict[Kind, str] = {
    Kind.PDF: ".pdf",
    Kind.DOCX: ".docx",
    Kind.XLSX: ".xlsx",
    Kind.PPTX: ".pptx",
    Kind.ARCHIVE: ".zip",
}

_ZIP_MEMBERS = {
    "word/document.xml": Kind.DOCX,
    "xl/workbook.xml": Kind.XLSX,
    "ppt/presentation.xml": Kind.PPTX,
}


def detect(path: Path) -> Kind:
    with open(path, "rb") as f:
        head = f.read(4096)
    if head.startswith(b"%PDF-"):
        return Kind.PDF
    if head.startswith(b"PK\x03\x04"):
        return _zip_kind(path)
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return Kind.OLE2
    if (
        head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM"))
        or head.startswith((b"II*\x00", b"MM\x00*"))
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
        or (head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1"))
    ):
        return Kind.IMAGE
    if _looks_like_text(head):
        return Kind.TEXT
    return Kind.UNKNOWN


def extension_mismatch(path: Path, kind: Kind) -> bool:
    """Vrai si l'extension du fichier ne correspond pas à son contenu."""
    expected = EXPECTED_EXTENSIONS.get(kind)
    return bool(expected) and path.suffix.lower() not in expected


def _zip_kind(path: Path) -> Kind:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            for member, kind in _ZIP_MEMBERS.items():
                if member in names:
                    return kind
            if "mimetype" in names and zf.read("mimetype").startswith(
                b"application/vnd.oasis.opendocument"
            ):
                return Kind.ODF
    except zipfile.BadZipFile:
        return Kind.UNKNOWN
    return Kind.ARCHIVE


def _looks_like_text(head: bytes) -> bool:
    if not head or b"\x00" in head:
        return False
    for encoding in ("utf-8", "cp1252"):
        try:
            head.decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False
