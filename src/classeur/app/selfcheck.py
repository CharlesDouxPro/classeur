"""« classeur-app --verifier rapport.json » : l'appli installée se vérifie elle-même, sans fenêtre.

release.yml le lance sur l'appli construite, avant d'en faire un paquet. Tout se passe dans un
dossier temporaire, jamais dans les fichiers de l'utilisateur ni dans son dossier d'appli :

- le bac de démonstration, plus des notes, est analysé comme dans l'appli : lecture (PDF,
  Office, OCR des images), cœur natif (parcours, empreintes, regroupement), plan proposé ;
- quelques fichiers sont lus dans des processus à part, comme dans une grosse analyse : dans
  l'appli empaquetée, cela demande multiprocessing.freeze_support ;
- le dossier est suivi par la vraie surveillance (watchfiles, module natif) : un fichier
  ajouté doit y apparaître.

Le rapport (JSON) dit ce qui a marché, ou ce qui a cassé ; le code de sortie vaut 0 si tout va bien.
"""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from classeur import __version__, scan
from classeur.app import licence
from classeur.app.service import Service

logger = logging.getLogger(__name__)

# Assez de fichiers pour que l'analyse lise en parallèle, là où la machine a assez de cœurs
EXTRA_NOTES = scan.PARALLEL_MIN_FILES
WORKERS = 2  # lecteurs lancés quoi qu'il arrive, même sur une machine à 2 cœurs
WATCH_TIMEOUT_SECONDS = 30
WATCH_POLL_SECONDS = 0.2
ARRIVING = "Notes en vrac/arrivée pendant la vérification.txt"
NOTE_THEMES = (
    "Rappeler le plombier pour le devis de la salle de bains, fuite sous l'évier",
    "Courses de la semaine : lait, farine, oeufs, pommes, café",
    "Projet Atlas : relire le compte rendu de réunion et préparer la démo client",
    "Voyage à Lisbonne : vérifier l'hôtel, le vol retour et l'assurance annulation",
)


def run(report: Path) -> int:
    """Vérifie l'appli, écrit *report* et rend le code de sortie (0 : tout va bien)."""
    started = time.monotonic()
    result: dict[str, Any] = {"version": __version__, "ok": False}
    work = Path(tempfile.mkdtemp(prefix="classeur-verification-"))
    try:
        result |= _check(work)
        result["ok"] = True
    except Exception as error:  # le rapport doit dire ce qui a cassé, quoi que ce soit
        logger.exception("La vérification de l'appli a échoué")
        result["error"] = f"{type(error).__name__}: {error}"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result["seconds"] = round(time.monotonic() - started, 2)
    try:
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        logger.exception("Rapport %s impossible à écrire", report)
        return 1
    return 0 if result["ok"] else 1


def _check(work: Path) -> dict[str, Any]:
    service = Service(
        work / "appli",
        vendor=licence.Vendor(),
        checkout_url="",
        background=False,
        real_folders=False,
        models=False,
        watch=True,  # la vraie surveillance, comme dans l'appli : c'est elle qu'on vérifie
    )
    try:
        root = Path(service.create_demo()["folder"])
        _add_notes(root)
        sample = sorted(root.rglob("*.txt"))[: WORKERS * 2]
        read = scan.read_with_workers(sample, WORKERS)
        job = service.start_analysis(str(root))["job"]
        if job["state"] != "done":
            raise RuntimeError(f"analyse : {job.get('error') or job['state']}")
        plan = job["result"]
        if plan["moves"] == 0:
            raise RuntimeError("analyse : aucun déplacement proposé")
        service.follow(str(root))
        return {
            "files": plan["files"],
            "moves": plan["moves"],
            "folders": plan["folders"],
            "read_in_workers": read,
            "workspace": _wait_until_watched(service, root),
        }
    finally:
        service.close()


def _add_notes(root: Path) -> None:
    notes = root / "Notes en vrac"
    notes.mkdir()
    for i in range(EXTRA_NOTES):
        theme = NOTE_THEMES[i % len(NOTE_THEMES)]
        (notes / f"note {i:03d}.txt").write_text(f"Note {i} : {theme}.\n", encoding="utf-8")


def _wait_until_watched(service: Service, root: Path) -> str:
    """« ready » une fois le dossier à jour et un fichier ajouté vu par la surveillance."""
    _wait_for(service, lambda workspace: workspace.get("state") == "ready", "première vérification")
    (root / ARRIVING).write_text("Ajoutée pour vérifier la surveillance.\n", encoding="utf-8")
    _wait_for(
        service,
        lambda workspace: any(change["path"] == ARRIVING for change in workspace.get("changes", [])),
        "fichier ajouté jamais vu",
    )
    return "ready"


def _wait_for(service: Service, done: Callable[[dict[str, Any]], bool], what: str) -> None:
    deadline = time.monotonic() + WATCH_TIMEOUT_SECONDS
    while True:
        workspace = service.status()["workspace"] or {}
        if done(workspace):
            return
        if workspace.get("state") == "error" or time.monotonic() > deadline:
            raise RuntimeError(f"surveillance du dossier ({what}) : {workspace.get('error') or workspace.get('state')}")
        time.sleep(WATCH_POLL_SECONDS)
