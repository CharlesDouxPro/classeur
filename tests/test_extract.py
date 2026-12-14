from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image

from classeur import ocr
from classeur.extract import extract
from classeur.filetypes import Kind, detect, extension_mismatch
from classeur.understand import find_date

FIXTURES = Path(__file__).parent / "fixtures"

needs_ocr = pytest.mark.skipif(not ocr.available(), reason="Apple Vision indisponible")


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("facture.pdf", Kind.PDF),
        ("telechargement", Kind.PDF),
        ("document (3).docx", Kind.DOCX),
        ("export.xlsx", Kind.XLSX),
        ("presentation_finale_v2_DEF.pptx", Kind.PPTX),
        ("IMG_2041.jpg", Kind.IMAGE),
        ("notes.md", Kind.TEXT),
    ],
)
def test_detects_type_from_content(sandbox: Path, name: str, kind: Kind) -> None:
    assert detect(sandbox / name) == kind


def test_flags_missing_extension(sandbox: Path) -> None:
    assert extension_mismatch(sandbox / "telechargement", Kind.PDF)
    assert not extension_mismatch(sandbox / "facture.pdf", Kind.PDF)


def test_native_pdf_text(sandbox: Path) -> None:
    result = extract(sandbox / "facture.pdf", Kind.PDF)
    assert result.method == "native"
    assert "ÉLECTRA ÉNERGIE" in result.text


@needs_ocr
def test_scanned_pdf_goes_through_ocr(sandbox: Path) -> None:
    result = extract(sandbox / "scan_0012.pdf", Kind.PDF)
    assert result.method == "ocr"
    assert "15/04/2025" in result.text


@needs_ocr
def test_photo_without_text_is_a_photo(sandbox: Path) -> None:
    result = extract(sandbox / "IMG_2041.jpg", Kind.IMAGE)
    assert result.is_photo
    assert result.meta["date"] == "2025-07-15"


def test_image_without_camera_is_not_a_photo(tmp_path: Path) -> None:
    path = tmp_path / "Gemini_Generated_Image.png"
    Image.new("RGB", (64, 64), "teal").save(path)  # ni texte ni EXIF d'appareil

    assert not extract(path, Kind.IMAGE).is_photo


IPTC_SOURCE = "http://cv.iptc.org/newscodes/digitalsourcetype/"


def _png_with_source_type(path: Path, source_type: str, camera: bool = False) -> Path:
    """Un PNG dont le XMP déclare son type de source IPTC, comme l'écrivent les générateurs."""
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_itxt("XML:com.adobe.xmp", f'<rdf:Description Iptc4xmpExt:DigitalSourceType="{IPTC_SOURCE}{source_type}"/>')
    image = Image.new("RGB", (64, 64), "teal")
    exif = Image.Exif()
    if camera:
        exif[0x010F] = "Google"  # Make
    image.save(path, pnginfo=info, exif=exif.tobytes())
    return path


def test_ai_generated_image_is_recognised_by_its_metadata(tmp_path: Path) -> None:
    path = _png_with_source_type(tmp_path / "affiche.png", "trainedAlgorithmicMedia", camera=True)

    result = extract(path, Kind.IMAGE)

    assert result.is_generated
    assert not result.is_photo


def test_photo_retouched_by_ai_is_still_a_photo(tmp_path: Path) -> None:
    path = _png_with_source_type(tmp_path / "PXL_2025.png", "compositeWithTrainedAlgorithmicMedia", camera=True)

    result = extract(path, Kind.IMAGE)

    assert not result.is_generated
    assert result.is_photo


@pytest.mark.parametrize(
    ("name", "generated"),
    [
        ("Gemini_Generated_Image_6qltpl6qltpl6qlt.jpeg", True),
        ("DALL·E 2024-05-01 10.00.00 - un chat.png", True),
        ("ChatGPT Image 3 juin 2025, 14_02_11.png", True),
        ("Firefly un phare au crépuscule 12345.jpg", True),
        ("IMG_2041.jpg", False),
    ],
)
def test_ai_generated_image_is_recognised_by_its_name(tmp_path: Path, name: str, generated: bool) -> None:
    path = tmp_path / name
    Image.new("RGB", (64, 64), "teal").save(path, format="PNG")
    assert extract(path, Kind.IMAGE).is_generated is generated


def test_heic_from_a_phone_is_read(tmp_path: Path) -> None:
    # Photo HEIC de 64×64 px, EXIF Make=Apple et DateTimeOriginal=2025:08:13 18:02:11, encodée
    # une fois pour toutes : l'appli n'embarque qu'un décodeur (pi-heif, sans l'encodeur x265 sous GPL)
    path = tmp_path / "IMG_7915.HEIC"
    shutil.copyfile(FIXTURES / "IMG_7915.HEIC", path)

    result = extract(path, detect(path))

    assert result.kind == Kind.IMAGE.value
    assert result.error is None
    assert result.is_photo
    assert result.meta["date"] == "2025-08-13"


@needs_ocr
def test_screenshot_text_is_read(sandbox: Path) -> None:
    result = extract(sandbox / "Capture d’écran 2025-05-02 à 10.14.22.png", Kind.IMAGE)
    assert not result.is_photo
    assert "48213" in result.text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Date de facture : 15/01/2025", "2025-01-15"),
        ("Vol AZ 1824 – Lundi 14 juillet 2025", "2025-07-14"),
        ("Période : mars 2025", "2025-03"),
        ("exporté le 2024-11-03", "2024-11-03"),
        ("aucune date ici, 3/40/2025", None),
    ],
)
def test_find_date(text: str, expected: str | None) -> None:
    assert find_date(text) == expected
