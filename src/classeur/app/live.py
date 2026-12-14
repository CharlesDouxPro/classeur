"""L'espace de travail vivant : tant que l'appli est ouverte, le dossier suivi est revérifié dès qu'il change.

`watchfiles` (le crate Rust `notify` : FSEvents, inotify, ReadDirectoryChangesW) dit seulement *quand*
revérifier ; `Workspace.check()` dit *quoi* a changé, en comparant deux états. Un événement perdu
n'est donc jamais grave : une vérification par minute rattrape tout, et la première se fait une fois
la surveillance en route (rien ne passe entre les deux).

Un seul fil vérifie à la fois. Pendant un rangement fait par classeur (`quiet`), les vérifications
attendent ; à la fin, une seule résume tout (« Rangement par classeur : 26 fichiers »).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import watchfiles

from classeur.workspace import Workspace, WorkspaceMissing

logger = logging.getLogger(__name__)

TICK_MS = 250  # la surveillance rend la main au moins aussi souvent (arrêt, vérifications prévues)
STEP_MS = 200  # des changements en rafale sont rendus ensemble, après 200 ms de calme…
DEBOUNCE_MS = 1500  # … ou au plus tard après 1,5 s
SAFETY_CHECK_S = 60.0  # sans aucun événement, une vérification par minute quand même
MIN_GAP_S = 0.5  # entre deux vérifications : au moins ça, et au moins la durée de la précédente
RETRY_S = 5.0  # surveillance impossible (dossier absent, disque débranché) : on réessaie
STOP_TIMEOUT_S = 3.0
SHOWN_CHANGES = 30  # changements envoyés à la page avec l'état


class LiveWorkspace:
    """Le dossier suivi, revérifié à chaque changement. *watch* False : seulement à la demande (tests)."""

    def __init__(self, root: Path, *, watch: bool = True) -> None:
        self.root = root
        self._watch = watch
        self._workspace = Workspace(root)
        self._prefixes = {os.path.join(str(root), ""), os.path.join(os.path.realpath(root), "")}
        self._lock = threading.Lock()  # l'état montré à la page
        self._checking = threading.Lock()  # une vérification à la fois
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = "checking"  # checking | ready | missing | error
        self._error: str | None = None
        self._version = 0  # change à chaque changement trouvé : la page redemande alors l'arbre
        self._checked_at: float | None = None
        self._quiet = 0

    # ------------------------------------------------------------- marche

    def start(self) -> None:
        if not self._watch:
            self.check()
            return
        self._thread = threading.Thread(target=self._run, name="classeur-espace", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(STOP_TIMEOUT_S)

    def check(self, *, summary: bool = False) -> None:
        with self._checking:
            self._check(summary)

    @contextmanager
    def quiet(self) -> Iterator[None]:
        """Pendant que classeur range ce dossier : pas de vérification, puis une seule qui résume."""
        with self._lock:
            self._quiet += 1
        with self._checking:
            pass  # une vérification en cours finit avant le premier déplacement
        try:
            yield
        finally:
            with self._checking:
                with self._lock:
                    self._quiet -= 1
                    last = self._quiet == 0
                if last:
                    self._check(summary=True)

    # -------------------------------------------------------------- état

    def status(self) -> dict[str, Any]:
        with self._lock:
            state, error, version, checked_at = self._state, self._error, self._version, self._checked_at
        files, folders = self._workspace.counts()
        changes = self._workspace.changes[-SHOWN_CHANGES:][::-1]  # le plus récent d'abord
        return {
            "folder": str(self.root),
            "name": self.root.name,
            "state": state,
            "error": error,
            "version": version,
            "files": files,
            "folders": folders,
            "ignored": self._workspace.ignored,
            "checked_at": checked_at,
            "changes": [change.to_dict() for change in changes],
        }

    def tree(self) -> dict[str, Any]:
        with self._lock:
            version = self._version
        return self._workspace.tree() | {"version": version}

    def wanted(self, path: str) -> bool:
        """Faut-il revérifier pour un événement sur *path* ? Pas pour ce qui est caché : l'état de
        classeur (`.classeur/`), `.DS_Store`… (le parcours les ignore aussi)."""
        for prefix in self._prefixes:
            if path.startswith(prefix):
                return not any(part.startswith(".") for part in path[len(prefix) :].split(os.sep))
        return True

    # ----------------------------------------------------------- dedans

    def _check(self, summary: bool) -> float:
        """Une vérification (sous `_checking`) ; rend sa durée, en secondes."""
        with self._lock:
            if self._quiet and not summary:
                return 0.0
        started = time.monotonic()
        changes: list[Any] = []
        try:
            changes = self._workspace.check(summary=summary)
            state, error = "ready", None
        except WorkspaceMissing as missing:
            state, error = "missing", str(missing)
        except Exception as failure:  # noqa: BLE001 (le fil de surveillance ne doit jamais mourir)
            logger.exception("Vérification de l'espace de travail %s échouée", self.root)
            state, error = "error", f"La vérification a échoué : {failure}"
        with self._lock:
            if changes or state != self._state:
                self._version += 1
            self._state, self._error = state, error
            if state == "ready":
                self._checked_at = time.time()
        return time.monotonic() - started

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._watch_until_stopped()
            except Exception as failure:  # noqa: BLE001 (dossier absent, surveillance refusée par le système)
                logger.info("Surveillance de %s interrompue (%s) : nouvel essai", self.root, failure)
                self.check()  # dit « introuvable » si le dossier n'est plus là
                self._stop.wait(RETRY_S)

    def _watch_until_stopped(self) -> None:
        first, last_check = True, 0.0
        batches = watchfiles.watch(
            self.root,
            watch_filter=lambda _change, path: self.wanted(path),
            step=STEP_MS,
            debounce=DEBOUNCE_MS,
            stop_event=self._stop,
            rust_timeout=TICK_MS,
            yield_on_timeout=True,
            raise_interrupt=False,
        )
        for batch in batches:
            if not (first or batch or time.monotonic() - last_check >= SAFETY_CHECK_S):
                continue
            first = False
            with self._checking:
                took = self._check(summary=False)
            last_check = time.monotonic()
            if self._stop.wait(max(MIN_GAP_S, took)):
                return
