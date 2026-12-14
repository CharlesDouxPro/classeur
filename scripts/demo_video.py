"""Vidéos de démonstration de l'appli, filmées par Playwright dans un Chrome invisible.

Le script démarre l'appli lui-même (dossier d'appli temporaire, bac à sable fictif) :
il ne filme pas l'écran et ne touche à aucun vrai fichier.

    uv run --with playwright python scripts/demo_video.py --repeter   # vérifie chaque étape, captures
    uv run --with playwright python scripts/demo_video.py             # enregistre les vidéos

Sorties dans docs/videos/ (ou --sortie) : WebM de Playwright, puis MP4 (H.264) via ffmpeg.
Méthode du skill ECC « ui-demo » : découvrir, répéter, enregistrer ; curseur visible,
sous-titres, rythme lent.
"""

from __future__ import annotations

import argparse
import logging
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import Locator, Page, sync_playwright

from classeur.app import licence, server
from classeur.app.service import Service

logger = logging.getLogger("demo")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs" / "videos"
TYPING_DELAY_MS = 45
CURSOR_SVG = (
    '<svg width="26" height="26" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M5 3L19 12L12 13L9 20L5 3Z" fill="white" stroke="black" stroke-width="1.5" stroke-linejoin="round"/></svg>'
)


@dataclass(frozen=True)
class Format:
    name: str
    width: int
    height: int
    zoom: int  # zoom CSS : la vidéo garde la définition native (Playwright n'agrandit pas l'image)
    font_px: int


LANDSCAPE = Format("classeur-demo-paysage", 1280, 720, 1, 18)
VERTICAL = Format("classeur-demo-verticale", 1080, 1920, 2, 17)


class StepFailed(RuntimeError):
    """Un élément attendu n'est pas à l'écran : la vidéo serait fausse."""


# --------------------------------------------------------------------------
# Mise en scène : curseur, sous-titres, gestes lents
# --------------------------------------------------------------------------


class Director:
    def __init__(self, page: Page, fmt: Format, shots: Path | None) -> None:
        self.page = page
        self.fmt = fmt
        self.shots = shots
        self.shot_count = 0

    def stage(self) -> None:
        self.page.evaluate(
            """([svg, fontPx]) => {
                const cursor = document.createElement('div');
                cursor.id = 'demo-cursor';
                cursor.innerHTML = svg;
                Object.assign(cursor.style, {position: 'fixed', zIndex: 999999, pointerEvents: 'none',
                  left: '-40px', top: '-40px', transition: 'left .08s, top .08s',
                  filter: 'drop-shadow(1px 1px 2px rgba(0,0,0,.35))'});
                document.body.appendChild(cursor);
                // Sous zoom CSS, la position de la souris est en pixels d'écran : on la ramène à l'échelle de la page
                const zoom = parseFloat(document.documentElement.style.zoom) || 1;
                document.addEventListener('mousemove', (e) => {
                  cursor.style.left = e.clientX / zoom + 'px'; cursor.style.top = e.clientY / zoom + 'px'; });
                const bar = document.createElement('div');
                bar.id = 'demo-subtitle';
                Object.assign(bar.style, {position: 'fixed', left: '50%', bottom: '78px', transform: 'translateX(-50%)',
                  zIndex: 999998, maxWidth: '88%', padding: '10px 18px', borderRadius: '10px', textAlign: 'center',
                  background: 'rgba(20,20,20,.82)', color: 'white', fontWeight: 600, lineHeight: 1.35,
                  fontSize: fontPx + 'px', fontFamily: '-apple-system, "Segoe UI", sans-serif',
                  opacity: 0, transition: 'opacity .3s', pointerEvents: 'none'});
                document.body.appendChild(bar);
            }""",
            [CURSOR_SVG, self.fmt.font_px],
        )

    def say(self, text: str, hold_ms: int = 1800) -> None:
        self.page.evaluate(
            """(t) => { const b = document.getElementById('demo-subtitle');
                        b.textContent = t; b.style.opacity = t ? 1 : 0; }""",
            text,
        )
        self.page.wait_for_timeout(hold_ms)

    def require(self, selector: str, label: str) -> Locator:
        element = self.page.locator(selector).first
        try:
            element.wait_for(state="visible", timeout=15_000)
        except Exception as error:
            visible = self.page.evaluate(
                "() => [...document.querySelectorAll('button, input, summary')]"
                ".filter(e => e.offsetParent).map(e => e.tagName + ' ' + (e.textContent || e.placeholder).trim().slice(0, 40))"
            )
            raise StepFailed(f"« {label} » introuvable ({selector}). Visibles : {visible}") from error
        logger.info("OK : %s", label)
        return element

    def point(self, selector: str, label: str, pause_ms: int = 500) -> Locator:
        element = self.require(selector, label)
        element.scroll_into_view_if_needed()
        box = element.bounding_box()
        if box:
            self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=18)
        self.page.wait_for_timeout(pause_ms)
        return element

    def click(self, selector: str, label: str, after_ms: int = 1200) -> None:
        self.point(selector, label).click()
        self.page.wait_for_timeout(after_ms)

    def type(self, selector: str, text: str, label: str) -> None:
        element = self.point(selector, label)
        element.click()
        element.fill("")
        element.press_sequentially(text, delay=TYPING_DELAY_MS)
        self.page.wait_for_timeout(600)

    def scroll(self, top: int, hold_ms: int = 1600) -> None:
        self.page.evaluate("(y) => window.scrollTo({top: y, behavior: 'smooth'})", top)
        self.page.wait_for_timeout(hold_ms)

    def snap(self, name: str) -> None:
        if self.shots is None:
            return
        self.shot_count += 1
        self.page.screenshot(path=self.shots / f"{self.fmt.name}-{self.shot_count:02d}-{name}.png")


