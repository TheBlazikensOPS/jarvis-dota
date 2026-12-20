from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from jarvis.config import QUEUE_PREFS_PATH

log = logging.getLogger("jarvis.queue_prefs")


class QueuePrefs:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or QUEUE_PREFS_PATH
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
        if not isinstance(data, dict) or not data.get("mode") or not data.get("regions"):
            return None
        regions = data["regions"]
        if not isinstance(regions, list) or not all(isinstance(r, str) for r in regions):
            return None
        roles = data.get("roles", [])
        if not isinstance(roles, list) or not all(type(pos) is int and 1 <= pos <= 5 for pos in roles):
            return None
        return {"mode": str(data["mode"]), "regions": list(regions), "roles": roles}

    def save(self, mode: str, regions: list[str], roles: list[int] | None = None) -> None:
        payload = {"mode": mode, "regions": list(regions), "roles": list(roles or [])}
        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._path.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self._path)
            except OSError as exc:
                log.warning("Cannot save queue prefs: %s", exc)
