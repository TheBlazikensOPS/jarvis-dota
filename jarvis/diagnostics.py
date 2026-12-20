from __future__ import annotations

import json
import logging
import platform
import re
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from jarvis import __version__
from jarvis.config import IS_FROZEN, LOGS_DIR, settings

SECRET_RE = re.compile(r"\b(gsk_|sk-or-|sk-|AIza)[A-Za-z0-9_-]{6,}")


def redact_secrets(text: str) -> str:
    return SECRET_RE.sub(r"\1***REDACTED***", text)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


class MemoryRingHandler(logging.Handler):
    def __init__(self, maxlen: int = 250) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._lines: deque[str] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            with self._lock:
                self._lines.append(line)
        except Exception:
            pass

    def dump(self, limit: int = 200) -> list[str]:
        with self._lock:
            items = list(self._lines)
        return items[-limit:]


class DiagnosticsManager:
    """Manages rotating logs, Lua flight-recorder lines, timing telemetry, and 1-click bug reports."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lua_logs: deque[str] = deque(maxlen=400)
        self._ring_handler: MemoryRingHandler | None = None
        self._lua_logger = logging.getLogger("jarvis.lua")
        self._last_timing: dict[str, Any] = {}
        self.latest_report_path: Path | None = None

    def setup_logging(self) -> None:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        root = logging.getLogger()
        fmt = RedactingFormatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )

        # Ensure console handlers also redact secrets
        for handler in root.handlers:
            handler.setFormatter(fmt)

        if self._ring_handler is None:
            self._ring_handler = MemoryRingHandler(maxlen=250)
            self._ring_handler.setFormatter(fmt)
            root.addHandler(self._ring_handler)

            file_handler = RotatingFileHandler(
                LOGS_DIR / "jarvis.log",
                maxBytes=2_000_000,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(fmt)
            root.addHandler(file_handler)

    def append_lua_logs(self, lines: list[Any]) -> None:
        if not lines:
            return
        cleaned: list[str] = []
        for item in lines:
            s = redact_secrets(str(item).strip())
            if s:
                cleaned.append(s)
        if not cleaned:
            return
        with self._lock:
            for s in cleaned:
                self._lua_logs.append(s)
        for s in cleaned:
            self._lua_logger.info("%s", s)

    def record_timing(self, stt_s: float, llm_s: float, model_used: str = "") -> None:
        with self._lock:
            self._last_timing = {
                "stt_s": round(stt_s, 3),
                "llm_s": round(llm_s, 3),
                "model": model_used,
                "at": datetime.now().strftime("%H:%M:%S"),
            }

    def open_logs_folder(self, select_file: Path | None = None) -> None:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        target = select_file if (select_file and select_file.exists()) else self.latest_report_path
        try:
            if target and target.exists():
                subprocess.Popen(["explorer.exe", f"/select,{target}"])
            else:
                subprocess.Popen(["explorer.exe", str(LOGS_DIR)])
        except Exception:
            pass

    def create_bug_report(
        self,
        trigger: str,
        comment: str,
        lua_snapshot: dict[str, Any] | None,
        state: Any,
        mic_name: str,
        loopback_name: str,
        reveal_in_explorer: bool = False,
    ) -> Path:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_path = LOGS_DIR / f"bugreport_{stamp}.txt"

        snap = lua_snapshot if isinstance(lua_snapshot, dict) else {}
        voice_id, voice_speed, voice_pitch = state.get_voice_settings()
        ptt, wake_on, spy_on = state.get_flags()
        with self._lock:
            timing = dict(self._last_timing)
            cached_lua_logs = list(self._lua_logs)

        py_logs = self._ring_handler.dump(200) if self._ring_handler else []
        snap_logs = snap.get("flight_logs")
        if isinstance(snap_logs, list) and snap_logs:
            lua_lines = [redact_secrets(str(x)) for x in snap_logs]
        else:
            lua_lines = cached_lua_logs

        sections: list[str] = [
            "================================================================",
            "  J.A.R.V.I.S. DOTA 2 - DIAGNOSTIC BUG REPORT",
            "================================================================",
            f"Timestamp       : {datetime.now().isoformat(timespec='seconds')}",
            f"Trigger         : {trigger}",
            f"Comment         : {redact_secrets(comment or '-')}",
            f"Server Version  : v{__version__} (frozen={IS_FROZEN})",
            f"Lua Version     : v{snap.get('lua_version', '?')}",
            f"OS / Python     : {platform.platform()} | Python {platform.python_version()}",
            "",
            "--- AUDIO & AI STATUS ---",
            f"Microphone      : {mic_name}",
            f"WASAPI Loopback : {loopback_name}",
            f"Voice Preset    : {voice_id} (speed={voice_speed:+d}%, pitch={voice_pitch:+d}Hz)",
            f"Flags           : ptt={ptt}, wake_word={wake_on}, voice_spy={spy_on}",
            f"LLM Mode        : {'own key' if settings.has_own_key else 'shared proxy'}",
            f"Groq Key        : {'configured' if settings.groq_api_key else 'not set'}",
            f"Gemini Key      : {'configured' if settings.gemini_api_key else 'not set'}",
            f"LLM Provider    : {settings.llm_provider}",
            f"Last Timing     : {json.dumps(timing, ensure_ascii=False) if timing else 'none'}",
            "",
            "--- DOTA 2 SNAPSHOT ---",
            f"In Game         : {snap.get('in_game', state.in_game)}",
            f"Map / Dota Time : {snap.get('map', '-')} | {snap.get('dota_time', '-')}",
            f"Hero            : {snap.get('hero', 'menu')} (lvl {snap.get('level', 0)}, alive={snap.get('alive', '-')}, chan={snap.get('channeling', '-')})",
            f"HP / MP / Pos   : {snap.get('hp', '-')} / {snap.get('mp', '-')} | {snap.get('pos', '-')}",
            f"Items           : {json.dumps(snap.get('items', []), ensure_ascii=False)}",
            f"Modifiers       : {json.dumps(snap.get('modifiers', []), ensure_ascii=False)}",
            f"Stacker State   : {json.dumps(snap.get('stack', {}), ensure_ascii=False)}",
            f"Menu Settings   : {json.dumps(snap.get('menu', {}), ensure_ascii=False)}",
            "",
            f"--- LUA FLIGHT RECORDER ({len(lua_lines)} lines, last ~90s) ---",
        ]
        sections.extend(lua_lines if lua_lines else ["(no Lua flight logs recorded yet)"])
        sections.append("")
        sections.append(f"--- PYTHON SERVER LOGS ({len(py_logs)} lines) ---")
        sections.extend(py_logs if py_logs else ["(no Python log lines)"])
        sections.append("")

        content = redact_secrets("\n".join(sections))
        report_path.write_text(content, encoding="utf-8")
        self.latest_report_path = report_path
        if reveal_in_explorer:
            self.open_logs_folder(select_file=report_path)
        return report_path