# --------------------------------------------------------------------------
# Les scénarios
# --------------------------------------------------------------------------


def full_tour(d: Director) -> None:
    """Paysage, environ 1 min 15 : le parcours complet, licence comprise."""
    d.say("classeur range un dossier par le sens des fichiers, sur ton ordinateur", 3200)
    d.say("Étape 1 · Un dossier en désordre (ici, des documents fictifs)", 1400)
    d.click("#demo", "Créer un bac de démonstration", 1800)
    d.snap("bac-pret")
    d.say("Étape 2 · Il lit chaque fichier : PDF, scans, Word, Excel, images", 1400)
    d.click("#analyse", "Analyser", 400)
    d.require("#result:not([hidden])", "Plan affiché")
    d.page.wait_for_timeout(800)
    d.say("Étape 3 · Le plan complet, avant de déplacer quoi que ce soit", 2000)
    d.snap("plan")
    for selector, label in (
        ("#summary", "Résumé du plan"),
        ("#tree details summary >> text=Finances", "Dossier Finances"),
        ("#tree .file >> nth=2", "Un fichier renommé"),
    ):
        d.point(selector, label, 900)
    d.say("Nouveaux noms : la date, le type, l'organisme. L'ancien nom reste visible.", 2600)
    d.scroll(420, 2200)
    d.scroll(900, 2200)
    d.snap("plan-suite")
    d.scroll(0, 1200)
    d.say("Voir le plan est gratuit. Appliquer demande une licence.", 1400)
    d.click("#apply", "Appliquer (verrouillé)", 1400)
    d.snap("licence")
    d.type("#licence-key", licence.DEMO_KEY, "Champ de la clé")
    d.click("#licence-submit", "Activer", 1800)
    d.say("Étape 4 · On applique. Un journal garde chaque déplacement.", 1400)
    d.click("#apply", "Appliquer", 1500)
    d.snap("confirmation")
    d.click("#confirm-form button[type=submit]", "Ranger", 2200)
    d.require("#message:not([hidden])", "Message de rangement")
    d.snap("range")
    d.say("Étape 5 · Un doute ? On annule, tout revient à sa place.", 1400)
    d.click("#undo", "Annuler le dernier rangement", 2400)
    d.snap("annule")
    d.say("Voir le plan : gratuit · Appliquer : achat unique · 100 % local", 3800)
    d.say("", 600)


