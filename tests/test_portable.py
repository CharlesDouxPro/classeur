"""Ce qui doit marcher hors Mac : choix des moteurs (OCR, LLM), noms valides sous Windows,
fichiers texte en UTF-8."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from classeur import llm, ocr
from classeur import understand
from classeur.organize import sanitize, type_folder

from .test_understand import raw, record

SRC = Path(__file__).resolve().parents[1] / "src" / "classeur"


# --------------------------------------------------------------------------
# OCR : Apple Vision sur Mac, RapidOCR ailleurs
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("vision", "rapid", "expected"),
    [(True, True, "vision"), (False, True, "rapidocr"), (False, False, "none")],
)
def test_ocr_engine_is_chosen_by_what_is_installed(
    monkeypatch: pytest.MonkeyPatch, vision: bool, rapid: bool, expected: str
) -> None:
    monkeypatch.delenv("CLASSEUR_OCR", raising=False)
    monkeypatch.setattr(ocr, "_vision_available", lambda: vision)
    monkeypatch.setattr(ocr, "_rapidocr_available", lambda: rapid)

    assert ocr.engine_name() == expected
    assert ocr.available() is (expected != "none")


def test_ocr_engine_can_be_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLASSEUR_OCR", "none")
    assert not ocr.available()

    monkeypatch.setenv("CLASSEUR_OCR", "tesseract")
    with pytest.raises(ValueError, match="vision, rapidocr, none"):
        ocr.engine_name()


# La police par défaut de Pillow n'a pas les capitales accentuées : une police système
ACCENTED_FONTS = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",  # macOS
    "C:/Windows/Fonts/arial.ttf",  # Windows
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",  # Linux (fonts-dejavu-core)
)


def _french_lines() -> Image.Image:
    path = next((p for p in ACCENTED_FONTS if Path(p).is_file()), None)
    if path is None:
        pytest.skip("aucune police système avec les accents")
    font = ImageFont.truetype(path, 40)
    image = Image.new("RGB", (1000, 200), "white")
    draw = ImageDraw.Draw(image)
    draw.text((30, 30), "Facture Électra Énergie", fill="black", font=font)
    draw.text((30, 120), "Total à payer 84,90", fill="black", font=font)
    return image


def test_rapidocr_reads_french_top_to_bottom(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("rapidocr")
    monkeypatch.setenv("CLASSEUR_OCR", "rapidocr")

    text = ocr.ocr_image(_french_lines())

    lines = text.splitlines()
    assert "Électra Énergie" in lines[0]
    assert "84,90" in lines[-1]


# --------------------------------------------------------------------------
# LLM : MLX sur Mac Apple Silicon, llama.cpp ailleurs
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("mlx", "expected"), [(True, "mlx"), (False, "llamacpp")])
def test_llm_engine_is_chosen_by_the_machine(monkeypatch: pytest.MonkeyPatch, mlx: bool, expected: str) -> None:
    monkeypatch.delenv("CLASSEUR_LLM", raising=False)
    monkeypatch.setattr(llm, "_mlx_available", lambda: mlx)
    assert llm.engine_name() == expected


def test_llm_engine_can_be_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLASSEUR_LLM", "llamacpp")
    assert llm.engine_name() == "llamacpp"

    monkeypatch.setenv("CLASSEUR_LLM", "ollama")
    with pytest.raises(ValueError, match="mlx, llamacpp"):
        llm.engine_name()


def test_missing_llm_engine_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "llama_cpp", None)  # import impossible
    with pytest.raises(llm.LLMUnavailable, match="uv sync --extra models"):
        llm.load_chat.__wrapped__("llamacpp")


def test_fiches_and_folder_names_go_through_any_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        "fiche": json.dumps({"doc_type": "facture", "title": "Facture d'électricité", "date": "2025-03-14",
                             "entities": ["Électra Énergie"], "summary": "Une facture."}),
        "dossier": "VOYAGE À LISBONNE",
    }  # fmt: skip
    asked: list[int] = []

    def fake_chat(messages: list[dict[str, str]], max_tokens: int) -> str:
        asked.append(max_tokens)
        return answers["fiche" if messages[0]["role"] == "system" else "dossier"]

    monkeypatch.setattr(llm, "load_chat", lambda engine=None: fake_chat)
    bill = raw("scan.pdf", kind="pdf", text="Électra Énergie — facture du 14/03/2025, total 84,90 €")

    fiche = understand.llm()([bill])[0]
    trip = [record("billet.pdf", "billet", ("Air Azur", "Lisbonne Humberto Delgado"))]
    names = understand.llm_group_namer()([trip])

    assert (fiche["doc_type"], fiche["entities"]) == ("facture", ["Électra Énergie"])
    assert names == ["Voyage à Lisbonne"]
    assert len(asked) == 2


# --------------------------------------------------------------------------
# Windows : noms valides, fichiers texte en UTF-8
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stem", "expected"),
    [("CON", "CON_"), ("aux", "aux_"), ("COM1", "COM1_"), ("Console", "Console"), ("Facture: mars?", "Facture mars")],
)
def test_names_are_valid_on_windows(stem: str, expected: str) -> None:
    assert sanitize(stem) == expected


def test_paths_use_forward_slashes_on_every_system(sandbox: Path) -> None:
    from classeur.scan import scan

    records, _ = scan(sandbox, understand=understand.heuristic, backend_name="h")

    nested = [r.path for r in records if "/" in r.path]
    assert nested and not any("\\" in r.path for r in records)


def test_type_folder_never_creates_a_subfolder_by_accident() -> None:
    folder = type_folder(record("a.pdf", "facture/avoir"))
    assert "/" not in folder and "\\" not in folder


def _text_io_without_encoding(tree: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        keywords = {k.arg for k in node.keywords}
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in ("read_text", "write_text"):
            if "encoding" not in keywords:
                lines.append(node.lineno)
        elif isinstance(func, ast.Name) and func.id == "open":
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            binary = isinstance(mode, ast.Constant) and "b" in str(mode.value)
            if not binary and "encoding" not in keywords:
                lines.append(node.lineno)
    return lines


def test_text_files_are_always_opened_as_utf8() -> None:
    """Sous Windows, l'encodage par défaut est cp1252 : les accents du journal casseraient."""
    offenders = {
        path.name: lines
        for path in sorted(SRC.glob("*.py"))
        if (lines := _text_io_without_encoding(ast.parse(path.read_text(encoding="utf-8"))))
    }
    assert offenders == {}
