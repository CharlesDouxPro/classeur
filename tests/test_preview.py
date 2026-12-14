"""L'aperçu d'un fichier du plan : net avec la licence, flouté sans, et « Ouvrir » réservé aux documents."""

from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from classeur import preview as preview_mod
from classeur.app import licence, server
from classeur.app.service import Service, ServiceError

from .test_app import _all_files, _request


def _image(data_url: str) -> Image.Image:
    prefix = "data:image/jpeg;base64,"
    assert data_url.startswith(prefix)
    return Image.open(io.BytesIO(base64.b64decode(data_url[len(prefix) :])))


# --------------------------------------------------------------------------
# Le module, sans service
# --------------------------------------------------------------------------


def test_a_pdf_shows_its_first_page(sandbox: Path) -> None:
    shown = preview_mod.make(sandbox / "facture.pdf", "pdf", "", locked=False)

    picture = _image(shown.image)
    assert max(picture.size) <= preview_mod.PREVIEW_PX
    assert max(picture.size) > preview_mod.LOCKED_PX
    assert shown.locked is False


def test_without_a_licence_the_picture_is_small_and_blurred(sandbox: Path) -> None:
    sharp = _image(preview_mod.make(sandbox / "IMG_2041.jpg", "image", "", locked=False).image)
    blurred = _image(preview_mod.make(sandbox / "IMG_2041.jpg", "image", "", locked=True).image)

    assert max(blurred.size) <= preview_mod.LOCKED_PX
    small_sharp = sharp.resize(blurred.size)
    assert _detail(blurred) < _detail(small_sharp)


def _detail(picture: Image.Image) -> float:
    """Différence moyenne entre pixels voisins : plus c'est flou, plus c'est petit."""
    grey = list(picture.convert("L").tobytes())
    width = picture.size[0]
    diffs = [abs(grey[i] - grey[i + 1]) for i in range(len(grey) - 1) if (i + 1) % width]
    return sum(diffs) / len(diffs)


def test_a_text_shows_its_beginning() -> None:
    text = "Compte rendu de réunion\nPrésents : Alice, Bruno\nBudget validé : 12 000 €"

    shown = preview_mod.make(Path("notes.md"), "text", text, locked=False)

    assert shown.image is None
    assert shown.lines[:3] == ("Compte rendu de réunion", "Présents : Alice, Bruno", "Budget validé : 12 000 €")


def test_without_a_licence_only_the_first_line_of_a_text_is_readable() -> None:
    text = "Compte rendu de réunion\nPrésents : Alice, Bruno\nBudget validé : 12 000 €"

    shown = preview_mod.make(Path("notes.md"), "text", text, locked=True)

    assert shown.lines[0] == "Compte rendu de réunion"
    for clear, hidden in zip(text.splitlines()[1:], shown.lines[1:], strict=True):
        assert hidden != clear
        assert [len(word) for word in hidden.split(" ")] == [len(word) for word in clear.split(" ")]
        assert "Alice" not in hidden and "12" not in hidden


def test_a_huge_image_is_not_decoded(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preview_mod, "MAX_SOURCE_PIXELS", 1000)

    shown = preview_mod.make(sandbox / "IMG_2041.jpg", "image", "", locked=False)

    assert shown.image is None and "grande" in shown.note


def test_an_unreadable_file_says_so_instead_of_failing(tmp_path: Path) -> None:
    broken = tmp_path / "abime.pdf"
    broken.write_bytes(b"%PDF-1.4 pas vraiment")

    shown = preview_mod.make(broken, "pdf", "", locked=False)

    assert shown.image is None and shown.note


@pytest.mark.parametrize(
    ("name", "mismatch", "allowed"),
    [
        ("facture.pdf", False, True),
        ("photo.HEIC", False, True),
        ("tableau.xlsx", False, True),
        ("notes.md", False, True),
        ("installer.sh", False, False),
        ("app.exe", False, False),
        ("macro.docm", False, False),
        ("raccourci.webloc", False, False),
        ("sans extension", False, False),
        ("faux.pdf", True, False),  # un exécutable déguisé en PDF
    ],
)
def test_only_documents_and_images_can_be_opened(name: str, mismatch: bool, allowed: bool) -> None:
    assert preview_mod.can_open(Path(name), ext_mismatch=mismatch) is allowed


