"""Licence de l'application : voir le plan est gratuit, l'appliquer demande une clé.

Les clés sont vendues par Polar.sh, marchand officiel : Polar encaisse, gère la TVA et
verse l'argent sur le compte bancaire du vendeur (Stripe Connect). L'appli appelle
l'API publique de Polar, sans jeton secret :

- `activate` une fois, en ligne, quand l'acheteur colle sa clé. L'activation est liée à
  l'ordinateur par une empreinte (un hachage salé, jamais l'identifiant brut), envoyée à
  Polar comme condition et gardée dans `licence.json` : copié sur un autre ordinateur, ce
  fichier ne vaut rien, et Polar limite la clé à `MAX_COMPUTERS` ordinateurs ;
- `revalidate` au démarrage, en arrière-plan, au plus une fois tous les `CHECK_EVERY` :
  une clé révoquée ou remboursée est retirée ; hors ligne, la licence reste valable et la
  vérification est retentée au démarrage suivant. Ranger, l'aperçu et l'agent n'appellent
  jamais le réseau ;
- `release` libère la place de cet ordinateur, pour activer la clé sur un autre.

Le code est ouvert : un développeur peut contourner tout cela. La protection vise le cas
courant, une clé qu'on ferait passer à tout le monde.

Tant que `ORGANIZATION_ID` est vide (pas encore de compte Polar), seule la clé de
démonstration `DEMO_KEY` est acceptée, sans réseau : c'est le mode prototype.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import logging
import os
import platform
import re
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from functools import cache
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
DEACTIVATE_PATH = "/v1/customer-portal/license-keys/deactivate"
TIMEOUT_SECONDS = 15

# Doit valoir la « limite d'activations » réglée sur le produit dans Polar
MAX_COMPUTERS = 2
CHECK_EVERY = timedelta(days=30)

DEMO_KEY = "CLSR-DEMO-2026"
DEMO_ACTIVATION = "demo"
LICENCE_FILE = "licence.json"
# Seul le système part chez Polar, pas le nom de l'ordinateur (souvent le prénom)
ACTIVATION_LABEL = f"classeur sur {platform.system() or 'ordinateur'}"
NETWORK_MESSAGE = (
    "Impossible de joindre le service de licence. L'activation demande une connexion, "
    "une seule fois : réessaie une fois en ligne."
)
RELEASE_NETWORK_MESSAGE = "Libérer cet ordinateur demande une connexion à Internet : réessaie une fois en ligne."

# L'empreinte : un hachage salé de l'identifiant du système, jamais l'identifiant lui-même
FINGERPRINT_SALT = "classeur-licence-v1"
FINGERPRINT_LENGTH = 32
MACHINE_ID_TIMEOUT_SECONDS = 5
MAC_UUID = re.compile(r'"IOPlatformUUID"\s*=\s*"([0-9A-Fa-f-]+)"')
LINUX_MACHINE_IDS = ("/etc/machine-id", "/var/lib/dbus/machine-id")
RANDOM_NODE_BIT = 1 << 40  # uuid.getnode() le met quand il invente une adresse au hasard

# (url, corps JSON) -> (code HTTP, corps JSON) ; lève LicenceError si le réseau manque
Post = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]


class LicenceError(ValueError):
    """Une clé refusée, avec un message à montrer tel quel."""


@dataclass(frozen=True)
class Licence:
    key: str
    activation_id: str
    activated_at: str
    machine: str
    checked_at: str


# --------------------------------------------------------------------------
# Empreinte de l'ordinateur
# --------------------------------------------------------------------------


@cache
def machine_fingerprint() -> str:
    """Une empreinte stable de cet ordinateur, qui ne révèle pas son identifiant : 32 caractères hexadécimaux."""
    digest = hashlib.sha256(f"{FINGERPRINT_SALT}:{_raw_machine_id()}".encode()).hexdigest()
    return digest[:FINGERPRINT_LENGTH]


def _raw_machine_id() -> str:
    try:
        if sys.platform == "darwin":
            return _mac_platform_uuid()
        if sys.platform == "win32":
            return _windows_machine_guid()
        return _linux_machine_id()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        logger.warning("Identifiant de l'ordinateur illisible, repli sur l'adresse réseau : %s", error)
    node = uuid.getnode()
    if not node & RANDOM_NODE_BIT:
        return f"node-{node:012x}"
    return f"host-{platform.node()}"


def _mac_platform_uuid() -> str:
    output = subprocess.run(
        ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
        capture_output=True,
        text=True,
        timeout=MACHINE_ID_TIMEOUT_SECONDS,
        check=True,
    ).stdout
    found = MAC_UUID.search(output)
    if found is None:
        raise ValueError("IOPlatformUUID absent")
    return found.group(1)


def _windows_machine_guid() -> str:
    import winreg  # Windows seulement

    access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
        value, _ = winreg.QueryValueEx(key, "MachineGuid")
    return str(value)


def _linux_machine_id() -> str:
    for candidate in LINUX_MACHINE_IDS:
        path = Path(candidate)
        if path.is_file() and (text := path.read_text(encoding="ascii").strip()):
            return text
    raise ValueError("machine-id absent")


# --------------------------------------------------------------------------
# Échanges avec Polar
# --------------------------------------------------------------------------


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


# --------------------------------------------------------------------------
# Licence enregistrée
# --------------------------------------------------------------------------


def current(directory: Path, machine: str | None = None) -> Licence | None:
    """La licence de cet ordinateur, sans réseau ; None si absente, illisible ou d'un autre ordinateur."""
    path = directory / LICENCE_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        licence = Licence(
            key=str(data["key"]),
            activation_id=str(data["activation_id"]),
            activated_at=str(data["activated_at"]),
            machine=str(data["machine"]),
            checked_at=str(data["checked_at"]),
        )
    except (ValueError, KeyError, TypeError) as error:
        logger.warning("Licence illisible (%s) : %s", path, error)
        return None
    if not hmac.compare_digest(licence.machine, machine or machine_fingerprint()):
        logger.warning("Licence d'un autre ordinateur ignorée : il faut l'activer ici")
        return None
    return licence


