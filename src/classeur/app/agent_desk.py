"""Le bureau de l'agent dans l'appli : son installation, la question en cours, la proposition.

Le service (service.py) vérifie la licence et le plan, puis délègue ici. Deux choses tournent
en arrière-plan sans bloquer la fenêtre : le téléchargement du modèle (avec sa progression,
annulable) et la réflexion de l'agent. Une seule question à la fois : llama.cpp ne se partage
pas entre deux fils. Le modèle reste chargé une fois utilisé, jusqu'à la désinstallation.

La proposition garde le brouillon sur lequel elle a été faite : si le plan change entre-temps
(autre retouche, nouvelle analyse), elle disparaît plutôt que de s'appliquer de travers, et la
carte dit pourquoi.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from classeur import agent as agent_mod
from classeur import agent_install
from classeur.draft import Draft

logger = logging.getLogger(__name__)

STOPPED = "L'agent s'est arrêté en route. Réessaie ; s'il recommence, désinstalle-le puis réinstalle-le."
STALE = "Le plan a changé depuis la proposition : redemande à l'agent."
NO_ENGINE = "Le moteur de l'agent ne démarre pas sur cet ordinateur. Le reste de classeur marche normalement."
INSTALL_FAILED = "L'installation s'est arrêtée en route : relance-la, elle reprendra où elle s'est arrêtée."


class AgentDeskError(Exception):
    """Une action de l'agent refusée, avec un message à montrer tel quel."""


@dataclass(frozen=True)
class AgentState:
    installing: bool = False
    done: int = 0  # octets téléchargés
    thinking: bool = False
    question: str = ""
    proposal: agent_mod.Proposal | None = None
    base: Draft | None = None  # le brouillon sur lequel la proposition a été faite
    error: str | None = None


