"""Interactive, optional provider setup after a shared proxy failure."""
import getpass
import os
import re
import sys
import threading
import warnings
import webbrowser

from dotenv import set_key

from jarvis import config
from jarvis.i18n import tr

_prompt = threading.Lock()


def save_key(value: str) -> None:
    if not re.fullmatch(r"(?:gsk_|AIza)[A-Za-z0-9_-]{16,200}", value):
        raise ValueError("invalid format")
    name = "GROQ_API_KEY" if value.startswith("gsk_") else "GEMINI_API_KEY"
    config.ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not set_key(str(config.ENV_PATH), name, value)[0]:
        raise OSError("dotenv")
    os.environ[name] = value


def _prompt_once(lang: str) -> None:
    try:
        for url in (config.GROQ_KEYS_URL, config.GEMINI_KEYS_URL):
            print(url)
            try:
                webbrowser.open(url)
            except (OSError, webbrowser.Error):
                pass
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                key = getpass.getpass(tr("key_input" if url == config.GROQ_KEYS_URL else "gemini_input", lang)).strip()
            if key == "2" and url == config.GROQ_KEYS_URL:
                continue
            if key:
                save_key(key)
                print(tr("key_saved", lang))
            break
    except (EOFError, KeyboardInterrupt, OSError, ValueError, getpass.GetPassWarning):
        print(tr("key_failed", lang))
    finally:
        _prompt.release()


def offer_key(lang: str) -> None:
    if sys.stdin and sys.stdin.isatty() and _prompt.acquire(blocking=False):
        threading.Thread(target=_prompt_once, args=(lang,), daemon=True, name="jarvis-key").start()
