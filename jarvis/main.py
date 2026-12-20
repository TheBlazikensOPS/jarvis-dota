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
from jarvis.config import LOGS_DIR, META_DIR, settings
from jarvis.diagnostics import DiagnosticsManager
from jarvis.http_server import create_http_server
from jarvis.i18n import tr
from jarvis.installer import run_first_time_setup
from jarvis.key_setup import offer_key
from jarvis.llm_client import LLMClient
from jarvis.meta.service import MetaService
from jarvis.meta.stratz import HttpProxyClient
from jarvis.state import JarvisState
from jarvis.updater import ExeUpdater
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
    setup = run_first_time_setup()
    for err in setup.errors:
        log.warning("Setup: %s", err)

    state = JarvisState()
    state.lang = setup.lang
    speaker = JarvisSpeaker(state)
    loopback = TeammateAudioBuffer(state)
    llm = LLMClient()
    proxy = HttpProxyClient(settings.proxy_url, llm.http, llm.proxy_headers()) if settings.proxy_url else None
    meta = MetaService.from_env(cache_dir=META_DIR, proxy=proxy, http_client=llm.http)
    meta.prefetch_popular_async()
    updater = ExeUpdater(state, llm.http)
    updater.start_background()

    mic_holder: dict[str, MicListener] = {}
    brain = JarvisBrain(
        state,
        speaker,
        loopback,
        diagnostics=diagnostics,
        llm=llm,
        key_prompt=offer_key,
        local_stt=lambda wav, lang: mic_holder["mic"].transcribe_local(wav, lang),
        meta=meta,
        open_listen_window=lambda sec: mic_holder["mic"].open_listen_window(sec),
    )
    brain.warmup_async()

    def _on_wake_state(ready: bool, lang: str) -> None:
        speaker.speak_async(tr("wake_ready" if ready else "wake_unavailable", lang))

    mic = MicListener(
        state=state,
        on_utterance=brain.handle_utterance,
        on_interrupt=speaker.stop,
        on_wake_state_changed=_on_wake_state,
    )
    mic_holder["mic"] = mic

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
            speaker.speak_async(tr("report_saved", state.get_lang(), name=report_path.stem), title=tr("report_title", state.get_lang()))
        except Exception as exc:
            log.warning("Failed to save bug report: %s", exc)

    state.on_test_voice = speaker.speak_test
    state.on_lua_logs = diagnostics.append_lua_logs
    state.on_bug_report = _handle_bug_report
    state.on_open_logs = diagnostics.open_logs_folder
    threading.Thread(target=speaker.preload_default_voice, name="jarvis-preload", daemon=True).start()

    try:
        server = create_http_server("127.0.0.1", settings.port, state)
    except OSError:
        print(tr("bind_error", state.get_lang(), port=settings.port))
        raise SystemExit(1) from None

    threading.Thread(target=server.serve_forever, name="jarvis-http", daemon=True).start()
    loopback.start()
    mic.start()

    time.sleep(1.2)
    print("=" * 56)
    lang = state.get_lang()
    print(f"  J.A.R.V.I.S. v{__version__} - " + tr("startup", lang))
    print("=" * 56)
    print(f"  HTTP 127.0.0.1:{settings.port}")
    print(tr("lua_connected" if state.lua_session() else "lua_wait", lang))
    print(tr("own_keys" if settings.has_own_key else "shared_keys", lang))
    print(tr("console_info", lang, language=lang, logs=LOGS_DIR))
    print("=" * 56)

    try:
        connected = bool(state.lua_session())
        while True:
            time.sleep(0.25)
            active = bool(state.lua_session())
            if active != connected:
                connected = active
                print(tr("lua_connected" if active else "lua_wait", state.get_lang()))
    except KeyboardInterrupt:
        print(tr("shutdown", state.get_lang()))
    finally:
        mic.stop()
        loopback.stop()
        speaker.stop()
        server.shutdown()
        updater.stop_background()
        updater.apply_on_exit()


if __name__ == "__main__":
    main()
