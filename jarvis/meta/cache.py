"""JSON-file cache (one file per key); in-memory when directory is None."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .models import MetaResult, decode_result, encode_result

log = logging.getLogger("jarvis.meta")


class MetaCache:
    def __init__(self, directory: str | os.PathLike | None, ttl_s: float = 12 * 3600,
                 now: Callable[[], float] = time.time):
        self.dir = Path(directory) if directory else None
        self.ttl_s = ttl_s
        self._now = now
        self._lock = threading.RLock()
        self._mem: dict[str, Any] = {}

    @staticmethod
    def _fname(key: str) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".json"

    def _read(self, key: str) -> Any:
        with self._lock:
            if self.dir is None:
                return self._mem.get(key)
            try:
                return json.loads((self.dir / self._fname(key)).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None

    def _write(self, key: str, obj: Any) -> None:
        with self._lock:
            if self.dir is None:
                self._mem[key] = obj
                return
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                p = self.dir / self._fname(key)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, p)
            except OSError as e:
                log.warning("meta cache write failed: %s", e)

    def get(self, key: str) -> MetaResult | None:
        obj = self._read("r_" + key)
        if not obj:
            return None
        try:
            return decode_result(obj)
        except Exception:
            return None

    def put(self, key: str, result: MetaResult) -> None:
        self._write("r_" + key, encode_result(result))

    def is_fresh(self, r: MetaResult, ttl_s: float | None = None) -> bool:
        if r.fetched_at is None:
            return False
        return (self._now() - r.fetched_at) < (self.ttl_s if ttl_s is None else ttl_s)

    def get_raw(self, name: str, max_age_s: float | None = None) -> Any:
        obj = self._read("s_" + name)
        if not obj:
            return None
        if max_age_s is not None and self._now() - obj.get("at", 0) > max_age_s:
            return None
        return obj.get("v")

    def put_raw(self, name: str, value: Any) -> None:
        self._write("s_" + name, {"at": self._now(), "v": value})

    def get_meta(self, name: str) -> Any:
        return self._read("m_" + name)

    def set_meta(self, name: str, value: Any) -> None:
        self._write("m_" + name, value)

    def clear(self) -> None:
        """Drop every cached result and static file (meta files are kept)."""
        with self._lock:
            if self.dir is None:
                for k in [k for k in self._mem if not k.startswith("m_")]:
                    del self._mem[k]
                return
            try:
                for p in self.dir.glob("*.json"):
                    if not p.name.startswith("m_"):
                        p.unlink(missing_ok=True)
            except OSError as e:
                log.warning("meta cache clear failed: %s", e)
