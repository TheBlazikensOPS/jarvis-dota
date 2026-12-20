from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable

from jarvis import __version__
from jarvis.config import DEFAULT_LANG, normalize_lang


LUA_TIMEOUT = 3.5


class JarvisState:
    """Thread-safe shared state between HTTP bridge, audio threads, TTS, and LLM."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._deadline = 0.0
        self._session = 0
        self.on_disconnect: Callable[[], None] | None = None
        self._lock = threading.Lock()
        self.status: str = "idle"
        self.title: str = "J.A.R.V.I.S."
        self.subtitle: str = ""
        self.audio_level: float = 0.0
        self.last_reply_time: float = 0.0

        self.ptt: bool = False
        self.ptt_changed_event = threading.Event()
        self.wake_enabled: bool = True
        self.wake_silence_sec: float = 1.4
        self.voice_spy_enabled: bool = True
        self.voice_id: str = "piper_dmitri"
        self.voice_speed: int = 10
        self.voice_pitch: int = -4
        self.last_test_voice_seq: int = 0
        self.on_test_voice: Callable[[], None] | None = None

        self.last_bug_seq: int = 0
        self.last_open_logs_seq: int = 0
        self.last_bug_file: str = ""
        self.on_lua_logs: Callable[[list[Any]], None] | None = None
        self.on_bug_report: Callable[[dict[str, Any]], None] | None = None
        self.on_open_logs: Callable[[], None] | None = None

        self.in_game: bool = False
        self.game: dict[str, Any] = {}
        self.menu: dict[str, Any] = {}
        self.lang: str = DEFAULT_LANG
        self.lua_version: str = ""
        self.on_match_result: Callable[[dict[str, Any]], None] | None = None
        self._last_result_seq: int | None = None
        self.last_lua_ping: float = 0.0

        self.tts_active: bool = False
        self.tts_end_time: float = 0.0

        self._next_cmd_id: int = 1
        self._commands: list[dict[str, Any]] = []
        self._history: deque[dict[str, str]] = deque(maxlen=12)

    def set_hud(
        self,
        status: str | None = None,
        title: str | None = None,
        subtitle: str | None = None,
        audio_level: float | None = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self.status = status
            if title is not None:
                self.title = title
            if subtitle is not None:
                self.subtitle = subtitle
            if audio_level is not None:
                self.audio_level = max(0.0, min(1.0, float(audio_level)))

    def set_audio_level(self, level: float) -> None:
        with self._lock:
            self.audio_level = max(0.0, min(1.0, float(level)))

    def set_last_bug_file(self, filename: str) -> None:
        with self._lock:
            self.last_bug_file = filename

    def set_tts_active(self, active: bool) -> None:
        with self._lock:
            self.tts_active = active
            if not active:
                self.tts_end_time = time.time()
                self.audio_level = 0.0

    def is_tts_muted_window(self) -> bool:
        with self._lock:
            if self.tts_active:
                return True
            return (time.time() - self.tts_end_time) < 0.35

    def get_voice_settings(self) -> tuple[str, int, int]:
        with self._lock:
            return self.voice_id, self.voice_speed, self.voice_pitch

    def get_wake_silence_sec(self) -> float:
        with self._lock:
            return self.wake_silence_sec

    def _expire_locked(self, now: float) -> None:
        if not self._deadline or now < self._deadline:
            return
        self._deadline = self.last_lua_ping = 0.0
        self.ptt = self.in_game = False
        self.game, self.menu = {}, {}
        self._last_result_seq = None
        self._commands.clear()
        self._history.clear()
        self.status, self.subtitle, self.audio_level = "idle", "", 0.0
        # The callback only cancels pending work. It must not re-enter state.
        if self.on_disconnect:
            self.on_disconnect()

    def lua_session(self) -> int:
        with self._lock:
            self._expire_locked(self._clock())
            return self._session if self._deadline else 0

    def update_from_lua(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        trigger_test = False
        trigger_open_logs = False
        bug_payload: dict[str, Any] | None = None
        lua_logs = payload.get("lua_logs")

        with self._lock:
            tick = self._clock()
            self._expire_locked(tick)
            new_ptt = bool(payload.get("ptt", False))
            if new_ptt != self.ptt:
                self.ptt = new_ptt
                self.ptt_changed_event.set()

            if "wake_enabled" in payload:
                self.wake_enabled = bool(payload["wake_enabled"])
            if "wake_silence_sec" in payload:
                try:
                    self.wake_silence_sec = max(0.8, min(2.8, float(payload["wake_silence_sec"])))
                except (TypeError, ValueError):
                    pass
            if "voice_spy_enabled" in payload:
                self.voice_spy_enabled = bool(payload["voice_spy_enabled"])
            if "voice_id" in payload and payload["voice_id"]:
                self.voice_id = str(payload["voice_id"])
            if "voice_speed" in payload:
                self.voice_speed = max(-20, min(40, int(payload["voice_speed"])))
            if "voice_pitch" in payload:
                self.voice_pitch = max(-15, min(15, int(payload["voice_pitch"])))

            test_seq = int(payload.get("test_voice_seq", 0) or 0)
            if test_seq > self.last_test_voice_seq:
                self.last_test_voice_seq = test_seq
                trigger_test = True

            open_seq = int(payload.get("open_logs_seq", 0) or 0)
            if open_seq > self.last_open_logs_seq:
                self.last_open_logs_seq = open_seq
                trigger_open_logs = True

            raw_bug = payload.get("bug_report")
            if isinstance(raw_bug, dict):
                bseq = int(raw_bug.get("seq", 0) or 0)
                if bseq > self.last_bug_seq:
                    self.last_bug_seq = bseq
                    bug_payload = dict(raw_bug)

            if "lang" in payload:
                self.lang = normalize_lang(payload["lang"])
            if "lua_version" in payload:
                self.lua_version = str(payload["lua_version"] or "")

            self.in_game = bool(payload.get("in_game", False))
            game_data = payload.get("game")
            self.game = game_data if isinstance(game_data, dict) else {}
            menu_data = self.game.get("menu")
            self.menu = dict(menu_data) if isinstance(menu_data, dict) else {}
            if isinstance(menu_data, dict) and isinstance(payload.get("in_game"), bool):
                if not self._deadline:
                    self._session += 1
                self._deadline = tick + LUA_TIMEOUT
                self.last_lua_ping = now
            result_event = self._detect_match_result()

            last_ack = int(payload.get("last_ack_id", 0) or 0)
            if last_ack > 0 and self._commands:
                self._commands = [c for c in self._commands if c["id"] > last_ack]

            resp = {
                "ok": True,
                "server_version": __version__,
                "status": self.status,
                "title": self.title,
                "subtitle": self.subtitle,
                "audio_level": round(self.audio_level, 3),
                "last_bug_file": self.last_bug_file,
                "commands": list(self._commands),
            }
            cb_test = self.on_test_voice
            cb_logs = self.on_lua_logs
            cb_bug = self.on_bug_report
            cb_open = self.on_open_logs
            cb_result = self.on_match_result

        if result_event is not None and cb_result is not None:
            threading.Thread(target=cb_result, args=(result_event,), name="jarvis-match-result", daemon=True).start()
        if isinstance(lua_logs, list) and lua_logs and cb_logs is not None:
            cb_logs(lua_logs)
        if bug_payload is not None and cb_bug is not None:
            threading.Thread(target=cb_bug, args=(bug_payload,), name="jarvis-bug-report", daemon=True).start()
        if trigger_open_logs and cb_open is not None:
            threading.Thread(target=cb_open, name="jarvis-open-logs", daemon=True).start()
        if trigger_test and cb_test is not None:
            threading.Thread(target=cb_test, name="jarvis-test-voice", daemon=True).start()
        return resp

    def _detect_match_result(self) -> dict[str, Any] | None:
        raw = self.menu.get("result_seq")
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            return None
        seq = int(raw)
        previous = self._last_result_seq
        self._last_result_seq = seq
        if previous is None or seq <= previous:
            return None
        return {
            "seq": seq,
            "action": str(self.menu.get("last_action") or ""),
            "result": str(self.menu.get("last_result") or ""),
            "reason": str(self.menu.get("last_reason") or ""),
        }

    def get_lang(self) -> str:
        with self._lock:
            return self.lang

    def enqueue_command(self, cmd: dict[str, Any]) -> int:
        with self._lock:
            self._expire_locked(self._clock())
            if not self._deadline:
                return 0
            cmd_id = self._next_cmd_id
            self._next_cmd_id += 1
            entry = dict(cmd)
            entry["id"] = cmd_id
            self._commands.append(entry)
            if len(self._commands) > 16:
                self._commands = self._commands[-16:]
            return cmd_id

    def get_game_snapshot(self) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            self._expire_locked(self._clock())
            return self.in_game, dict(self.game)

    def get_menu_snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._expire_locked(self._clock())
            return dict(self.menu)

    def get_flags(self) -> tuple[bool, bool, bool]:
        with self._lock:
            self._expire_locked(self._clock())
            if not self._deadline:
                return False, False, False
            return self.ptt, self.wake_enabled, self.voice_spy_enabled

    def add_history(self, role: str, content: str) -> None:
        with self._lock:
            self._history.append({"role": role, "content": content})

    def get_history(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self._history)
