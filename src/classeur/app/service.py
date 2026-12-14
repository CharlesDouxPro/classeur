"""L'application sans interface : analyser un bac à sable, montrer le plan, l'appliquer, l'annuler.

server.py expose ces actions à la page web ; elles se testent sans fenêtre. Voir le
plan est gratuit, l'appliquer demande une licence (licence.py), annuler reste
toujours possible, même sans licence.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from classeur import pipeline
from classeur import plan as plan_mod
from classeur import sandbox as sandbox_mod
from classeur.app import licence as licence_mod
from classeur.organize import Placement
from classeur.safety import (
    UnsafePathError,
    require_app_sandbox,
    require_folder,
    require_sandbox,
)
from classeur.scan import Record
from classeur.scan import scan as scan_root

logger = logging.getLogger(__name__)

APP_DIR_ENV = "CLASSEUR_APP_DIR"
SANDBOX_ONLY_ENV = "CLASSEUR_SANDBOX_ONLY"  # "1" : l'appli ne range que des bacs à sable (démos, essais)
CHECKOUT_ENV = "CLASSEUR_CHECKOUT_URL"
CHECKOUT_URL = ""  # lien de paiement Polar (Produits → Lien de paiement), à remplir au lancement
DEMO_FOLDER = "bac-de-demonstration"
SANDBOX_ONLY = (
    "Ici, classeur ne range que des bacs à sable (des dossiers de test faits de copies). "
    "Clique sur « Créer un bac de démonstration » pour essayer."
)
LICENCE_NEEDED = "Appliquer le rangement demande une licence. Voir le plan reste gratuit."
# Une seule action à la fois : un double-clic ne doit jamais lancer deux rangements
BUSY = {"running": "Une analyse est en cours.", "applying": "Un rangement est en cours."}
APPLY_STOPPED = (
    "Le rangement s'est arrêté en route ({error}). Ce qui a déjà bougé se remet en place "
    "avec « Annuler le dernier rangement »."
)
UNDO_STOPPED = "L'annulation s'est arrêtée en route ({error}). Relance « Annuler le dernier rangement »."


class ServiceError(Exception):
    """Une action refusée, avec un message à montrer tel quel."""


@dataclass(frozen=True)
class Job:
    state: str = "idle"  # idle | running (analyse) | applying (rangement, annulation) | done | error
    phase: str = ""
    current: str = ""
    read: int = 0
    result: dict[str, Any] | None = None
    error: str | None = None


def app_dir() -> Path:
    """Le dossier de l'application (licence, bac de démonstration), selon le système."""
    forced = os.environ.get(APP_DIR_ENV, "").strip()
    if forced:
        return Path(forced).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "classeur"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "classeur"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "classeur"


