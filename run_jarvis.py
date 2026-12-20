from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def _self_test() -> int:
    import certifi

    os.environ.setdefault("SSL_CERT_FILE", certifi.where())

    import edge_tts  # noqa: F401
    import httpx  # noqa: F401
    import miniaudio  # noqa: F401
    import piper_tts  # noqa: F401
    import pyaudiowpatch  # noqa: F401
    import vosk  # noqa: F401

    espeak_dir = Path(piper_tts.__file__).resolve().parent / "espeak-ng-data"
    assert espeak_dir.is_dir(), f"Missing espeak-ng-data at {espeak_dir}"

    from jarvis import diagnostics, dota_kb, http_server, state as state_mod

    assert "gsk_***REDACTED***" in diagnostics.redact_secrets("key=gsk_ABCDEF1234567890")
    assert "AIza***REDACTED***" in diagnostics.redact_secrets("k=AIzaSyTestKey123456")
    kb = dota_kb.load_kb()
    assert len(kb.get("heroes") or {}) >= 120, "Missing Dota 2 heroes KB"
    assert len(kb.get("items") or {}) >= 180, "Missing Dota 2 items KB"
    s = state_mod.JarvisState()
    s.update_from_lua({"wake_silence_sec": 1.8})
    assert abs(s.get_wake_silence_sec() - 1.8) < 1e-6
    srv = http_server.create_http_server("127.0.0.1", 0, s)
    srv.server_close()
    print("SELF_TEST_OK")
    return 0


def main() -> None:
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())

    from jarvis.main import main as run_server

    try:
        run_server()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        if getattr(sys, "frozen", False):
            try:
                from jarvis.config import settings
                from jarvis.i18n import tr
                input("\n" + tr("press_enter", settings.language))
            except (EOFError, RuntimeError, OSError):
                pass
        raise SystemExit(1)


if __name__ == "__main__":
    main()
