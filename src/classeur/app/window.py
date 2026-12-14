"""`classeur-app` : la fenêtre de l'application, ou le navigateur avec `--navigateur`.

La fenêtre est une vue web native (WebKit sur Mac, WebView2 sur Windows, GTK ou Qt
sur Linux) via pywebview, qui affiche la page du serveur local. Sans pywebview, ou
si la vue web manque, la page s'ouvre dans le navigateur par défaut.
"""

from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

from classeur.app import server as server_mod
from classeur.app.service import Service, app_dir

logger = logging.getLogger("classeur")

WINDOW_TITLE = "classeur"
LOG_FILE = "classeur.log"
WINDOW_SIZE = (1120, 800)
MIN_WINDOW_SIZE = (860, 600)


# L'appli ne télécharge rien en douce : les modèles locaux s'installent à part, puis restent hors ligne
OFFLINE_ENV = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}


def main(argv: list[str] | None = None) -> None:
    args = _parse(argv)
    for name, value in OFFLINE_ENV.items():
        os.environ.setdefault(name, value)
    if args.verifier:
        sys.exit(_self_check(Path(args.verifier)))
    _setup_logging()
    service = Service(app_dir())
    threading.Thread(target=service.revalidate_licence, name="classeur-licence", daemon=True).start()
    threading.Thread(target=service.start_workspace, name="classeur-espace-reprise", daemon=True).start()
    local = server_mod.start(service, port=args.port)
    try:
        if args.navigateur or not _run_in_window(service, local.url):
            _run_in_browser(local.url, open_it=not args.sans_ouvrir)
    finally:
        local.stop()
        service.close()


def _setup_logging() -> None:
    """Dans le terminal ; dans l'appli installée (sans terminal), dans un fichier à joindre au support."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if getattr(sys, "frozen", False):
        app_dir().mkdir(parents=True, exist_ok=True)
        handlers = [logging.FileHandler(app_dir() / LOG_FILE, mode="w", encoding="utf-8")]
    # force : une bibliothèque a pu poser ses propres gestionnaires avant nous (vu dans l'appli empaquetée)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s", handlers=handlers, force=True
    )


def _self_check(report: Path) -> int:
    """Sans fenêtre ni dossier d'appli : le journal va à côté du rapport (la CI garde les deux)."""
    from classeur.app import selfcheck

    handler = logging.FileHandler(report.with_suffix(".log"), mode="w", encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s", handlers=[handler], force=True
    )
    return selfcheck.run(report)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="classeur-app", description="Range tes fichiers par sens, en local.")
    parser.add_argument("--navigateur", action="store_true", help="Ouvre la page dans le navigateur au lieu d'une fenêtre.")
    parser.add_argument("--sans-ouvrir", action="store_true", help="Avec --navigateur : affiche l'adresse sans l'ouvrir.")
    parser.add_argument("--port", type=int, default=0, help="Port local (0 : un port libre).")
    parser.add_argument(
        "--verifier", metavar="RAPPORT", help="Vérifie l'appli sans fenêtre, écrit RAPPORT (JSON) et quitte (CI)."
    )
    return parser.parse_args(argv)


def _run_in_window(service: Service, url: str) -> bool:
    """Ouvre la fenêtre et attend sa fermeture ; faux si aucune vue web n'est disponible."""
    if importlib.util.find_spec("webview") is None:
        logger.info("pywebview absent (`uv sync --extra app`) : ouverture dans le navigateur.")
        return False
    import webview

    window = webview.create_window(
        WINDOW_TITLE, url, width=WINDOW_SIZE[0], height=WINDOW_SIZE[1], min_size=MIN_WINDOW_SIZE
    )

    def pick_folder() -> str | None:
        chosen = window.create_file_dialog(webview.FileDialog.FOLDER)
        return str(chosen[0]) if chosen else None

    service.set_folder_picker(pick_folder)
    try:
        webview.start()
    except webview.errors.WebViewException as error:
        logger.warning("Vue web indisponible (%s) : ouverture dans le navigateur.", error)
        return False
    return True


def _run_in_browser(url: str, open_it: bool) -> None:
    logger.info("classeur tourne sur %s (Ctrl+C pour quitter)", url)
    if open_it:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        logger.info("Arrêt.")


if __name__ == "__main__":
    main()
