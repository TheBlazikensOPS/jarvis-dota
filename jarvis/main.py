from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any

import certifi

os.environ.setdefault("SSL_CERT_FILE", certifi.where())

from jarvis import __version__
from jarvis.audio_io import MicListener, TeammateAudioBuffer
from jarvis.brain import JarvisBrain
from jarvis.config import ensure_api_key, ensure_gemini_key, settings
from jarvis.diagnostics import LOGS_DIR, DiagnosticsManager
from jarvis.http_server import create_http_server
from jarvis.installer import (
    auto_install_lua_script,
    check_github_updates_async,
    ensure_first_run_models,
)
from jarvis.state import JarvisState
from jarvis.tts import JarvisSpeaker

log = logging.getLogger("jarvis.main")


def configure_logging(diagnostics: DiagnosticsManager) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    diagnostics.setup_logging()


def main() -> None:
    diagnostics = DiagnosticsManager()
    configure_logging(diagnostics)
    auto_install_lua_script()
    ensure_api_key()
    ensure_gemini_key()
    ensure_first_run_models()
    check_github_updates_async()

    state = JarvisState()
    speaker = JarvisSpeaker(state)
    loopback = TeammateAudioBuffer(state)
    brain = JarvisBrain(state, speaker, loopback, diagnostics=diagnostics)
    brain.warmup_async()
    mic = MicListener(
        state=state,
        on_utterance=brain.handle_utterance,
        on_interrupt=speaker.stop,
    )

    def _handle_bug_report(payload: dict[str, Any]) -> None:
        try:
            report_path = diagnostics.create_bug_report(
                trigger=str(payload.get("trigger") or "keybind"),
                comment=str(payload.get("comment") or ""),
                lua_snapshot=payload,
                state=state,
                mic_name=mic.mic_name,
                loopback_name=loopback.device_name,
                reveal_in_explorer=bool(payload.get("reveal", True)),
            )
            state.set_last_bug_file(report_path.name)
            log.info("Bug report saved: %s", report_path)
            speaker.speak_async(f"Отчёт сохранён в файл {report_path.stem}, сэр.", title="Баг-репорт")
        except Exception as exc:
            log.warning("Failed to save bug report: %s", exc)

    state.on_test_voice = speaker.speak_test
    state.on_lua_logs = diagnostics.append_lua_logs
    state.on_bug_report = _handle_bug_report
    state.on_open_logs = diagnostics.open_logs_folder
    threading.Thread(target=speaker.preload_default_voice, name="jarvis-preload", daemon=True).start()

    try:
        server = create_http_server("127.0.0.1", settings.port, state)
    except OSError as exc:
        print(f"[J.A.R.V.I.S.] Ошибка запуска на 127.0.0.1:{settings.port}: {exc}")
        raise SystemExit(1) from None

    threading.Thread(target=server.serve_forever, name="jarvis-http", daemon=True).start()
    loopback.start()
    mic.start()

    time.sleep(1.2)
    print("=" * 56)
    print(f"  J.A.R.V.I.S. v{__version__} - Голосовой ассистент для Dota 2")
    print("=" * 56)
    print(f"  HTTP мост      : http://127.0.0.1:{settings.port}")
    print(f"  Wake Word      : «{settings.wake_word}» ({'готово' if mic.wake_ready else 'только Push-to-Talk'})")
    print(f"  Микрофон       : {mic.mic_name}")
    print(f"  Войс-буфер 16с : {loopback.device_name}")
    print("  Голос TTS      : Выбирается в меню Umbrella (8 голосов)")
    print(f"  Логи и отчёты  : {LOGS_DIR}")
    print(f"  Groq API       : {'OK' if settings.groq_api_key else 'НЕ ЗАДАН (.env)'}")
    print(f"  Gemini API     : {'OK' if settings.gemini_api_key else 'не задан (необязательно, но умнее)'}")
    print("  Закройте окно или нажмите Ctrl+C для выхода.")
    print("=" * 56)

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n[J.A.R.V.I.S.] Отключение систем...")
    finally:
        mic.stop()
        loopback.stop()
        speaker.stop()
        server.shutdown()


if __name__ == "__main__":
    main()
