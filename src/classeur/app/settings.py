"""Les réglages de l'appli, dans `settings.json` du dossier de l'application (`service.app_dir`).

Aujourd'hui un seul : `workspace`, le chemin du dossier suivi (l'appli s'ouvre dessus).
Un fichier illisible compte comme vide : l'appli démarre, sans espace de travail.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SETTINGS = "settings.json"
KNOWN = {"workspace": str}  # réglage → type attendu ; le reste est ignoré


def load(directory: Path) -> dict[str, Any]:
    path = directory / SETTINGS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        logger.warning("Réglages illisibles (%s) : ignorés", error)
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, KNOWN.get(key, type(None)))}


def save(directory: Path, **changes: Any) -> None:
    """Change les réglages donnés (None en retire un), d'un coup : jamais de fichier à moitié écrit."""
    merged = {key: value for key, value in (load(directory) | changes).items() if value is not None}
    directory.mkdir(parents=True, exist_ok=True)
    temp = directory / f".{SETTINGS}.tmp"
    temp.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, directory / SETTINGS)
