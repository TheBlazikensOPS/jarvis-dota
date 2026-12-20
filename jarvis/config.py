from __future__ import annotations

import os
import sys
import uuid
import json
from pathlib import Path

from dotenv import load_dotenv

IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
PROJECT_DIR = APP_DIR


def _default_data_dir() -> Path:
    override = os.environ.get("JARVIS_HOME", "").strip()
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "JarvisVoice"
    return Path.home() / ".local" / "share" / "JarvisVoice"


DATA_DIR = _default_data_dir()
ENV_PATH = DATA_DIR / ".env"
INSTALL_JSON = DATA_DIR / "install.json"
MODELS_DIR = DATA_DIR / "models"
META_DIR = DATA_DIR / "meta"
LOGS_DIR = DATA_DIR / "logs"
QUEUE_PREFS_PATH = DATA_DIR / "queue_prefs.json"

SUPPORTED_LANGS = ("ru", "en")
DEFAULT_LANG = "ru"

DEFAULT_PROXY_URL = "https://jarvis-proxy.theblazikensops.workers.dev"
PROXY_URL_UNVERIFIED = False

VOSK_MODELS: dict[str, tuple[str, str]] = {
    "ru": ("vosk-model-small-ru-0.22", "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip"),
    "en": ("vosk-model-small-en-us-0.15", "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"),
}

DEFAULT_GEMINI_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
)
DEFAULT_GROQ_MODELS = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
)

GROQ_KEYS_URL = "https://console.groq.com/keys"
GEMINI_KEYS_URL = "https://aistudio.google.com/apikey"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/openai/models"


def reload_settings() -> None:
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=True)


def normalize_lang(value: object) -> str:
    low = str(value or "").strip().lower()
    return low if low in SUPPORTED_LANGS else DEFAULT_LANG


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def get_install_id() -> str:
    data = {}
    try:
        data = json.loads(INSTALL_JSON.read_text(encoding="utf-8"))
        value = str(data.get("install_id", ""))
        if uuid.UUID(value).version == 4 and str(uuid.UUID(value)) == value.lower():
            return value.lower()
    except Exception:
        pass
    new_id = str(uuid.uuid4())
    try:
        INSTALL_JSON.parent.mkdir(parents=True, exist_ok=True)
        if not isinstance(data, dict):
            data = {}
        data["install_id"] = new_id
        INSTALL_JSON.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass
    return new_id


reload_settings()


class Settings:
    @property
    def groq_api_key(self) -> str:
        return os.getenv("GROQ_API_KEY", "").strip()

    @property
    def gemini_api_key(self) -> str:
        return os.getenv("GEMINI_API_KEY", "").strip()

    @property
    def openrouter_api_key(self) -> str:
        return os.getenv("OPENROUTER_API_KEY", "").strip()

    @property
    def has_own_key(self) -> bool:
        return bool(self.groq_api_key or self.gemini_api_key)

    @property
    def proxy_url(self) -> str:
        return os.getenv("JARVIS_PROXY_URL", DEFAULT_PROXY_URL).strip().rstrip("/")

    @property
    def use_proxy(self) -> bool:
        if not self.proxy_url:
            return False
        return not self.has_own_key

    @property
    def llm_provider(self) -> str:
        value = os.getenv("LLM_PROVIDER", "auto").strip().lower()
        return value if value in {"auto", "groq"} else "auto"

    @property
    def gemini_models(self) -> tuple[str, ...]:
        raw = os.getenv("GEMINI_MODELS", "").strip()
        custom = tuple(m.strip() for m in raw.split(",") if m.strip())
        return custom or DEFAULT_GEMINI_MODELS

    @property
    def port(self) -> int:
        return _int("JARVIS_PORT", 8765, 1024, 65535)

    @property
    def language(self) -> str:
        return normalize_lang(os.getenv("JARVIS_LANG", DEFAULT_LANG))

    @property
    def wake_word(self) -> str:
        return os.getenv("WAKE_WORD", "").strip().lower()

    @property
    def loopback_seconds(self) -> int:
        return _int("LOOPBACK_SECONDS", 16, 5, 30)

    @property
    def auto_update_exe(self) -> bool:
        return _flag("AUTO_UPDATE_EXE", True)

    @property
    def experimental_queue(self) -> bool:
        return _flag("JARVIS_EXPERIMENTAL_QUEUE", False)

    @property
    def umbrella_dir(self) -> str:
        return os.getenv("JARVIS_UMBRELLA_DIR", "").strip()


settings = Settings()


def vosk_model_dir(lang: str) -> Path:
    return MODELS_DIR / VOSK_MODELS[normalize_lang(lang)][0]


def vosk_model_url(lang: str) -> str:
    return VOSK_MODELS[normalize_lang(lang)][1]
