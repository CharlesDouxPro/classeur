"""Licence de l'application : voir le plan est gratuit, l'appliquer demande une clé.

Les clés sont vendues par Polar.sh, marchand officiel : Polar encaisse, gère la TVA et
verse l'argent sur le compte bancaire du vendeur (Stripe Connect). L'appli appelle
l'API publique de Polar, sans jeton secret :

- `activate` une fois, en ligne, quand l'acheteur colle sa clé ; l'identifiant
  d'activation est gardé dans `licence.json` ;
- `revalidate` au démarrage : une clé révoquée ou remboursée est retirée ; hors ligne,
  la licence reste valable.

Tant que `ORGANIZATION_ID` est vide (pas encore de compte Polar), seule la clé de
démonstration `DEMO_KEY` est acceptée, sans réseau : c'est le mode prototype.
"""

from __future__ import annotations

import hmac
import http.client
import json
import logging
import os
import platform
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Réglages Polar : Réglages → Identifiants dans le tableau de bord. L'identifiant
# d'organisation est public par conception (il est envoyé par chaque appli cliente).
ORGANIZATION_ID = ""
ORGANIZATION_ENV = "CLASSEUR_POLAR_ORG"
SANDBOX_ENV = "CLASSEUR_POLAR_SANDBOX"  # « 1 » : API de test de Polar, sans vrai paiement
POLAR_API = "https://api.polar.sh"
POLAR_SANDBOX_API = "https://sandbox-api.polar.sh"
POLAR_VERSION = "2026-10"
ACTIVATE_PATH = "/v1/customer-portal/license-keys/activate"
VALIDATE_PATH = "/v1/customer-portal/license-keys/validate"
TIMEOUT_SECONDS = 15

DEMO_KEY = "CLSR-DEMO-2026"
DEMO_ACTIVATION = "demo"
LICENCE_FILE = "licence.json"
# Seul le système part chez Polar, pas le nom de l'ordinateur (souvent le prénom)
ACTIVATION_LABEL = f"classeur sur {platform.system() or 'ordinateur'}"
NETWORK_MESSAGE = (
    "Impossible de joindre le service de licence. L'activation demande une connexion, "
    "une seule fois : réessaie une fois en ligne."
)

# (url, corps JSON) -> (code HTTP, corps JSON) ; lève LicenceError si le réseau manque
Post = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]


class LicenceError(ValueError):
    """Une clé refusée, avec un message à montrer tel quel."""


@dataclass(frozen=True)
class Licence:
    key: str
    activation_id: str
    activated_at: str


def _http_post(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Polar-Version": POLAR_VERSION, "User-Agent": "classeur"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, _json(response.read())
    except urllib.error.HTTPError as error:
        return error.code, _json(_read_quietly(error))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as error:
        logger.warning("Service de licence injoignable : %s", error)
        raise LicenceError(NETWORK_MESSAGE) from error


def _read_quietly(error: urllib.error.HTTPError) -> bytes:
    """Le corps d'une réponse d'erreur, s'il arrive entier ; seul le code compte ensuite."""
    try:
        return error.read()
    except (http.client.HTTPException, OSError):
        return b""


def _json(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@dataclass(frozen=True)
class Vendor:
    """Le service qui délivre les clés (Polar.sh). Sans identifiant : mode démonstration."""

    organization_id: str = ""
    api_base: str = POLAR_API
    post: Post = field(default=_http_post, repr=False)

    @property
    def configured(self) -> bool:
        return bool(self.organization_id)


def vendor_from_env() -> Vendor:
    organization = os.environ.get(ORGANIZATION_ENV, ORGANIZATION_ID).strip()
    sandbox = os.environ.get(SANDBOX_ENV, "").strip() == "1"
    return Vendor(organization_id=organization, api_base=POLAR_SANDBOX_API if sandbox else POLAR_API)


def current(directory: Path) -> Licence | None:
    """La licence enregistrée, sans réseau ; None si absente ou illisible."""
    path = directory / LICENCE_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Licence(key=str(data["key"]), activation_id=str(data["activation_id"]), activated_at=str(data["activated_at"]))
    except (ValueError, KeyError, TypeError) as error:
        logger.warning("Licence illisible (%s) : %s", path, error)
        return None


def activate(directory: Path, key: str, vendor: Vendor) -> Licence:
    """Active *key* sur cet ordinateur et l'enregistre ; LicenceError si refusée."""
    key = key.strip()
    if not key:
        raise LicenceError("Colle la clé reçue par courriel après l'achat.")
    if vendor.configured:
        status, body = vendor.post(
            vendor.api_base + ACTIVATE_PATH,
            {"key": key, "organization_id": vendor.organization_id, "label": ACTIVATION_LABEL},
        )
        if status != 200 or "id" not in body:
            raise LicenceError(_refusal(status))
        licence = Licence(key, str(body["id"]), _now())
    else:
        # En octets : une clé collée avec des accents ou des tirets typographiques est refusée, pas plantée
        if not hmac.compare_digest(key.upper().encode("utf-8"), DEMO_KEY.encode("utf-8")):
            raise LicenceError("Clé refusée. Prototype : seule la clé de démonstration du README est acceptée.")
        licence = Licence(DEMO_KEY, DEMO_ACTIVATION, _now())
    _save(directory, licence)
    return licence


def _save(directory: Path, licence: Licence) -> None:
    """Écrit d'un coup (jamais un fichier à moitié écrit), lisible par l'utilisateur seul."""
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / (LICENCE_FILE + ".tmp")
    temporary.write_text(json.dumps(asdict(licence), indent=2), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, directory / LICENCE_FILE)


def revalidate(directory: Path, vendor: Vendor) -> Licence | None:
    """Vérifie la licence auprès de Polar : retirée si révoquée, gardée si hors ligne."""
    licence = current(directory)
    if licence is None:
        return None
    if not vendor.configured:
        return licence
    if licence.activation_id == DEMO_ACTIVATION:
        return _forget(directory, licence, "clé de démonstration, alors que la vente est ouverte")
    try:
        status, _ = vendor.post(
            vendor.api_base + VALIDATE_PATH,
            {"key": licence.key, "organization_id": vendor.organization_id, "activation_id": licence.activation_id},
        )
    except LicenceError:
        return licence  # hors ligne : l'appli reste utilisable
    if status == 404:
        return _forget(directory, licence, "clé révoquée, désactivée ou expirée")
    if status != 200:
        logger.warning("Vérification de licence : réponse %s, licence gardée", status)
    return licence


def _forget(directory: Path, checked: Licence, reason: str) -> Licence | None:
    """Retire la licence vérifiée, sauf si une autre clé a été activée pendant la vérification."""
    now = current(directory)
    if now is not None and now.activation_id != checked.activation_id:
        return now
    logger.warning("Licence retirée : %s", reason)
    (directory / LICENCE_FILE).unlink(missing_ok=True)
    return None


def _refusal(status: int) -> str:
    if status == 404:
        return "Cette clé n'existe pas. Vérifie-la dans le courriel d'achat."
    if status == 403:
        return (
            "Cette clé ne peut pas être activée : elle est désactivée, expirée, "
            "ou déjà utilisée sur le nombre maximal d'ordinateurs."
        )
    if status == 422:
        return "Cette clé n'a pas le bon format."
    return f"Le service de licence a répondu {status}. Réessaie dans un moment."


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
