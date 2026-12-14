"""OCR local : Apple Vision sur Mac, RapidOCR partout ailleurs.

Sert aux PDF scannés (sans couche texte) et aux images.

- Apple Vision (macOS, via pyobjc) : gratuit, rapide, déjà installé avec le système,
  le meilleur en français.
- RapidOCR (Windows, Linux, et Mac sur demande) : modèles PP-OCRv6 multilingues
  (français compris) livrés dans le paquet, exécutés par ONNX Runtime sur le
  processeur. Rien à télécharger au premier lancement.

`CLASSEUR_OCR=vision|rapidocr|none` force un moteur. Sans moteur, `available()` est
faux et l'extraction marque simplement le fichier comme non lu.
"""

from __future__ import annotations

import importlib.util
import io
import logging
import os
from functools import cache
from typing import Any

from PIL import Image

ENGINES = ("vision", "rapidocr", "none")
ENGINE_ENV = "CLASSEUR_OCR"
LINE_PRECISION = 2  # deux lignes dont le haut diffère de moins de 1 % de la hauteur : même ligne


class OCRError(RuntimeError):
    pass


def engine_name() -> str:
    """Le moteur forcé par `CLASSEUR_OCR`, sinon le meilleur installé."""
    forced = os.environ.get(ENGINE_ENV, "").strip().lower()
    if forced:
        if forced not in ENGINES:
            raise ValueError(f"{ENGINE_ENV}={forced!r} : moteur inconnu (choix : {', '.join(ENGINES)}).")
        return forced
    if _vision_available():
        return "vision"
    if _rapidocr_available():
        return "rapidocr"
    return "none"


def available() -> bool:
    return engine_name() != "none"


def ocr_image(image: Image.Image, languages: tuple[str, ...] = ("fr-FR", "en-US")) -> str:
    """Le texte de *image*, ligne par ligne, de haut en bas."""
    engine = engine_name()
    if engine == "vision":
        return _vision_ocr(image, languages)
    if engine == "rapidocr":
        return _rapidocr_ocr(image)
    raise OCRError(
        "Aucun OCR local : Apple Vision (macOS) ou RapidOCR (`uv sync` l'installe hors Mac)."
    )


def _in_reading_order(lines: list[tuple[float, float, str]]) -> str:
    """(haut, gauche, texte), coordonnées normalisées : de haut en bas, puis de gauche à droite."""
    ordered = sorted((round(top, LINE_PRECISION), left, text) for top, left, text in lines)
    return "\n".join(text for _, _, text in ordered)


# --------------------------------------------------------------------------
# Apple Vision
# --------------------------------------------------------------------------


@cache
def _vision_available() -> bool:
    try:
        import Vision  # noqa: F401
        from Foundation import NSData  # noqa: F401
    except ImportError:
        return False
    return True


def _vision_ocr(image: Image.Image, languages: tuple[str, ...]) -> str:
    if not _vision_available():
        raise OCRError("Apple Vision indisponible (macOS requis).")
    import objc
    import Vision
    from Foundation import NSData

    # TIFF non compressé : les mêmes pixels qu'un PNG (même texte lu), sans la compression, qui
    # coûtait plus que Vision lui-même sur une photo de 12 Mpx (200 ms contre 40 ms ici).
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="TIFF")
    raw = buffer.getvalue()

    with objc.autorelease_pool():
        data = NSData.dataWithBytes_length_(raw, len(raw))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setRecognitionLanguages_(list(languages))
        request.setUsesLanguageCorrection_(True)
        success, error = handler.performRequests_error_([request], None)
        if not success:
            raise OCRError(str(error))
        lines = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if not candidates:
                continue
            box = observation.boundingBox()  # normalisé, origine en bas à gauche
            top = 1 - (box.origin.y + box.size.height)
            lines.append((top, box.origin.x, str(candidates[0].string())))
    return _in_reading_order(lines)


# --------------------------------------------------------------------------
# RapidOCR (ONNX Runtime)
# --------------------------------------------------------------------------


@cache
def _rapidocr_available() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("rapidocr", "onnxruntime"))


@cache
def _rapidocr_engine() -> Any:
    if not _rapidocr_available():
        raise OCRError("RapidOCR indisponible : `uv sync` l'installe hors Mac.")
    logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    from rapidocr import RapidOCR

    return RapidOCR(params={"Global.log_level": "warning"})


def _rapidocr_ocr(image: Image.Image) -> str:
    import numpy as np

    rgb = image.convert("RGB")
    result = _rapidocr_engine()(np.array(rgb))
    if result.boxes is None or result.txts is None:
        return ""  # aucun texte trouvé
    width, height = rgb.size
    lines = [
        (min(y for _, y in box) / height, min(x for x, _ in box) / width, str(text))
        for box, text in zip(result.boxes, result.txts, strict=True)
    ]
    return _in_reading_order(lines)