def activate(directory: Path, key: str, vendor: Vendor, machine: str | None = None) -> Licence:
    """Active *key* sur cet ordinateur et l'enregistre ; LicenceError si refusée."""
    key = key.strip()
    if not key:
        raise LicenceError("Colle la clé reçue par courriel après l'achat.")
    machine = machine or machine_fingerprint()
    now = _now()
    if vendor.configured:
        status, body = vendor.post(
            vendor.api_base + ACTIVATE_PATH,
            {
                "key": key,
                "organization_id": vendor.organization_id,
                "label": ACTIVATION_LABEL,
                "conditions": {"machine": machine},
            },
        )
        if status != 200 or "id" not in body:
            raise LicenceError(_refusal(status))
        licence = Licence(key, str(body["id"]), now, machine, now)
    else:
        # En octets : une clé collée avec des accents ou des tirets typographiques est refusée, pas plantée
        if not hmac.compare_digest(key.upper().encode("utf-8"), DEMO_KEY.encode("utf-8")):
            raise LicenceError("Clé refusée. Prototype : seule la clé de démonstration du README est acceptée.")
        licence = Licence(DEMO_KEY, DEMO_ACTIVATION, now, machine, now)
    _save(directory, licence)
    return licence


def _save(directory: Path, licence: Licence) -> None:
    """Écrit d'un coup (jamais un fichier à moitié écrit), lisible par l'utilisateur seul."""
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / (LICENCE_FILE + ".tmp")
    temporary.write_text(json.dumps(asdict(licence), indent=2), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, directory / LICENCE_FILE)


def revalidate(
    directory: Path, vendor: Vendor, now: datetime | None = None, machine: str | None = None
) -> Licence | None:
    """Vérifie la licence auprès de Polar au plus tous les 30 jours ; jamais bloquant.

    Retirée si révoquée ou remboursée ; gardée si hors ligne (nouvel essai au démarrage suivant).
    """
    licence = current(directory, machine)
    if licence is None:
        return None
    if not vendor.configured:
        return licence
    if licence.activation_id == DEMO_ACTIVATION:
        return _forget(directory, licence, "clé de démonstration, alors que la vente est ouverte")
    now = (now or datetime.now()).replace(microsecond=0)
    if now - _parse(licence.checked_at) < CHECK_EVERY:
        return licence
    try:
        status, _ = vendor.post(
            vendor.api_base + VALIDATE_PATH,
            {
                "key": licence.key,
                "organization_id": vendor.organization_id,
                "activation_id": licence.activation_id,
                "conditions": {"machine": licence.machine},
            },
        )
    except LicenceError:
        return licence  # hors ligne : l'appli reste utilisable
    if status == 404:
        return _forget(directory, licence, "clé révoquée, désactivée ou expirée")
    if status != 200:
        logger.warning("Vérification de licence : réponse %s, licence gardée", status)
        return licence
    checked = replace(licence, checked_at=now.isoformat(timespec="seconds"))
    _save(directory, checked)
    return checked


def release(directory: Path, vendor: Vendor, machine: str | None = None) -> None:
    """Libère la place de cet ordinateur chez Polar, puis oublie la licence ; LicenceError si hors ligne."""
    licence = current(directory, machine)
    if licence is None:
        return
    if vendor.configured and licence.activation_id != DEMO_ACTIVATION:
        try:
            status, _ = vendor.post(
                vendor.api_base + DEACTIVATE_PATH,
                {"key": licence.key, "organization_id": vendor.organization_id, "activation_id": licence.activation_id},
            )
        except LicenceError as error:
            raise LicenceError(RELEASE_NETWORK_MESSAGE) from error
        if status not in (200, 204, 404):  # 404 : activation déjà retirée chez Polar
            raise LicenceError(f"Le service de licence a répondu {status}. Réessaie dans un moment.")
    _forget(directory, licence, "ordinateur libéré par l'utilisateur")


def _forget(directory: Path, checked: Licence, reason: str) -> Licence | None:
    """Retire la licence vérifiée, sauf si une autre clé a été activée pendant la vérification."""
    now = current(directory, checked.machine)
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
            f"Cette clé ne peut pas être activée ici : elle est déjà utilisée sur {MAX_COMPUTERS} ordinateurs "
            "(le maximum), ou elle est désactivée. Pour changer d'ordinateur, ouvre classeur sur l'ancien "
            "et choisis « Libérer cet ordinateur »."
        )
    if status == 422:
        return "Cette clé n'a pas le bon format."
    return f"Le service de licence a répondu {status}. Réessaie dans un moment."


def _parse(stamp: str) -> datetime:
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return datetime.min  # date illisible : on revérifie


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