# --------------------------------------------------------------------------
# Le service
# --------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False)


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(preview_mod, "_launch", lambda argv: calls.append(argv))
    if sys.platform == "win32":  # « ouvrir » y passe par os.startfile, pas par une commande
        monkeypatch.setattr(preview_mod.os, "startfile", lambda path: calls.append(["startfile", str(path)]))
    return calls


def _id(service: Service, sandbox: Path, was: str) -> int:
    result = service.start_analysis(str(sandbox))["job"]["result"]
    return next(f["id"] for f in _all_files(result["tree"]) if f["was"] == was)


def test_preview_is_blurred_until_the_licence_is_active(service: Service, sandbox: Path) -> None:
    invoice = _id(service, sandbox, "facture.pdf")

    locked = service.preview(invoice)
    service.activate(licence.DEMO_KEY)
    sharp = service.preview(invoice)

    assert locked["locked"] is True and sharp["locked"] is False
    assert max(_image(locked["image"]).size) <= preview_mod.LOCKED_PX
    assert sharp["was"] == "facture.pdf" and sharp["can_open"] is True


@pytest.mark.parametrize("bad", [999, -1, True, "0", None])
def test_preview_refuses_unknown_files(service: Service, sandbox: Path, bad: Any) -> None:
    service.start_analysis(str(sandbox))
    with pytest.raises(ServiceError):
        service.preview(bad)


def test_preview_waits_for_an_analysis(service: Service) -> None:
    with pytest.raises(ServiceError, match="Analyse"):
        service.preview(0)


def test_a_file_swapped_for_a_link_outside_is_refused(service: Service, sandbox: Path, tmp_path: Path) -> None:
    invoice = _id(service, sandbox, "facture.pdf")
    secret = tmp_path / "ailleurs.pdf"
    secret.write_bytes((sandbox / "facture.pdf").read_bytes())
    (sandbox / "facture.pdf").unlink()
    (sandbox / "facture.pdf").symlink_to(secret)

    with pytest.raises(ServiceError, match="refusé"):
        service.preview(invoice)


def test_open_and_reveal_use_the_system_on_files_of_the_plan(
    service: Service, sandbox: Path, launched: list[list[str]]
) -> None:
    invoice = _id(service, sandbox, "facture.pdf")

    service.open_file(invoice)
    service.reveal(invoice)

    opened, revealed = launched
    assert str(sandbox / "facture.pdf") in " ".join(opened)
    # Linux n'a pas de « montrer dans le dossier » commun à tous les bureaux : on ouvre le dossier
    shown = sandbox if sys.platform.startswith("linux") else sandbox / "facture.pdf"
    assert str(shown) in " ".join(revealed)


def test_a_file_turned_into_a_script_is_never_opened(service: Service, sandbox: Path, launched: list[list[str]]) -> None:
    page = _id(service, sandbox, "confirmation.txt")
    script = sandbox / "confirmation.command"
    (sandbox / "confirmation.txt").rename(script)  # remplacé entre-temps : le nom du plan ne suffit pas
    (sandbox / "confirmation.txt").symlink_to(script)

    with pytest.raises(ServiceError, match="Montrer"):
        service.open_file(page)
    assert launched == []


def test_preview_goes_through_the_local_api(service: Service, sandbox: Path) -> None:
    invoice = _id(service, sandbox, "facture.pdf")
    local = server.start(service)
    try:
        status, _, raw = _request(
            local, "POST", "/api/preview", json.dumps({"fichier": invoice}).encode(), token=local.token
        )
        assert status == 200 and json.loads(raw)["data"]["locked"] is True
    finally:
        local.stop()