def short_tour(d: Director) -> None:
    """Vertical, environ 30 s, pour les réseaux : licence déjà activée."""
    d.say("Ton dossier est en désordre ?", 1800)
    d.click("#demo", "Créer un bac de démonstration", 1200)
    d.say("classeur lit chaque fichier… sur ton ordinateur", 1000)
    d.click("#analyse", "Analyser", 300)
    d.require("#result:not([hidden])", "Plan affiché")
    d.say("Le plan, avant que rien ne bouge", 1600)
    d.snap("plan")
    d.scroll(380, 1800)
    d.scroll(760, 1800)
    d.scroll(0, 900)
    d.say("Tu valides : c'est rangé", 900)
    d.click("#apply", "Appliquer", 1100)
    d.click("#confirm-form button[type=submit]", "Ranger", 1800)
    d.snap("range")
    d.say("Un doute ? Annuler", 900)
    d.click("#undo", "Annuler le dernier rangement", 1800)
    d.say("100 % local · plan gratuit · achat unique", 3000)
    d.say("", 500)


# --------------------------------------------------------------------------
# Tournage
# --------------------------------------------------------------------------


def film(fmt: Format, scenario: Callable[[Director], None], out: Path, rehearse: bool, licensed: bool) -> Path | None:
    # Dans /tmp (et pas le dossier temporaire de macOS) : un chemin court et lisible à l'écran
    with tempfile.TemporaryDirectory(prefix="classeur-", dir="/tmp" if Path("/tmp").is_dir() else None) as tmp:
        app_dir = Path(tmp)
        service = Service(app_dir, vendor=licence.Vendor(), checkout_url="", models=False)  # comme l'appli installée
        if licensed:
            licence.activate(app_dir, licence.DEMO_KEY, licence.Vendor())
        local = server.start(service)
        try:
            return _record(fmt, scenario, local.url, out, rehearse, Path(tmp) / ".brut")
        finally:
            local.stop()


def _record(fmt: Format, scenario: Callable[[Director], None], url: str, out: Path, rehearse: bool, raw: Path) -> Path | None:
    size = {"width": fmt.width, "height": fmt.height}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        options = {
            "viewport": {"width": fmt.width, "height": fmt.height},
            "bypass_csp": True,  # pour injecter le curseur et les sous-titres
            "locale": "fr-FR",
            "color_scheme": "light",
        }
        if not rehearse:
            options["record_video_dir"] = str(raw)
            options["record_video_size"] = size
        context = browser.new_context(**options)
        page = context.new_page()
        page.goto(url)
        page.wait_for_selector("#analyse")
        page.evaluate("(z) => { document.documentElement.style.zoom = z; }", fmt.zoom)
        director = Director(page, fmt, out if rehearse else None)
        director.stage()
        page.mouse.move(fmt.width / 2, fmt.height / 2)
        try:
            scenario(director)
        finally:
            video = page.video
            context.close()
            browser.close()
        if rehearse or video is None:
            return None
        webm = out / f"{fmt.name}.webm"
        shutil.copyfile(video.path(), webm)
        return webm


def to_mp4(webm: Path) -> Path | None:
    if shutil.which("ffmpeg") is None:
        logger.warning("ffmpeg absent : seule la vidéo WebM est produite.")
        return None
    mp4 = webm.with_suffix(".mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), "-c:v", "libx264", "-preset", "slow",
         "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(mp4)],
        check=True,
    )  # fmt: skip
    return mp4


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repeter", action="store_true", help="Vérifie chaque étape et prend des captures, sans vidéo.")
    parser.add_argument("--sortie", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("fontTools").setLevel(logging.WARNING)  # génération des PDF fictifs
    args.sortie.mkdir(parents=True, exist_ok=True)
    try:
        for fmt, scenario, licensed in ((LANDSCAPE, full_tour, False), (VERTICAL, short_tour, True)):
            logger.info("== %s%s", fmt.name, " (répétition)" if args.repeter else "")
            webm = film(fmt, scenario, args.sortie, args.repeter, licensed)
            if webm:
                mp4 = to_mp4(webm)
                if mp4:
                    webm.unlink()  # le MP4 suffit : il se lit partout
                logger.info("Vidéo : %s", mp4 or webm)
    except StepFailed as error:
        logger.error("ÉCHEC : %s", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
