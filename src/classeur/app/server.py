"""Serveur local de l'application : la page (static/) et une petite API JSON.

Il écoute sur 127.0.0.1, sur un port libre. Chaque appel à /api/ doit porter le jeton
tiré au lancement (en-tête X-Classeur-Token) : un site ouvert dans un navigateur ne le
connaît pas et ne peut donc rien demander. L'en-tête Host est vérifié (contre le
détournement DNS) et la page est servie avec une politique de contenu stricte.

Réponses : {"ok": true, "data": …} ou {"ok": false, "error": "message à afficher"}.
"""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import socketserver
import threading
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from classeur.app.service import Service, ServiceError

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
STATIC = Path(__file__).parent / "static"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}
TOKEN_HEADER = "X-Classeur-Token"
MAX_BODY_BYTES = 64 * 1024
REQUEST_TIMEOUT_SECONDS = 10
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

Route = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class LocalServer:
    httpd: _LocalHTTPServer
    token: str

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    @property
    def url(self) -> str:
        """L'adresse de la page, jeton compris (dans le fragment : jamais envoyé au serveur)."""
        return f"http://{HOST}:{self.port}/#t={self.token}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _LocalHTTPServer(ThreadingHTTPServer):
    """Sans résolution DNS inverse au démarrage : HTTPServer appelle getfqdn() entre bind et
    listen, ce qui peut bloquer longtemps (vu dans l'appli macOS non signée)."""

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]


def start(service: Service, port: int = 0) -> LocalServer:
    """Démarre le serveur dans un fil d'exécution ; *port* 0 prend un port libre."""
    token = secrets.token_urlsafe(32)
    httpd = _LocalHTTPServer((HOST, port), _handler(service, token))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="classeur-serveur", daemon=True).start()
    return LocalServer(httpd, token)


def _routes(service: Service) -> dict[str, Route]:
    def text(body: dict[str, Any], name: str) -> str:
        value = body.get(name, "")
        return value if isinstance(value, str) else ""

    return {
        "/api/analyse": lambda b: service.start_analysis(text(b, "folder"), b.get("models") is True),
        "/api/apply": lambda b: service.apply(text(b, "folder")),
        "/api/undo": lambda b: service.undo(text(b, "folder")),
        "/api/plan/edit": lambda b: service.edit_plan(b.get("edit")),
        "/api/plan/undo": lambda b: service.undo_edit(),
        "/api/plan/reset": lambda b: service.reset_plan(),
        "/api/preview": lambda b: service.preview(b.get("fichier")),
        "/api/open": lambda b: service.open_file(b.get("fichier")),
        "/api/reveal": lambda b: service.reveal(b.get("fichier")),
        # ---- agent
        "/api/agent/install": lambda b: service.install_agent(),
        "/api/agent/cancel": lambda b: service.cancel_agent_install(),
        "/api/agent/remove": lambda b: service.remove_agent(),
        "/api/agent/ask": lambda b: service.ask_agent(b.get("demande"), b.get("fichiers")),
        "/api/agent/confirm": lambda b: service.confirm_agent(),
        "/api/agent/dismiss": lambda b: service.dismiss_agent(),
        "/api/licence": lambda b: service.activate(text(b, "key")),
        "/api/licence/release": lambda b: service.release_licence(),
        "/api/buy": lambda b: service.buy(),
        "/api/link": lambda b: service.open_link(text(b, "name")),
        "/api/demo": lambda b: service.create_demo(),
        # ---- espace de travail
        "/api/workspace": lambda b: service.follow(text(b, "folder")),
        "/api/workspace/tree": lambda b: service.workspace_tree(),
        "/api/workspace/forget": lambda b: service.unfollow(),
        "/api/workspace/add": lambda b: service.start_import(text(b, "folder")),
        "/api/browse": lambda b: service.browse(),
    }


def _handler(service: Service, token: str) -> type[BaseHTTPRequestHandler]:
    routes = _routes(service)
    static_files = {p.name for p in STATIC.iterdir() if p.is_file() and p.suffix in STATIC_TYPES}

    class Handler(BaseHTTPRequestHandler):
        timeout = REQUEST_TIMEOUT_SECONDS  # une connexion muette ne garde pas un fil pour toujours
        server_version = "classeur"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (signature imposée)
            logger.debug("%s %s", self.address_string(), format % args)

        # ------------------------------------------------------ routage

        def do_GET(self) -> None:  # noqa: N802 (nom imposé)
            path = urlsplit(self.path).path
            if not self._host_ok():
                return self._json(403, error="Hôte refusé.")
            if path == "/api/status":
                if not self._token_ok():
                    return self._json(403, error="Jeton absent ou invalide.")
                return self._json(200, data=service.status())
            name = "index.html" if path == "/" else path.lstrip("/")
            if name not in static_files:
                return self._json(404, error="Introuvable.")
            body = (STATIC / name).read_bytes()
            self._send(200, STATIC_TYPES[Path(name).suffix], body)

        def do_POST(self) -> None:  # noqa: N802 (nom imposé)
            path = urlsplit(self.path).path
            if not self._host_ok() or not self._token_ok():
                return self._json(403, error="Jeton absent ou invalide.")
            route = routes.get(path)
            if route is None:
                return self._json(404, error="Introuvable.")
            body = self._body()
            if body is None:
                return None  # réponse d'erreur déjà envoyée
            try:
                data = route(body)
            except ServiceError as error:
                return self._json(400, error=str(error))
            except Exception:  # le détail reste dans le terminal, pas dans la page
                logger.exception("Erreur sur %s", path)
                return self._json(500, error="Erreur interne : le détail est dans le terminal.")
            self._json(200, data=data)

        # ------------------------------------------------------ contrôles

        def _host_ok(self) -> bool:
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in {f"{HOST}:{port}", f"localhost:{port}"}

        def _token_ok(self) -> bool:
            sent = self.headers.get(TOKEN_HEADER, "").encode("utf-8", "replace")
            return hmac.compare_digest(sent, token.encode("ascii"))

        def _body(self) -> dict[str, Any] | None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES:
                self._json(413, error="Requête trop grande.")
                return None
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._json(400, error="JSON invalide.")
                return None
            if not isinstance(data, dict):
                self._json(400, error="Un objet JSON est attendu.")
                return None
            return data

        # ------------------------------------------------------ réponses

        def _json(self, status: int, data: Any = None, error: str | None = None) -> None:
            payload = {"ok": error is None, "data": data, "error": error}
            self._send(status, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

    return Handler