class Service:
    def __init__(
        self,
        directory: Path,
        *,
        vendor: licence_mod.Vendor | None = None,
        checkout_url: str | None = None,
        background: bool = True,
        real_folders: bool | None = None,
        models: bool | None = None,
    ) -> None:
        self.directory = directory
        self._demo = directory / DEMO_FOLDER
        if real_folders is None:
            real_folders = os.environ.get(SANDBOX_ONLY_ENV, "").strip() != "1"
        self.real_folders = real_folders
        self.vendor = vendor or licence_mod.vendor_from_env()
        self.checkout_url = checkout_url if checkout_url is not None else os.environ.get(CHECKOUT_ENV, CHECKOUT_URL)
        self.models = pipeline.models_installed() if models is None else models
        self._background = background
        self._pick_folder: Callable[[], str | None] | None = None
        self._lock = threading.Lock()
        self._job = Job()
        self._root: Path | None = None

    # ----------------------------------------------------------------- état

    def set_folder_picker(self, pick: Callable[[], str | None]) -> None:
        """Le sélecteur de dossier natif de la fenêtre (absent dans le navigateur)."""
        self._pick_folder = pick

    def status(self) -> dict[str, Any]:
        with self._lock:
            job, root = self._job, self._root
        return {
            "job": asdict(job),
            "folder": str(root) if root else None,
            "licensed": licence_mod.current(self.directory) is not None,
            "selling": self.vendor.configured,
            "can_buy": bool(self.checkout_url),
            "can_browse": self._pick_folder is not None,
            "models": self.models,
            "real_folders": self.real_folders,
        }

    def revalidate_licence(self) -> None:
        """Au démarrage : retire une clé révoquée ou remboursée (hors ligne, rien ne change)."""
        licence_mod.revalidate(self.directory, self.vendor)

    # -------------------------------------------------------------- analyse

    def start_analysis(self, folder: str, use_models: bool = False) -> dict[str, Any]:
        root = self._folder(folder)
        if use_models and not self.models:
            raise ServiceError("Les modèles locaux ne sont pas installés : `uv sync --extra models`.")
        with self._lock:
            self._refuse_if_busy()
            self._job = Job(state="running", phase="Lecture des fichiers")
            self._root = root
        if not self._background:
            self._analyse(root, use_models)
            return self.status()
        try:
            threading.Thread(target=self._analyse, args=(root, use_models), daemon=True).start()
        except RuntimeError as error:
            self._set_job(Job(state="error", error="Impossible de lancer l'analyse. Relance l'application."))
            raise ServiceError("Impossible de lancer l'analyse. Relance l'application.") from error
        return self.status()

    def _analyse(self, root: Path, use_models: bool) -> None:
        # Quoi qu'il arrive, l'analyse finit dans un état terminal : l'appli ne reste jamais bloquée
        outcome: dict[str, Any] = {"state": "error", "error": "L'analyse s'est arrêtée."}
        try:
            result = self._run_pipeline(root, use_models)
            outcome = {"state": "done", "phase": "Plan prêt", "current": "", "result": result}
        except Exception as error:  # montré dans la fenêtre ; le détail part dans le journal
            logger.exception("Analyse de %s échouée", root)
            outcome = {"state": "error", "error": f"L'analyse a échoué : {error}"}
        finally:
            self._update(**outcome)

    def _run_pipeline(self, root: Path, use_models: bool) -> dict[str, Any]:
        runner, backend = pipeline.fiche_runner("llm" if use_models else "heuristic")

        def understand_with_phase(records: list[Record]) -> list[dict[str, Any]]:
            self._update(phase="Fiches : type, date, organismes", current="")
            return runner(records)

        records, ignored = scan_root(root, understand=understand_with_phase, backend_name=backend, progress=self._reading)
        self._update(phase="Regroupement et nommage", current="")
        placements, the_plan = pipeline.propose(
            root,
            records,
            embedder="st" if use_models else "tfidf",
            noms="llm" if use_models else "heuristic",
        )
        the_plan.save(root)
        return plan_tree(root, records, placements, ignored)

    def _reading(self, relative: str) -> None:
        with self._lock:
            self._job = replace(self._job, current=relative, read=self._job.read + 1)

    def _update(self, **changes: Any) -> None:
        with self._lock:
            self._job = replace(self._job, **changes)

    def _set_job(self, job: Job) -> None:
        with self._lock:
            self._job = job

    def _refuse_if_busy(self) -> None:
        """À appeler sous le verrou."""
        if self._job.state in BUSY:
            raise ServiceError(BUSY[self._job.state])

    def _claim(self, phase: str, root: Path | None = None) -> Job:
        """Réserve l'appli pour un rangement ; *root* exige un plan prêt pour ce dossier. Rend l'état d'avant."""
        with self._lock:
            self._refuse_if_busy()
            if root is not None and not (self._job.state == "done" and self._root == root):
                raise ServiceError("Analyse ce dossier avant d'appliquer un rangement.")
            previous = self._job
            self._job = replace(previous, state="applying", phase=phase)
        return previous

    # ------------------------------------------------- appliquer, annuler

    def apply(self, folder: str) -> dict[str, Any]:
        root = self._folder(folder)
        if licence_mod.current(self.directory) is None:
            raise ServiceError(LICENCE_NEEDED)
        previous = self._claim("Rangement en cours", root)
        after = previous  # refus avant tout déplacement : le plan reste affiché
        try:
            the_plan = _load_plan(root)
            after = Job(state="error", error=APPLY_STOPPED.format(error="arrêt inattendu"))
            report = plan_mod.apply(root, the_plan, real_folder=self.real_folders, demo=self._demo)
            after = Job()  # le plan est consommé : une nouvelle analyse repart de zéro
        except (OSError, ValueError) as error:
            logger.exception("Rangement de %s interrompu", root)
            after = Job(state="error", error=APPLY_STOPPED.format(error=error))
            raise ServiceError(after.error) from error
        finally:
            self._set_job(after)
        return {"moved": report.moved, "skipped": report.skipped}

    def undo(self, folder: str) -> dict[str, Any]:
        root = self._folder(folder)
        after = self._claim("Annulation en cours")
        try:
            restored, journal = plan_mod.undo(root, real_folder=self.real_folders, demo=self._demo)
            if journal is None:
                raise ServiceError("Rien à annuler dans ce dossier.")
            after = Job()
        except (OSError, ValueError) as error:
            logger.exception("Annulation dans %s interrompue", root)
            after = Job(state="error", error=UNDO_STOPPED.format(error=error))
            raise ServiceError(after.error) from error
        finally:
            self._set_job(after)
        return {"restored": restored}

    # -------------------------------------------------- licence et achat

    def activate(self, key: str) -> dict[str, Any]:
        try:
            licence_mod.activate(self.directory, key, self.vendor)
        except licence_mod.LicenceError as error:
            raise ServiceError(str(error)) from error
        return self.status()

    def buy(self) -> dict[str, Any]:
        if not self.checkout_url:
            raise ServiceError("La vente n'est pas encore ouverte.")
        webbrowser.open(self.checkout_url)
        return {"opened": True}

    # ---------------------------------------------------------- dossiers

    def create_demo(self) -> dict[str, Any]:
        try:
            root = sandbox_mod.create(self._demo, force=True)
        except UnsafePathError as error:
            raise ServiceError(str(error)) from error
        count = sum(1 for p in root.rglob("*") if p.is_file() and p.name != ".classeur-sandbox")
        return {"folder": str(root), "files": count}

    def browse(self) -> dict[str, Any]:
        if self._pick_folder is None:
            raise ServiceError("Pas de sélecteur de dossier ici : colle le chemin du dossier.")
        return {"folder": self._pick_folder()}

    def _folder(self, folder: str) -> Path:
        folder = (folder or "").strip()
        if not folder:
            raise ServiceError("Choisis d'abord un dossier.")
        path = Path(folder).expanduser()
        if not path.is_dir():
            raise ServiceError(f"Ce dossier n'existe pas : {path}")
        if path.resolve() == self._demo.resolve():
            try:
                return require_app_sandbox(path, self._demo)
            except UnsafePathError as error:
                raise ServiceError(str(error)) from error
        if self.real_folders:
            try:
                return require_folder(path)
            except UnsafePathError as error:
                raise ServiceError(str(error)) from error
        try:
            return require_sandbox(path)
        except UnsafePathError as error:
            raise ServiceError(SANDBOX_ONLY) from error


