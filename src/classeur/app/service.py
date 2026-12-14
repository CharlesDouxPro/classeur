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
from contextlib import AbstractContextManager, nullcontext
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from classeur import agent as agent_mod
from classeur import draft as draft_mod
from classeur import pipeline
from classeur import plan as plan_mod
from classeur import preview as preview_mod
from classeur import sandbox as sandbox_mod
from classeur.app import licence as licence_mod
from classeur.app import settings as settings_mod
from classeur.app.agent_desk import STALE as AGENT_STALE
from classeur.app.agent_desk import AgentDesk, AgentDeskError
from classeur.app.live import LiveWorkspace
from classeur.safety import (
    UnsafePathError,
    ensure_inside,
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
# Les seules adresses que la page peut faire ouvrir dans le navigateur
LINKS = {
    "code": "https://github.com/CharlesDouxPro/classeur",
    "agent": "https://getclasseur.com/agent",
}
SANDBOX_ONLY = (
    "Ici, classeur ne range que des bacs à sable (des dossiers de test faits de copies). "
    "Clique sur « Créer un bac de démonstration » pour essayer."
)
LICENCE_NEEDED = "Appliquer le rangement demande une licence. Voir le plan reste gratuit."
RENAME_NEEDS_LICENCE = "Renommer demande une licence. Déplacer et regrouper restent gratuits."
NO_PLAN = "Analyse d'abord un dossier : les retouches portent sur son plan."
MAX_HISTORY = 50  # retouches qu'on peut annuler une à une
UNKNOWN_FILE = "Fichier introuvable dans le plan : relance l'analyse."
NOT_OPENED = "Par sécurité, classeur n'ouvre que les documents et les images. Utilise « {reveal} »."
AGENT_NEEDS_LICENCE = "L'agent classeur vient avec la licence. Voir et retoucher le plan restent gratuits."
# Une seule action à la fois : un double-clic ne doit jamais lancer deux rangements
BUSY = {"running": "Une analyse est en cours.", "applying": "Un rangement est en cours."}
APPLY_STOPPED = (
    "Le rangement s'est arrêté en route ({error}). Ce qui a déjà bougé se remet en place "
    "avec « Annuler le dernier rangement »."
)
NOT_FOLLOWING = "Suis d'abord un dossier : « Suivre ce dossier »."
NOTHING_TO_ADD = "Rien à faire entrer : ce dossier ne contient aucun fichier que classeur sait ranger."
RECOVERED = (
    "Le dernier rangement de « {name} » s'était arrêté en route (appli fermée ou ordinateur éteint) : "
    "classeur a tout remis comme avant ({count} fichier(s))."
)
RECOVERY_FAILED = (
    "Le dernier rangement de « {name} » s'était arrêté en route, et classeur n'a pas pu tout remettre "
    "en place ({error}). Analyse ce dossier puis clique sur « Annuler le dernier rangement »."
)
UNDO_STOPPED = "L'annulation s'est arrêtée en route ({error}). Relance « Annuler le dernier rangement »."
LEFT_BEHIND = (
    "{count} fichier(s) n'ont pas pu revenir et restent où ils sont : {files}. "
    "Libère leur place, puis relance « Annuler le dernier rangement »."
)
MAX_NAMED = 5  # fichiers nommés dans un message ; les autres sont comptés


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


@dataclass(frozen=True)
class Editing:
    """Le plan retouchable du dossier analysé : brouillon, plan proposé, historique, fichiers lus."""

    root: Path
    draft: draft_mod.Draft
    original: draft_mod.Draft
    history: tuple[draft_mod.Draft, ...]
    records: tuple[Record, ...]
    ignored: tuple[str, ...]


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
        agent: AgentDesk | None = None,
        watch: bool | None = None,
    ) -> None:
        """*watch* : surveiller le dossier suivi (watchfiles) ; par défaut comme *background*."""
        self.directory = directory
        self._demo = directory / DEMO_FOLDER
        if real_folders is None:
            real_folders = os.environ.get(SANDBOX_ONLY_ENV, "").strip() != "1"
        self.real_folders = real_folders
        self.vendor = vendor or licence_mod.vendor_from_env()
        self.checkout_url = checkout_url if checkout_url is not None else os.environ.get(CHECKOUT_ENV, CHECKOUT_URL)
        self.models = pipeline.models_installed() if models is None else models
        self._background = background
        self._watching = background if watch is None else watch
        self._pick_folder: Callable[[], str | None] | None = None
        self._lock = threading.Lock()
        self._job = Job()
        self._root: Path | None = None
        self._editing: Editing | None = None
        self._agent = agent or AgentDesk(directory, background=background)
        self._live: LiveWorkspace | None = None
        self._following = threading.Lock()  # suivre, ne plus suivre : une demande à la fois
        self._notice: str | None = None  # à dire une fois dans la fenêtre (rangement repris au lancement)

    # ----------------------------------------------------------------- état

    def set_folder_picker(self, pick: Callable[[], str | None]) -> None:
        """Le sélecteur de dossier natif de la fenêtre (absent dans le navigateur)."""
        self._pick_folder = pick

    def status(self) -> dict[str, Any]:
        with self._lock:
            job, root, editing = self._job, self._root, self._editing
        live = self._live  # lu une fois : « Ne plus suivre » peut passer entre-temps sur un autre fil
        licence = licence_mod.current(self.directory)
        return {
            "job": asdict(job),
            "agent": self._agent.status(editing.draft if editing else None),
            "folder": str(root) if root else None,
            "licensed": licence is not None,
            "licence_since": licence.activated_at[:10] if licence else None,
            "selling": self.vendor.configured,
            "can_buy": bool(self.checkout_url),
            "can_browse": self._pick_folder is not None,
            "models": self.models,
            "real_folders": self.real_folders,
            "workspace": live.status() if live else None,
            "notice": self._notice,
        }

    def revalidate_licence(self) -> None:
        """Au démarrage, au plus une fois par mois : retire une clé révoquée ou remboursée."""
        licence_mod.revalidate(self.directory, self.vendor)

    # -------------------------------------------------------------- analyse

    def start_analysis(self, folder: str, use_models: bool = False) -> dict[str, Any]:
        root = self._folder(folder)
        if use_models and not self.models:
            raise ServiceError("Les modèles locaux ne sont pas installés : `uv sync --extra models`.")
        return self._launch(root, "Lecture des fichiers", lambda: self._run_pipeline(root, use_models))

    def start_import(self, folder: str) -> dict[str, Any]:
        """« Ajouter un dossier… » : prépare l'entrée de ses fichiers dans le classeur suivi.

        Rien ne bouge : le plan s'affiche et se retouche comme après une analyse ; « Appliquer »
        (avec la licence) fait entrer les fichiers, et « Annuler le dernier rangement » les remet.
        """
        live = self._live
        if live is None:
            raise ServiceError(NOT_FOLLOWING)
        root = self._folder(str(live.root))
        source = self._folder(folder)
        try:
            plan_mod.check_arrivals_folder(source, root)
        except (OSError, ValueError) as error:
            raise ServiceError(str(error)) from error
        return self._launch(root, "Lecture de ton classeur", lambda: self._run_import(root, source))

    def _launch(self, root: Path, phase: str, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Lance *work* (analyse, arrivants) en tâche de fond ; son résultat devient le plan affiché."""
        with self._lock:
            self._refuse_if_busy()
            self._job = Job(state="running", phase=phase)
            self._root = root
            self._editing = None
        if not self._background:
            self._finish(root, work)
            return self.status()
        try:
            threading.Thread(target=self._finish, args=(root, work), daemon=True).start()
        except RuntimeError as error:
            self._set_job(Job(state="error", error="Impossible de lancer l'analyse. Relance l'application."))
            raise ServiceError("Impossible de lancer l'analyse. Relance l'application.") from error
        return self.status()

    def _finish(self, root: Path, work: Callable[[], dict[str, Any]]) -> None:
        # Quoi qu'il arrive, l'analyse finit dans un état terminal : l'appli ne reste jamais bloquée
        outcome: dict[str, Any] = {"state": "error", "error": "L'analyse s'est arrêtée."}
        try:
            result = work()
            outcome = {"state": "done", "phase": "Plan prêt", "current": "", "result": result}
        except ServiceError as refused:
            outcome = {"state": "error", "error": str(refused)}
        except Exception as error:  # montré dans la fenêtre ; le détail part dans le journal
            logger.exception("Analyse de %s échouée", root)
            outcome = {"state": "error", "error": f"L'analyse a échoué : {error}"}
        finally:
            self._update(**outcome)

    def _run_pipeline(self, root: Path, use_models: bool) -> dict[str, Any]:
        runner, backend = pipeline.fiche_runner("llm" if use_models else "heuristic")
        understand = self._with_phase(runner)
        records, ignored = scan_root(root, understand=understand, backend_name=backend, progress=self._reading)
        self._update(phase="Regroupement et nommage", current="")
        placements, the_plan = pipeline.propose(
            root,
            records,
            embedder="st" if use_models else "tfidf",
            noms="llm" if use_models else "heuristic",
        )
        the_plan.save(root)
        draft = draft_mod.from_analysis(root, records, placements)
        left = tuple(sorted(path.relative_to(root).as_posix() for path in ignored))
        editing = Editing(root, draft, draft, (), tuple(records), left)
        with self._lock:
            self._editing = editing
        return _result(editing)

    def _run_import(self, root: Path, source: Path) -> dict[str, Any]:
        runner, backend = pipeline.fiche_runner("heuristic")
        understand = self._with_phase(runner)
        present, _ = scan_root(root, understand=understand, backend_name=backend, progress=self._reading)
        self._update(phase="Lecture des fichiers ajoutés", current="", read=0)
        arrivals, ignored = scan_root(source, understand=understand, backend_name=backend, progress=self._reading)
        if not arrivals:
            raise ServiceError(NOTHING_TO_ADD)
        self._update(phase="Placement avec tes dossiers", current="")
        placements = pipeline.place_arrivals(present, arrivals)
        draft = draft_mod.from_import(root, source, present, arrivals, placements)
        draft_mod.to_plan(draft).save(root)
        left = tuple(sorted(path.relative_to(source).as_posix() for path in ignored))
        editing = Editing(root, draft, draft, (), (*present, *arrivals), left)
        with self._lock:
            self._editing = editing
        return _result(editing)

    def _with_phase(self, runner: pipeline.Understand) -> pipeline.Understand:
        def understand_with_phase(records: list[Record]) -> list[dict[str, Any]]:
            self._update(phase="Fiches : type, date, organismes", current="")
            return runner(records)

        return understand_with_phase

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
            run = plan_mod.import_files if the_plan.source else plan_mod.apply  # arrivants d'un autre dossier
            with self._quieted(root):
                report = run(root, the_plan, real_folder=self.real_folders, demo=self._demo)
            after = Job()  # le plan est consommé : une nouvelle analyse repart de zéro
            with self._lock:
                self._editing = None
        except (OSError, ValueError, UnsafePathError) as error:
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
            with self._quieted(root):
                report = plan_mod.undo(root, real_folder=self.real_folders, demo=self._demo)
            if report.journal is None:
                raise ServiceError("Rien à annuler dans ce dossier.")
            after = Job()
        except (OSError, ValueError, UnsafePathError) as error:
            logger.exception("Annulation dans %s interrompue", root)
            after = Job(state="error", error=UNDO_STOPPED.format(error=error))
            raise ServiceError(after.error) from error
        finally:
            self._set_job(after)
        return {"restored": report.restored, "left": list(report.left), "message": _left_behind(report.left)}

    # ------------------------------------------------ espace de travail
    # Le dossier rangé que classeur suit (app/live.py) : retenu dans les réglages, revérifié dès
    # qu'il change tant que l'appli est ouverte, et au lancement suivant.

    def start_workspace(self) -> None:
        """Au lancement : reprend le dossier suivi la dernière fois (même absent pour l'instant :
        un disque pas encore branché)."""
        saved = settings_mod.load(self.directory).get("workspace")
        if not saved:
            return
        path = Path(saved)
        try:
            root = self._folder(saved) if path.exists() else path
        except ServiceError as refused:
            logger.warning("Espace de travail %s plus suivi : %s", saved, refused)
            return
        if path.exists():
            self._recover(root)
        with self._following:
            if self._live is None:  # choisi entre-temps dans la fenêtre : ce choix l'emporte
                self._watch(root)

    def _recover(self, root: Path) -> None:
        """Un rangement arrêté en route (appli tuée, ordinateur éteint) est défait : tout revient comme avant."""
        if plan_mod.unfinished(root) is None:
            return
        try:
            after = self._claim("Reprise du dernier rangement")
        except ServiceError:
            return  # une action est déjà en cours : le journal attend le prochain lancement
        try:
            report = plan_mod.undo(root, real_folder=self.real_folders, demo=self._demo)
            self._notice = " ".join(
                part for part in (RECOVERED.format(name=root.name, count=report.restored), _left_behind(report.left)) if part
            )
            logger.warning("Rangement inachevé de %s défait (%d fichiers)", root, report.restored)
        except Exception as error:  # un journal abîmé ne doit pas empêcher de suivre le dossier
            logger.exception("Rangement inachevé de %s impossible à défaire", root)
            self._notice = RECOVERY_FAILED.format(name=root.name, error=error)
        finally:
            self._set_job(after)

    def follow(self, folder: str) -> dict[str, Any]:
        """Suit *folder* : l'appli le revérifie dès qu'il change, et s'ouvre dessus la fois suivante."""
        root = self._folder(folder)
        with self._following:
            if self._live is None or self._live.root != root:
                self._watch(root)
            settings_mod.save(self.directory, workspace=str(root))
        return self.status()

    def unfollow(self) -> dict[str, Any]:
        with self._following:
            live, self._live = self._live, None
            if live is not None:
                live.stop()
            settings_mod.save(self.directory, workspace=None)
        return self.status()

    def workspace_tree(self) -> dict[str, Any]:
        live = self._live
        if live is None:
            raise ServiceError(NOT_FOLLOWING)
        return live.tree()

    def close(self) -> None:
        """À la fermeture de l'appli : arrête la surveillance."""
        if self._live is not None:
            self._live.stop()

    def _watch(self, root: Path) -> None:
        live = LiveWorkspace(root, watch=self._watching)
        previous, self._live = self._live, live
        if previous is not None:
            previous.stop()
        live.start()

    def _quieted(self, root: Path) -> AbstractContextManager[None]:
        """Pendant un rangement dans le dossier suivi (ou autour) : un seul changement à la fin."""
        live = self._live
        if live is None or not _overlap(root, live.root):
            return nullcontext()
        return live.quiet()

    # ------------------------------------------------- retoucher le plan

    def edit_plan(self, raw: Any) -> dict[str, Any]:
        """Une retouche (glisser-déposer, menu, agent) ; renommer demande une licence."""
        try:
            edit = draft_mod.parse_edit(raw)
        except draft_mod.DraftError as error:
            raise ServiceError(str(error)) from error
        if edit.op in draft_mod.PAID_OPS and licence_mod.current(self.directory) is None:
            raise ServiceError(RENAME_NEEDS_LICENCE)
        self._change_plan(lambda editing: _with_draft(editing, draft_mod.apply_edit(editing.draft, edit)))
        return self.status()

    def undo_edit(self) -> dict[str, Any]:
        self._change_plan(_undo_one)
        return self.status()

    def reset_plan(self) -> dict[str, Any]:
        self._change_plan(lambda editing: _with_draft(editing, editing.original))
        return self.status()

    def _change_plan(self, change: Callable[[Editing], Editing]) -> None:
        """Applique *change* au plan affiché et réécrit plan.json ; rien ne touche les fichiers."""
        with self._lock:
            self._refuse_if_busy()
            editing = self._editing
            if editing is None or self._job.state != "done":
                raise ServiceError(NO_PLAN)
            try:
                changed = change(editing)
            except draft_mod.DraftError as error:
                raise ServiceError(str(error)) from error
            if changed is editing:
                return
            try:
                draft_mod.to_plan(changed.draft).save(changed.root)
            except OSError as error:
                logger.exception("Plan retouché impossible à enregistrer dans %s", changed.root)
                raise ServiceError(f"Impossible d'enregistrer le plan : {error}") from error
            self._editing = changed
            self._job = replace(self._job, result=_result(changed))

    # ------------------------------------------- aperçu, ouvrir, montrer

    def preview(self, file_id: Any) -> dict[str, Any]:
        """L'aperçu d'un fichier du plan : net avec la licence, flouté sans (aucun appel réseau)."""
        entry, record, path = self._plan_file(file_id)
        locked = licence_mod.current(self.directory) is None
        text = str((record.extraction or {}).get("text") or "")
        shown = preview_mod.make(path, record.kind, text, locked)
        return {
            "id": entry.id,
            "name": entry.name,
            "was": entry.src,
            "kept": entry.kept,
            "kind": record.kind,
            "size": record.size,
            "date": (record.fiche or {}).get("date"),
            "doc_type": entry.doc_type,
            "image": shown.image,
            "lines": list(shown.lines),
            "note": shown.note,
            "locked": shown.locked,
            "can_open": preview_mod.can_open(path, record.ext_mismatch),
            "reveal_label": preview_mod.REVEAL_LABEL,
        }

    def open_file(self, file_id: Any) -> dict[str, Any]:
        """Ouvre un document ou une image du plan avec l'application par défaut ; jamais un script."""
        _, record, path = self._plan_file(file_id)
        if not preview_mod.can_open(path, record.ext_mismatch):
            raise ServiceError(NOT_OPENED.format(reveal=preview_mod.REVEAL_LABEL))
        self._system(preview_mod.open_with_default, path, "Impossible d'ouvrir ce fichier")
        return {"opened": True}

    def reveal(self, file_id: Any) -> dict[str, Any]:
        _, _, path = self._plan_file(file_id)
        self._system(preview_mod.reveal, path, "Impossible de montrer ce fichier")
        return {"shown": True}

    def _plan_file(self, file_id: Any) -> tuple[draft_mod.Entry, Record, Path]:
        """Le fichier *file_id* du plan affiché et son chemin réel, vérifié dans le dossier analysé."""
        with self._lock:
            editing, state = self._editing, self._job.state
        if editing is None or state != "done":
            raise ServiceError(NO_PLAN)
        if type(file_id) is not int or not 0 <= file_id < len(editing.draft.entries):
            raise ServiceError(UNKNOWN_FILE)
        entry = editing.draft.entries[file_id]
        home = Path(editing.draft.source) if entry.arriving else editing.root
        try:
            path = ensure_inside(home, home / entry.src)
        except UnsafePathError as error:
            raise ServiceError(str(error)) from error
        if not path.is_file():
            raise ServiceError("Ce fichier n'est plus là : relance l'analyse.")
        return entry, editing.records[file_id], path

    @staticmethod
    def _system(action: Callable[[Path], None], path: Path, failure: str) -> None:
        try:
            action(path)
        except OSError as error:
            logger.warning("%s : %s (%s)", failure, path.name, error)
            raise ServiceError(f"{failure}.") from error

    # ---- agent ---------------------------------------------------------
    # L'agent classeur (agent.py, agent_install.py, agent_desk.py) : avec la licence, une demande
    # en français devient une proposition de retouches, appliquée d'un clic par _change_plan.

    def install_agent(self) -> dict[str, Any]:
        self._need_licence_for_agent()
        if not self._agent.engine:
            raise ServiceError("L'agent n'est pas inclus dans cette version de classeur.")
        self._agent.install()
        return self.status()

    def cancel_agent_install(self) -> dict[str, Any]:
        self._agent.cancel()
        return self.status()

    def remove_agent(self) -> dict[str, Any]:
        try:
            self._agent.remove()
        except AgentDeskError as error:
            raise ServiceError(str(error)) from error
        return self.status()

    def ask_agent(self, request: Any, selected: Any) -> dict[str, Any]:
        self._need_licence_for_agent()
        with self._lock:
            self._refuse_if_busy()
            editing = self._editing if self._job.state == "done" else None
        if editing is None:
            raise ServiceError(NO_PLAN)
        try:
            self._agent.ask(editing.draft, selected, request)
        except AgentDeskError as error:
            raise ServiceError(str(error)) from error
        return self.status()

    def confirm_agent(self) -> dict[str, Any]:
        """Applique la proposition d'un bloc (une seule étape à annuler), si le plan n'a pas changé."""
        self._need_licence_for_agent()
        with self._lock:
            current = self._editing.draft if self._editing else None
        if current is None:
            raise ServiceError(NO_PLAN)
        try:
            proposal, base = self._agent.take(current)
        except AgentDeskError as error:
            raise ServiceError(str(error)) from error

        def apply(editing: Editing) -> Editing:
            if editing.draft != base:
                raise draft_mod.DraftError(AGENT_STALE)
            return _with_draft(editing, agent_mod.apply_all(editing.draft, proposal.edits))

        try:
            self._change_plan(apply)
        except ServiceError:
            self._agent.give_back(proposal, base)  # plan inchangé : la proposition reste (ou devient périmée)
            raise
        return self.status()

    def dismiss_agent(self) -> dict[str, Any]:
        self._agent.dismiss()
        return self.status()

    def _need_licence_for_agent(self) -> None:
        if licence_mod.current(self.directory) is None:
            raise ServiceError(AGENT_NEEDS_LICENCE)

    # -------------------------------------------------- licence et achat

    def activate(self, key: str) -> dict[str, Any]:
        try:
            licence_mod.activate(self.directory, key, self.vendor)
        except licence_mod.LicenceError as error:
            raise ServiceError(str(error)) from error
        return self.status()

    def release_licence(self) -> dict[str, Any]:
        """Libère cet ordinateur : la clé pourra être activée sur un autre."""
        try:
            licence_mod.release(self.directory, self.vendor)
        except licence_mod.LicenceError as error:
            raise ServiceError(str(error)) from error
        return self.status()

    def open_link(self, name: str) -> dict[str, Any]:
        url = LINKS.get(name)
        if url is None:
            raise ServiceError("Lien inconnu.")
        webbrowser.open(url)
        return {"opened": True}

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


def _left_behind(left: tuple[str, ...]) -> str:
    """Ce que l'annulation n'a pas pu remettre, dit en une phrase ; vide si tout est revenu."""
    if not left:
        return ""
    named = ", ".join(left[:MAX_NAMED]) + (f" et {len(left) - MAX_NAMED} autre(s)" if len(left) > MAX_NAMED else "")
    return LEFT_BEHIND.format(count=len(left), files=named)


def _overlap(a: Path, b: Path) -> bool:
    """Vrai si l'un des dossiers contient l'autre (ou si c'est le même)."""
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _load_plan(root: Path) -> plan_mod.Plan:
    try:
        return plan_mod.Plan.load(root)
    except FileNotFoundError as error:
        raise ServiceError("Le plan a disparu. Relance l'analyse.") from error
    except (ValueError, KeyError, TypeError) as error:
        raise ServiceError("Le plan enregistré est abîmé. Relance l'analyse.") from error


# --------------------------------------------------------------------------
# Le plan retouchable
# --------------------------------------------------------------------------


def _result(editing: Editing) -> dict[str, Any]:
    """Ce que la fenêtre affiche : l'arbre du brouillon et ce qu'on peut annuler."""
    return draft_mod.tree(editing.draft) | {
        "left_in_place": list(editing.ignored),
        "edited": editing.draft != editing.original,
        "can_undo_edit": bool(editing.history),
    }


def _with_draft(editing: Editing, draft: draft_mod.Draft) -> Editing:
    if draft == editing.draft:
        return editing
    history = (*editing.history, editing.draft)[-MAX_HISTORY:]
    return replace(editing, draft=draft, history=history)


def _undo_one(editing: Editing) -> Editing:
    if not editing.history:
        raise draft_mod.DraftError("Aucune modification à annuler.")
    return replace(editing, draft=editing.history[-1], history=editing.history[:-1])
