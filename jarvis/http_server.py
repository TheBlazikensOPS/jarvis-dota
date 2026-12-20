from __future__ import annotations

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from jarvis.state import JarvisState

log = logging.getLogger("jarvis.http")


class JarvisHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_http_server(host: str, port: int, state: JarvisState) -> ThreadingHTTPServer:
    class JarvisHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(5.0)

        def handle(self) -> None:
            try:
                super().handle()
            except (TimeoutError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"ok": True, "status": state.status})
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:
            if self.path != "/sync":
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length < 0 or length > 4 * 1024 * 1024:
                    self.close_connection = True
                    self._send_json(413, {"ok": False, "error": "payload_size"})
                    return
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8")) if raw else {}
                if not isinstance(payload, dict):
                    raise ValueError
                response = state.update_from_lua(payload)
            except (TypeError, ValueError, OverflowError, RecursionError):
                self._send_json(400, {"ok": False, "error": "invalid_sync"})
                return
            self._send_json(200, response)

    return JarvisHTTPServer((host, port), JarvisHandler)