def _load_plan(root: Path) -> plan_mod.Plan:
    try:
        return plan_mod.Plan.load(root)
    except FileNotFoundError as error:
        raise ServiceError("Le plan a disparu. Relance l'analyse.") from error
    except (ValueError, KeyError, TypeError) as error:
        raise ServiceError("Le plan enregistré est abîmé. Relance l'analyse.") from error


# --------------------------------------------------------------------------
# L'arbre du plan, pour l'affichage
# --------------------------------------------------------------------------


def plan_tree(root: Path, records: list[Record], placements: list[Placement], ignored: list[Path]) -> dict[str, Any]:
    """Le rangement proposé, dossier par dossier : nouveaux noms et anciens chemins."""
    entries = [
        (placement.folder, {"name": placement.name, "was": record.path, "moved": _target(placement) != record.path})
        for record, placement in zip(records, placements, strict=True)
    ]
    tree = _node("", entries)
    return {
        "root": root.name,
        "tree": tree,
        "files": len(entries),
        "moves": sum(1 for _, entry in entries if entry["moved"]),
        "folders": len(tree["folders"]),
        "left_in_place": sorted(path.relative_to(root).as_posix() for path in ignored),
    }


def _target(placement: Placement) -> str:
    return f"{placement.folder}/{placement.name}" if placement.folder else placement.name


def _node(prefix: str, entries: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    files = sorted((entry for folder, entry in entries if folder == prefix), key=lambda e: e["name"].lower())
    children = sorted({_child(prefix, folder) for folder, _ in entries if _is_below(prefix, folder)}, key=str.lower)
    return {
        "name": prefix.rsplit("/", 1)[-1],
        "files": files,
        "folders": [_node(child, entries) for child in children],
    }


def _is_below(prefix: str, folder: str) -> bool:
    return folder != prefix and (not prefix or folder.startswith(prefix + "/"))


def _child(prefix: str, folder: str) -> str:
    rest = folder[len(prefix) + 1 :] if prefix else folder
    first = rest.split("/", 1)[0]
    return f"{prefix}/{first}" if prefix else first
