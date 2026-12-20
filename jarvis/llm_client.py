from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from jarvis import __version__
from jarvis.config import (
    DEFAULT_GROQ_MODELS,
    GEMINI_MODELS_URL,
    get_install_id,
    settings,
)

log = logging.getLogger("jarvis.llm")

GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
GEMINI_CHAT_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

DEFAULT_PROXY_MODELS = (
    "gemini-flash",
    "gemini-3.5-flash-lite",
    "gemini-flash-lite",
    "gpt-oss-120b",
    "gpt-oss-20b",
)
EXCLUDED_MODEL_PARTS = ("whisper", "orpheus", "guard", "safeguard", "embed", "tts", "compound")
LLM_TIMEOUT = httpx.Timeout(connect=3.0, read=4.8, write=4.5, pool=3.0)
STT_TIMEOUT = httpx.Timeout(connect=3.0, read=8.0, write=6.0, pool=3.0)
MAX_COOLDOWN_SEC = 6 * 3600.0
DEFAULT_RATE_COOLDOWN_SEC = 20.0
CONFIG_TTL_SEC = 3600.0

RETRY_DELAY_RE = re.compile(r'(?:retry in|try again in|retryDelay"\s*:\s*")\s*([\d.]+)\s*s', re.IGNORECASE)
LOCATION_BLOCK_RE = re.compile(r"location.{0,40}not supported|not available in your (?:country|region)", re.IGNORECASE)

WHISPER_HALLUCINATIONS = (
    "субтитры сделал",
    "продолжение следует",
    "спасибо за просмотр",
    "подписывайтесь на канал",
    "редактор субтитров",
    "dimatorzok",
    "thanks for watching",
    "subtitles by",
    "please subscribe",
)


class LLMUnavailable(Exception):
    def __init__(self, kind: str, scope: str | None = None, reset_at: int | None = None) -> None:
        super().__init__(kind)
        self.kind = kind
        self.scope = scope
        self.reset_at = reset_at


@dataclass
class ChatResult:
    parsed: dict[str, Any]
    model: str
    provider: str


def parse_json_reply(raw: str) -> dict[str, Any] | None:
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and "reply" in obj:
            obj.setdefault("commands", [])
            return obj
    except json.JSONDecodeError:
        found = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if found:
            try:
                obj = json.loads(found.group(0))
                if isinstance(obj, dict) and "reply" in obj:
                    obj.setdefault("commands", [])
                    return obj
            except json.JSONDecodeError:
                pass
        if text.startswith("{"):
            partial = re.search(r'"reply"\s*:\s*"((?:[^"\\]|\\.)*)', text)
            if partial:
                try:
                    reply = json.loads('"' + partial.group(1) + '"')
                except json.JSONDecodeError:
                    reply = partial.group(1)
                if reply.strip():
                    return {"reply": reply.strip()[:220], "commands": []}
            return None
    if text:
        return {"reply": text[:220], "commands": []}
    return None


def clean_transcript(text: str) -> str:
    text = text.strip()
    low = text.lower()
    if len(low) < 2 or any(h in low for h in WHISPER_HALLUCINATIONS):
        return ""
    return text


def payload_variants(kind: str, model: str, messages: list[dict[str, str]]) -> list[dict[str, Any]]:
    base: dict[str, Any] = {"model": model, "messages": messages}
    if kind == "gemini":
        base["max_tokens"] = 1200
    else:
        base["temperature"] = 0.45
        base["max_tokens"] = 650
    full = dict(base)
    if kind in ("gemini", "groq", "proxy"):
        full["response_format"] = {"type": "json_object"}
    if kind == "gemini" or "gpt-oss" in model or "qwen3" in model or "gemini" in model:
        full["reasoning_effort"] = "low"
    variants = [full]
    if "reasoning_effort" in full:
        no_reasoning = dict(full)
        no_reasoning.pop("reasoning_effort")
        variants.append(no_reasoning)
    if "response_format" in full:
        variants.append(dict(base))
    return variants


class LLMClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http or httpx.Client(timeout=18.0)
        self._clock = clock
        self._model_cooldowns: dict[str, float] = {}
        self._provider_cooldowns: dict[str, float] = {}
        self._proxy_models: list[str] = list(DEFAULT_PROXY_MODELS)
        self._config_at = -1e9
        self._cached_groq_models: list[str] | None = None
        self.last_model: str = ""

    def proxy_headers(self) -> dict[str, str]:
        return {"X-Jarvis-Install": get_install_id(), "X-Jarvis-Version": __version__}

    @property
    def http(self) -> httpx.Client:
        return self._http

    def uses_proxy_for_chat(self) -> bool:
        return not (settings.groq_api_key or settings.gemini_api_key) and bool(settings.proxy_url)

    def uses_proxy_for_stt(self) -> bool:
        return not settings.groq_api_key and bool(settings.proxy_url)

    def warmup_async(self) -> None:
        threading.Thread(target=self._warmup, name="jarvis-llm-warmup", daemon=True).start()

    def _warmup(self) -> None:
        if settings.proxy_url and (self.uses_proxy_for_chat() or self.uses_proxy_for_stt()):
            try:
                self._refresh_proxy_config()
            except Exception as exc:
                log.info("Proxy config warmup failed: %s", type(exc).__name__)
        if settings.groq_api_key:
            try:
                self._discover_groq_models()
            except Exception:
                pass
        if settings.gemini_api_key:
            self._probe_gemini()

    def _probe_gemini(self) -> None:
        try:
            resp = self._http.get(
                GEMINI_MODELS_URL,
                headers={"Authorization": f"Bearer {settings.gemini_api_key}"},
                timeout=4.0,
            )
            if resp.status_code in (401, 403) or LOCATION_BLOCK_RE.search(resp.text or ""):
                self._cool_provider("gemini", 3600.0)
                log.info("Gemini unavailable in current region or key (HTTP %d)", resp.status_code)
            elif resp.status_code == 200:
                data = resp.json().get("data", [])
                avail = {str(i.get("id") or "").removeprefix("models/") for i in data if isinstance(i, dict) and i.get("id")}
                if avail:
                    for model in settings.gemini_models:
                        if model not in avail:
                            self._cool_model(model, MAX_COOLDOWN_SEC)
        except Exception as exc:
            self._cool_provider("gemini", 300.0)
            log.info("Gemini endpoint unreachable at warmup (%s)", type(exc).__name__)

    def _refresh_proxy_config(self) -> None:
        resp = self._http.get(settings.proxy_url + "/v1/config", headers=self.proxy_headers(), timeout=4.0)
        if resp.status_code != 200:
            return
        data = resp.json()
        names = [str(m.get("name")) for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
        if names:
            self._proxy_models = names
        self._config_at = self._clock()

    def _is_cooling(self, provider: str, model: str) -> bool:
        now = self._clock()
        return now < self._provider_cooldowns.get(provider, 0.0) or now < self._model_cooldowns.get(model, 0.0)

    def _cool_model(self, model: str, seconds: float) -> None:
        self._model_cooldowns[model] = self._clock() + max(1.0, min(seconds, MAX_COOLDOWN_SEC))

    def _cool_provider(self, provider: str, seconds: float) -> None:
        self._provider_cooldowns[provider] = self._clock() + max(1.0, min(seconds, MAX_COOLDOWN_SEC))

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float:
        raw = resp.headers.get("retry-after", "")
        if raw:
            try:
                return float(raw)
            except ValueError:
                pass
        found = RETRY_DELAY_RE.search(resp.text or "")
        if found:
            try:
                return float(found.group(1))
            except ValueError:
                pass
        try:
            return float(resp.json().get("retry_after") or 0.0)
        except Exception:
            return 0.0

    @staticmethod
    def _error_body(resp: httpx.Response) -> dict[str, Any]:
        try:
            body = resp.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def _raise_for_proxy_error(self, resp: httpx.Response) -> None:
        body = self._error_body(resp)
        code = str(body.get("code") or "")
        if resp.status_code == 426 or code == "client_too_old":
            raise LLMUnavailable("too_old")
        if code == "kill_switch":
            raise LLMUnavailable("kill")
        if code == "quota_exceeded":
            reset = body.get("reset_at")
            raise LLMUnavailable("quota", body.get("scope"), int(reset) if isinstance(reset, (int, float)) else None)

    def _post_variants(
        self,
        url: str,
        headers: dict[str, str],
        kind: str,
        model: str,
        messages: list[dict[str, str]],
        proxy: bool,
    ) -> tuple[dict[str, Any] | None, int, float]:
        last_status = 0
        for payload in payload_variants(kind, model, messages):
            resp = self._http.post(url, headers=headers, json=payload, timeout=LLM_TIMEOUT)
            if proxy:
                self._raise_for_proxy_error(resp)
            if resp.status_code == 400:
                if LOCATION_BLOCK_RE.search(resp.text or ""):
                    return None, 403, 0.0
                code = str(self._error_body(resp).get("code") or "")
                if code in ("model_not_allowed", "bad_request") and proxy and "model" in code:
                    return None, 404, 0.0
                last_status = 400
                continue
            if resp.status_code != 200:
                return None, resp.status_code, self._retry_after(resp)
            content = resp.json()["choices"][0]["message"].get("content") or ""
            parsed = parse_json_reply(content)
            if parsed is not None:
                self.last_model = model
            return parsed, 200, 0.0
        return None, last_status or 400, 0.0

    def _register_failure(self, provider: str, model: str, status: int, wait: float) -> None:
        if status == 429:
            self._cool_model(model, wait if wait > 0 else DEFAULT_RATE_COOLDOWN_SEC)
        elif status == 404:
            self._cool_model(model, MAX_COOLDOWN_SEC)
        elif status in (401, 403):
            self._cool_provider(provider, 3600.0)
        else:
            self._cool_model(model, 15.0)

    def _chain(self) -> list[tuple[str, str, dict[str, str], str, str]]:
        if self.uses_proxy_for_chat():
            if self._clock() - self._config_at > CONFIG_TTL_SEC:
                try:
                    self._refresh_proxy_config()
                except Exception as exc:
                    self._config_at = self._clock() - CONFIG_TTL_SEC + 120.0
                    log.info("Proxy config unavailable (%s), using built-in model names", type(exc).__name__)
            url = settings.proxy_url + "/v1/chat"
            return [("proxy", url, self.proxy_headers(), m, "proxy") for m in self._proxy_models]
        gemini = [
            ("gemini", GEMINI_CHAT_URL, {"Authorization": f"Bearer {settings.gemini_api_key}"}, m, "gemini")
            for m in settings.gemini_models
        ] if settings.gemini_api_key else []
        groq = [
            ("groq", GROQ_CHAT_URL, {"Authorization": f"Bearer {settings.groq_api_key}"}, m, "groq")
            for m in DEFAULT_GROQ_MODELS
        ] if settings.groq_api_key else []
        chain = groq + gemini if settings.llm_provider == "groq" else gemini + groq
        if settings.openrouter_api_key:
            chain.append(
                (
                    "openrouter",
                    OPENROUTER_CHAT_URL,
                    {"Authorization": f"Bearer {settings.openrouter_api_key}"},
                    "meta-llama/llama-3.3-70b-instruct:free",
                    "openrouter",
                )
            )
        return chain

    def chat(self, messages: list[dict[str, str]]) -> ChatResult:
        chain = self._chain()
        if not chain:
            raise LLMUnavailable("down")
        candidates = chain
        skip_cooling = True
        if all(self._is_cooling(e[0], e[3]) for e in chain):
            candidates = [min(chain, key=lambda e: self._model_cooldowns.get(e[3], 0.0))]
            skip_cooling = False
        only_rate_limits = True
        saw_groq_not_found = False
        failures = 0
        for provider, url, headers, model, kind in candidates:
            if skip_cooling and self._is_cooling(provider, model):
                continue
            if failures:
                time.sleep(min(0.1 * 2 ** (failures - 1), 0.4))
            try:
                parsed, status, wait = self._post_variants(url, headers, kind, model, messages, provider == "proxy")
            except LLMUnavailable:
                raise
            except Exception as exc:
                log.warning("LLM %s error: %s", model, type(exc).__name__)
                failures = min(failures + 1, 3)
                if provider == "proxy" and failures >= 2 and isinstance(exc, httpx.TransportError):
                    raise LLMUnavailable("down") from None
                self._cool_model(model, 600.0 if provider != "proxy" else 15.0)
                only_rate_limits = False
                continue
            if parsed is not None:
                return ChatResult(parsed, model, provider)
            failures = min(failures + 1, 3) if status >= 500 else 0
            self._register_failure(provider, model, status, wait)
            if status != 429:
                only_rate_limits = False
            if status == 404 and provider == "groq":
                saw_groq_not_found = True
        if settings.groq_api_key and (saw_groq_not_found or self._cached_groq_models) and not self.uses_proxy_for_chat():
            try:
                discovered = self._discover_groq_models()
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                discovered = []
            for model in discovered:
                try:
                    parsed, _, _ = self._post_variants(
                        GROQ_CHAT_URL, {"Authorization": f"Bearer {settings.groq_api_key}"}, "groq", model, messages, False
                    )
                    if parsed is not None:
                        return ChatResult(parsed, model, "groq")
                except Exception as exc:
                    log.warning("LLM %s error: %s", model, type(exc).__name__)
        raise LLMUnavailable("rate" if only_rate_limits else "down")

    def _discover_groq_models(self) -> list[str]:
        if self._cached_groq_models is not None:
            return self._cached_groq_models
        resp = self._http.get(GROQ_MODELS_URL, headers={"Authorization": f"Bearer {settings.groq_api_key}"})
        if resp.status_code != 200:
            return []
        found: list[str] = []
        for item in resp.json().get("data", []):
            mid = str(item.get("id") or "")
            if mid and not any(p in mid.lower() for p in EXCLUDED_MODEL_PARTS) and mid not in DEFAULT_GROQ_MODELS:
                found.append(mid)
        self._cached_groq_models = found
        return found

    def transcribe(self, wav_bytes: bytes, lang: str, prompt: str = "") -> str:
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        if self.uses_proxy_for_stt():
            resp = self._http.post(
                settings.proxy_url + "/v1/stt",
                headers=self.proxy_headers(),
                data={"lang": lang, "prompt": prompt[:600]},
                files=files,
                timeout=STT_TIMEOUT,
            )
            self._raise_for_proxy_error(resp)
        else:
            resp = self._http.post(
                GROQ_STT_URL,
                headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                data={
                    "model": "whisper-large-v3-turbo",
                    "language": lang,
                    "prompt": prompt,
                    "response_format": "json",
                    "temperature": "0",
                },
                files=files,
                timeout=STT_TIMEOUT,
            )
        if resp.status_code == 429:
            raise LLMUnavailable("rate")
        if resp.status_code != 200:
            log.warning("STT HTTP %d", resp.status_code)
            raise LLMUnavailable("down")
        return clean_transcript(str(resp.json().get("text") or ""))
