from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path

import httpx
from dotenv import load_dotenv, set_key

IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))

PROJECT_DIR = APP_DIR
ENV_PATH = APP_DIR / ".env"
MODELS_DIR = APP_DIR / "models"
VOSK_MODEL_DIR = MODELS_DIR / "vosk-model-small-ru-0.22"
VOSK_MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip"


DEFAULT_GEMINI_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
)

GEMINI_KEYS_URL = "https://aistudio.google.com/apikey"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/openai/models"


def reload_settings() -> None:
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=True)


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
        try:
            return int(os.getenv("JARVIS_PORT", "8765"))
        except ValueError:
            return 8765

    @property
    def wake_word(self) -> str:
        return os.getenv("WAKE_WORD", "джарвис").strip().lower() or "джарвис"

    @property
    def tts_voice(self) -> str:
        return os.getenv("TTS_VOICE", "ru-RU-DmitryNeural").strip() or "ru-RU-DmitryNeural"

    @property
    def tts_rate(self) -> str:
        return os.getenv("TTS_RATE", "+8%").strip() or "+8%"

    @property
    def tts_pitch(self) -> str:
        return os.getenv("TTS_PITCH", "-4Hz").strip() or "-4Hz"

    @property
    def loopback_seconds(self) -> int:
        try:
            return max(5, min(30, int(os.getenv("LOOPBACK_SECONDS", "16"))))
        except ValueError:
            return 16


settings = Settings()


def _validate_groq_key(key: str) -> tuple[bool, str]:
    try:
        resp = httpx.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=6.0,
        )
        if resp.status_code == 200:
            return True, ""
        if resp.status_code == 401:
            return False, "Ключ отклонён сервером Groq (HTTP 401). Проверьте, что скопировали весь ключ gsk_..."
        return True, f"Сервер ответил HTTP {resp.status_code}, но ключ сохранён."
    except Exception:
        return True, "Не удалось проверить ключ онлайн, сохраняю как есть."


def ensure_api_key() -> None:
    if settings.groq_api_key or settings.gemini_api_key or settings.openrouter_api_key:
        return
    if not sys.stdin.isatty():
        return

    print("\n" + "=" * 60)
    print("  ПЕРВЫЙ ЗАПУСК: нужен бесплатный ключ Groq API")
    print("=" * 60)
    print("  1. Откройте сайт: https://console.groq.com/keys")
    print("  2. Войдите через Google и нажмите 'Create API Key'")
    print("  3. Скопируйте ключ (начинается с gsk_...)")
    print("=" * 60)

    while True:
        try:
            entered = input("\nНажмите Enter, чтобы открыть сайт Groq в браузере (или сразу вставьте ключ gsk_...): ").strip()
        except EOFError:
            return

        if not entered:
            try:
                webbrowser.open("https://console.groq.com/keys")
            except Exception:
                pass
            try:
                entered = input("Вставьте скопированный ключ gsk_... и нажмите Enter: ").strip()
            except EOFError:
                return

        if not entered:
            print("[J.A.R.V.I.S.] Ключ не введён. Попробуйте ещё раз.")
            continue

        ok, msg = _validate_groq_key(entered)
        if not ok:
            print(f"[J.A.R.V.I.S.] {msg}")
            continue

        if msg:
            print(f"[J.A.R.V.I.S.] {msg}")

        if not ENV_PATH.exists():
            ENV_PATH.write_text(
                "GROQ_API_KEY=\nJARVIS_PORT=8765\nWAKE_WORD=джарвис\nLOOPBACK_SECONDS=16\n",
                encoding="utf-8",
            )
        set_key(str(ENV_PATH), "GROQ_API_KEY", entered, quote_mode="never")
        reload_settings()
        print("[J.A.R.V.I.S.] Ключ проверен и сохранён в .env!\n")
        return


def _validate_gemini_key(key: str) -> tuple[bool, str]:
    try:
        resp = httpx.get(
            GEMINI_MODELS_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=8.0,
        )
        if resp.status_code == 200:
            return True, ""
        body = resp.text.lower()
        if "location" in body and "not supported" in body:
            return True, "Gemini недоступен в вашем регионе без VPN. Ключ сохранён, пока Джарвис будет отвечать через Groq."
        if resp.status_code in (400, 401, 403):
            return False, f"Ключ отклонён сервером Google (HTTP {resp.status_code}). Проверьте, что скопировали весь ключ AIza..."
        return True, f"Сервер ответил HTTP {resp.status_code}, но ключ сохранён."
    except Exception:
        return True, "Не удалось проверить ключ онлайн, сохраняю как есть."


def _ensure_env_file() -> None:
    if not ENV_PATH.exists():
        ENV_PATH.write_text(
            "GROQ_API_KEY=\nGEMINI_API_KEY=\nJARVIS_PORT=8765\nWAKE_WORD=джарвис\nLOOPBACK_SECONDS=16\n",
            encoding="utf-8",
        )


def ensure_gemini_key() -> None:
    if settings.gemini_api_key:
        return
    if os.getenv("GEMINI_PROMPTED", "").strip():
        return
    if not sys.stdin.isatty():
        return

    print("\n" + "=" * 60)
    print("  ДОПОЛНИТЕЛЬНО (по желанию): бесплатный ключ Gemini")
    print("=" * 60)
    print("  С ним Джарвис отвечает умнее и не упирается в лимиты Groq.")
    print("  Работает бесплатно, карта не нужна.")
    print(f"  1. Откройте {GEMINI_KEYS_URL}")
    print("  2. Войдите через Google и нажмите 'Create API key'")
    print("  3. Скопируйте ключ (начинается с AIza...)")
    print("  Если Gemini недоступен в вашей стране, нужен VPN, иначе пропустите.")
    print("=" * 60)

    _ensure_env_file()
    while True:
        try:
            entered = input("\nEnter = открыть сайт, вставьте ключ AIza... или введите 0, чтобы пропустить: ").strip()
        except EOFError:
            return

        if entered == "0":
            set_key(str(ENV_PATH), "GEMINI_PROMPTED", "1", quote_mode="never")
            reload_settings()
            print("[J.A.R.V.I.S.] Хорошо, работаем на Groq. Ключ Gemini можно добавить позже в файл .env (GEMINI_API_KEY).\n")
            return

        if not entered:
            try:
                webbrowser.open(GEMINI_KEYS_URL)
            except Exception:
                pass
            try:
                entered = input("Вставьте скопированный ключ AIza... и нажмите Enter (или 0, чтобы пропустить): ").strip()
            except EOFError:
                return
            if entered == "0":
                set_key(str(ENV_PATH), "GEMINI_PROMPTED", "1", quote_mode="never")
                reload_settings()
                print("[J.A.R.V.I.S.] Хорошо, работаем на Groq.\n")
                return

        if not entered:
            print("[J.A.R.V.I.S.] Ключ не введён. Попробуйте ещё раз.")
            continue

        ok, msg = _validate_gemini_key(entered)
        if not ok:
            print(f"[J.A.R.V.I.S.] {msg}")
            continue
        if msg:
            print(f"[J.A.R.V.I.S.] {msg}")

        set_key(str(ENV_PATH), "GEMINI_API_KEY", entered, quote_mode="never")
        set_key(str(ENV_PATH), "GEMINI_PROMPTED", "1", quote_mode="never")
        reload_settings()
        print("[J.A.R.V.I.S.] Ключ Gemini сохранён в .env!\n")
        return
