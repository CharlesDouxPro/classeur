"""Installer le modèle de l'agent classeur : un téléchargement, une fois, vérifié.

Le moteur (llama.cpp) est dans l'appli ; seul le modèle se télécharge, au clic sur
« Installer l'agent », et seulement avec une licence (vérifiée par le service).

- Il vient de Hugging Face, à une révision fixe : le fichier ne peut pas changer sous nos pieds.
- Il s'écrit dans un fichier `.part` : si le réseau coupe, l'installation suivante reprend où
  elle s'était arrêtée (requête `Range`).
- Sa taille et son SHA-256 sont vérifiés avant de le renommer à sa place : jamais de modèle à
  moitié écrit ou modifié. Un fichier abîmé est effacé.
- Avant de s'en servir, l'appli revérifie le SHA-256 (une fois par lancement, ~1 s) : un modèle
  remplacé sur le disque après l'installation n'est jamais chargé.
- « Désinstaller l'agent » efface le dossier `agent/` de l'appli et libère la place.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import shutil
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MODEL_REPO = "unsloth/Qwen3.5-0.8B-GGUF"
MODEL_FILE = "Qwen3.5-0.8B-Q4_K_M.gguf"
MODEL_REVISION = "6ab461498e2023f6e3c1baea90a8f0fe38ab64d0"
MODEL_SIZE = 532_517_120
MODEL_SHA256 = "bd258782e35f7f458f8aced1adc053e6e92e89bc735ba3be89d38a06121dc517"
MODEL_LICENCE = "Apache-2.0"
MODEL_URL = f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{MODEL_FILE}"
AGENT_DIR = "agent"
MARKER = "installe.json"
CHUNK_BYTES = 1 << 16  # petits morceaux : « Annuler » répond vite même sur une connexion lente
TIMEOUT_SECONDS = 30
PARTIAL_CONTENT = 206

# (requête, délai en secondes) -> réponse HTTP ; remplacé dans les tests
Opener = Callable[[urllib.request.Request, float], Any]


class InstallError(Exception):
    """L'installation n'a pas abouti, avec un message à montrer tel quel."""


class InstallCancelled(InstallError):
    """Annulée par l'utilisateur ; le fichier partiel reste pour reprendre plus tard."""


CHANGED = "Le modèle de l'agent a changé depuis son installation : désinstalle-le puis réinstalle-le."


def model_path(directory: Path) -> Path:
    return directory / AGENT_DIR / MODEL_FILE


def installed(directory: Path) -> bool:
    """Vrai si le modèle vérifié est à sa place (taille et empreinte notées à l'installation)."""
    path, marker = model_path(directory), directory / AGENT_DIR / MARKER
    try:
        noted = json.loads(marker.read_text(encoding="utf-8"))
        return path.stat().st_size == MODEL_SIZE and noted.get("sha256") == MODEL_SHA256
    except (OSError, ValueError, AttributeError):
        return False


def verified_model(directory: Path) -> Path:
    """Le modèle installé, après avoir revérifié son SHA-256 ; InstallError s'il a changé."""
    path = model_path(directory)
    if not installed(directory) or _sha256(path, lambda: False) != MODEL_SHA256:
        raise InstallError(CHANGED)
    return path


def downloaded(directory: Path) -> int:
    """Octets déjà téléchargés d'une installation interrompue."""
    try:
        return (directory / AGENT_DIR / (MODEL_FILE + ".part")).stat().st_size
    except OSError:
        return 0


def install(
    directory: Path,
    *,
    progress: Callable[[int], None] = lambda done: None,
    cancelled: Callable[[], bool] = lambda: False,
    opener: Opener | None = None,
) -> Path:
    """Télécharge, vérifie et installe le modèle ; InstallError avec un message sinon."""
    folder = directory / AGENT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / (MODEL_FILE + ".part")
    if downloaded(directory) > MODEL_SIZE:
        partial.unlink()
    if downloaded(directory) < MODEL_SIZE:
        _download(partial, progress, cancelled, opener or _open)
    if downloaded(directory) != MODEL_SIZE:
        raise InstallError("Téléchargement incomplet : relance l'installation, elle reprendra où elle s'est arrêtée.")
    if _sha256(partial, cancelled) != MODEL_SHA256:
        partial.unlink()
        raise InstallError("Le fichier téléchargé est abîmé et a été effacé : relance l'installation.")
    # La note d'abord : si l'écriture échoue, le fichier vérifié reste en .part et rien n'est retéléchargé
    marker = {"sha256": MODEL_SHA256, "revision": MODEL_REVISION, "installe_le": _now()}
    note = folder / (MARKER + ".tmp")
    note.write_text(json.dumps(marker), encoding="utf-8")
    os.replace(note, folder / MARKER)
    final = model_path(directory)
    os.replace(partial, final)
    logger.info("Agent installé : %s", final)
    return final


def uninstall(directory: Path) -> None:
    """Efface le modèle, le fichier partiel et la note d'installation."""
    folder = directory / AGENT_DIR
    if folder.is_symlink():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder)


# --------------------------------------------------------------------------


def _download(partial: Path, progress: Callable[[int], None], cancelled: Callable[[], bool], opener: Opener) -> None:
    have = partial.stat().st_size if partial.exists() else 0
    headers = {"User-Agent": "classeur", **({"Range": f"bytes={have}-"} if have else {})}
    try:
        with opener(urllib.request.Request(MODEL_URL, headers=headers), TIMEOUT_SECONDS) as response:
            if have and not _resumes_at(response, have):
                have = 0  # le serveur renvoie tout le fichier, ou un autre morceau : on repart de zéro
            with partial.open("ab" if have else "wb") as out:
                while chunk := response.read(CHUNK_BYTES):
                    if cancelled():
                        raise InstallCancelled("Installation annulée : elle reprendra où elle s'est arrêtée.")
                    have += len(chunk)
                    if have > MODEL_SIZE:
                        raise InstallError("Le fichier proposé n'a pas la taille attendue : installation arrêtée.")
                    out.write(chunk)
                    progress(have)
    except InstallError:
        raise
    except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError) as error:
        logger.warning("Téléchargement de l'agent interrompu : %s", error)
        raise InstallError(
            "Le téléchargement s'est interrompu (connexion ?). Relance l'installation : elle reprendra."
        ) from error


def _resumes_at(response: Any, have: int) -> bool:
    """Vrai si le serveur reprend bien à l'octet *have* (réponse 206 et Content-Range qui y commence)."""
    content_range = (getattr(response, "headers", None) or {}).get("Content-Range", "")
    return getattr(response, "status", None) == PARTIAL_CONTENT and content_range.startswith(f"bytes {have}-")


def _sha256(path: Path, cancelled: Callable[[], bool]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            if cancelled():
                raise InstallCancelled("Installation annulée : elle reprendra où elle s'est arrêtée.")
            digest.update(chunk)
    return digest.hexdigest()


def _open(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