class AgentDesk:
    def __init__(
        self,
        directory: Path,
        *,
        background: bool = True,
        load_chat: Callable[[Path], agent_mod.AgentChat] = agent_mod.load_chat,
        opener: agent_install.Opener | None = None,
    ) -> None:
        self.directory = directory
        self.engine = importlib.util.find_spec("llama_cpp") is not None
        self._background = background
        self._load_chat = load_chat
        self._opener = opener
        self._lock = threading.Lock()
        self._state = AgentState()
        self._cancel = threading.Event()
        self._chat: agent_mod.AgentChat | None = None

    def status(self, current: Draft | None) -> dict[str, Any]:
        with self._lock:
            state = self._state
        fresh = state.proposal is not None and current is not None and state.base == current
        stale = state.proposal is not None and not fresh
        return {
            "engine": self.engine,
            "installed": agent_install.installed(self.directory),
            "installing": state.installing,
            "done": state.done if state.installing else agent_install.downloaded(self.directory),
            "total": agent_install.MODEL_SIZE,
            "thinking": state.thinking,
            "question": state.question if (state.thinking or fresh) else "",
            "proposal": state.proposal.as_dict() if fresh and state.proposal else None,
            "error": STALE if stale else state.error,
        }

    # ---------------------------------------------------------- installer

    def install(self) -> None:
        with self._lock:
            if self._state.installing or agent_install.installed(self.directory):
                return
            self._cancel.clear()
            self._state = replace(self._state, installing=True, done=agent_install.downloaded(self.directory), error=None)
        self._run(self._download)

    def cancel(self) -> None:
        self._cancel.set()

    def remove(self) -> None:
        with self._lock:
            if self._state.installing:
                raise AgentDeskError("Annule d'abord l'installation en cours.")
            if self._state.thinking:
                raise AgentDeskError("L'agent réfléchit : attends sa réponse.")
            self._chat = None  # libère le modèle (et son fichier, que Windows garde ouvert sinon)
            self._state = AgentState()
            try:  # sous le verrou : une installation ne peut pas démarrer pendant l'effacement
                agent_install.uninstall(self.directory)
            except OSError as error:
                logger.exception("Désinstallation de l'agent impossible")
                raise AgentDeskError(f"Impossible d'effacer l'agent : {error}") from error

    def _download(self) -> None:
        error: str | None = None
        try:
            agent_install.install(
                self.directory, progress=self._progress, cancelled=self._cancel.is_set, opener=self._opener
            )
        except agent_install.InstallCancelled:
            error = None
        except agent_install.InstallError as failure:
            error = str(failure)
        except OSError as failure:
            logger.exception("Installation de l'agent impossible")
            error = f"Impossible d'enregistrer l'agent sur cet ordinateur : {failure}"
        except Exception:  # jamais bloqué en « installation en cours » : la carte doit pouvoir relancer
            logger.exception("L'installation de l'agent s'est arrêtée")
            error = INSTALL_FAILED
        with self._lock:
            self._state = replace(self._state, installing=False, error=error)

    def _progress(self, done: int) -> None:
        with self._lock:
            self._state = replace(self._state, done=done)

    # ----------------------------------------------------------- demander

    def ask(self, draft: Draft, selected: Any, request: Any) -> None:
        """Vérifie la demande tout de suite, puis laisse l'agent réfléchir en arrière-plan."""
        try:
            text = agent_mod.clean_request(request)
            ids = agent_mod.check_selection(draft, selected)
        except agent_mod.AgentError as error:
            raise AgentDeskError(str(error)) from error
        with self._lock:
            if self._state.thinking:
                raise AgentDeskError("L'agent réfléchit déjà : attends sa réponse.")
            if not agent_install.installed(self.directory):
                raise AgentDeskError("Installe d'abord l'agent.")
            self._state = replace(self._state, thinking=True, question=text, proposal=None, base=None, error=None)
        self._run(lambda: self._think(draft, ids, text))

    def take(self, current: Draft) -> tuple[agent_mod.Proposal, Draft]:
        """La proposition à appliquer et son brouillon ; refusée si le plan a changé entre-temps."""
        with self._lock:
            state = self._state
            if state.proposal is None or not state.proposal.edits or state.base is None:
                raise AgentDeskError("Pas de proposition à appliquer.")
            self._state = replace(state, proposal=None, base=None)
        if state.base != current:
            raise AgentDeskError(STALE)
        return state.proposal, state.base

    def give_back(self, proposal: agent_mod.Proposal, base: Draft) -> None:
        """Remet une proposition prise mais pas appliquée (écriture du plan ratée) : on peut réessayer."""
        with self._lock:
            if self._state.proposal is None and not self._state.thinking:
                self._state = replace(self._state, proposal=proposal, base=base)

    def dismiss(self) -> None:
        with self._lock:
            self._state = replace(self._state, proposal=None, base=None, question="", error=None)

    def _think(self, draft: Draft, ids: tuple[int, ...], text: str) -> None:
        proposal, error = None, None
        try:
            if self._chat is None:
                self._chat = self._start_model()
            proposal = agent_mod.propose(self._chat, draft, list(ids), text)
        except (agent_mod.AgentUnavailable, agent_install.InstallError) as failure:
            error = str(failure)
        except Exception:  # llama.cpp peut lever de tout ; la fenêtre doit le dire
            logger.exception("L'agent s'est arrêté")
            error = STOPPED
        with self._lock:
            self._state = replace(
                self._state, thinking=False, proposal=proposal, base=draft if proposal else None, error=error
            )

    def _start_model(self) -> agent_mod.AgentChat:
        """Le modèle revérifié (SHA-256), puis chargé ; un moteur qui ne démarre pas le dit clairement."""
        path = agent_install.verified_model(self.directory)
        try:
            return self._load_chat(path)
        except agent_mod.AgentUnavailable:
            raise
        except Exception as error:  # bibliothèque native absente ou incompatible avec ce processeur
            logger.exception("Le moteur de l'agent ne démarre pas")
            raise agent_mod.AgentUnavailable(NO_ENGINE) from error

    def _run(self, work: Callable[[], None]) -> None:
        if self._background:
            threading.Thread(target=work, name="classeur-agent", daemon=True).start()
        else:
            work()
