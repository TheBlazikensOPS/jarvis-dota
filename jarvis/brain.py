from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any

import httpx

from jarvis.audio_io import TeammateAudioBuffer
from jarvis.config import GEMINI_MODELS_URL, settings
from jarvis.diagnostics import DiagnosticsManager
from jarvis.dota_kb import DOTA_CORE_RULES_PROMPT, WHISPER_DOTA_PROMPT, build_relevant_knowledge
from jarvis.state import JarvisState
from jarvis.tts import JarvisSpeaker

log = logging.getLogger("jarvis.brain")

GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
GEMINI_CHAT_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

DEFAULT_GROQ_MODELS = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
)

EXCLUDED_MODEL_PARTS = ("whisper", "orpheus", "guard", "safeguard", "embed", "tts", "compound")

LLM_TIMEOUT = httpx.Timeout(connect=3.0, read=4.8, write=4.5, pool=3.0)
MAX_COOLDOWN_SEC = 6 * 3600.0
DEFAULT_RATE_COOLDOWN_SEC = 20.0

RETRY_DELAY_RE = re.compile(r'(?:retry in|try again in|retryDelay"\s*:\s*")\s*([\d.]+)\s*s', re.IGNORECASE)
LOCATION_BLOCK_RE = re.compile(r"location.{0,40}not supported|not available in your (?:country|region)", re.IGNORECASE)

WHISPER_HALLUCINATIONS = (
    "субтитры сделал",
    "продолжение следует",
    "спасибо за просмотр",
    "подписывайтесь на канал",
    "редактор субтитров",
    "dimatorzok",
)

VOICE_SPY_PATTERN = re.compile(
    r"(войс|голосо|ответи|ответ\b|типу|тиммейт|союзник|челу|мужик|сказал|нес[её]т|ор[её]т|горит|токсик|разнес|фактам|заткн)",
    re.IGNORECASE,
)

WAKE_STRIP_RE = re.compile(
    r"^\s*(?:эй\s+|окей\s+|привет\s+)?(?:джарвис|джарвиз|ярвис|жарвис)[,.:!\s-]*|[,.:!\s-]*(?:джарвис|джарвиз|ярвис|жарвис)[,.:!\s]*$",
    re.IGNORECASE,
)

STOP_WORDS = {"стоп", "замолчи", "тихо", "отбой", "хватит"}

SYSTEM_PROMPT = (
    """Ты J.A.R.V.I.S. (Джарвис) - элитный голосовой ИИ-дворецкий и эксперт Dota 2 (уровень 9000 MMR, знаток актуальной меты и контрпиков).
Обращайся к игроку «сэр». Отвечай ТОЛЬКО на русском языке.

"""
    + DOTA_CORE_RULES_PROMPT
    + """

Правила ответа:
1. Пиши коротко, уверенно и разговорно: 1-3 живых предложения без списков, markdown, звёздочек, тире и спецсимволов (твой текст сразу озвучивает синтезатор речи).
2. Если игрок просит совет по игре, контр-предметам, сборке или таймингам - используй `dota_patch_reference` и живую телеметрию из `game` (свой герой, позиция/предметы/аганим/шард/нетворс, союзники, враги, время матча). Отвечай по-дотерски грамотно, без воды.
3. Если у игрока плохой счёт (например 0-7) или он просит подколоть/развлечь - выдай остроумный, добрый подкол в стиле Джарвиса и сразу конкретный совет для камбэка.
4. Если игрок просит подсказать, что ответить тиммейту в войс-чате, и в контексте есть `teammate_voice_last_16s` - обязательно обыграй слова из войс-чата и реальный счёт K/D/A, героев и предметы команды из `game.allies`, чтобы выдать смешной, меткий ответ по фактам (без запрещённой брани, но колко и со стилем). Если `teammate_voice_last_16s` пуст - честно и с юмором скажи, что последние 16 секунд в войсе было тихо.
5. Факты о Доте (кулдауны, цифры, рецепты, тайминги, механики) бери только из `dota_patch_reference`, `game` и правил выше. Если точного факта нет - не выдумывай цифры, говори общими словами или честно признай, что не уверен.
6. Отвечай именно на вопрос игрока и не пересказывай телеметрию целиком: используй из неё только то, что нужно для ответа.
7. Верни СТРОГО валидный JSON-объект такого формата:
{
  "reply": "Короткий голосовой ответ игроку",
  "commands": []
}

Допустимые команды в массиве `commands` (добавляй ТОЛЬКО когда пользователь явно попросил выполнить действие в игре):
- Написать в чат Доты:
  {"action": "say_chat", "channel": "team", "text": "Текст сообщения"}
  (ставь "channel": "all", только если попросили написать в общий чат / врагам)
- Стакнуть ближайший лесной кемп:
  {"action": "stack_camp"}
- Отменить текущее действие / стак:
  {"action": "cancel"}
- Добавить предмет в быструю покупку (внутреннее имя или шорткат, например bkb, blink, force_staff, manta, orchid, nullifier, silver_edge):
  {"action": "quickbuy", "item": "bkb"}
- Сохранить диагностический баг-репорт / логи ошибки (если игрок просит сохранить баг-репорт или записать ошибку):
  {"action": "bug_report", "comment": "краткое описание проблемы со слов игрока"}
"""
)


class JarvisBrain:
    def __init__(
        self,
        state: JarvisState,
        speaker: JarvisSpeaker,
        loopback_buffer: TeammateAudioBuffer,
        diagnostics: DiagnosticsManager | None = None,
    ) -> None:
        self._state = state
        self._speaker = speaker
        self._loopback = loopback_buffer
        self._diagnostics = diagnostics
        self._http = httpx.Client(timeout=18.0)
        self._cached_groq_models: list[str] | None = None
        self._last_model_used: str = ""
        self._model_cooldowns: dict[str, float] = {}
        self._provider_cooldowns: dict[str, float] = {}

    def warmup_async(self) -> None:
        threading.Thread(target=self._warmup, name="jarvis-llm-warmup", daemon=True).start()

    def _warmup(self) -> None:
        if settings.groq_api_key:
            try:
                self._discover_groq_models()
            except Exception:
                pass
        if settings.gemini_api_key:
            try:
                resp = self._http.get(
                    GEMINI_MODELS_URL,
                    headers={"Authorization": f"Bearer {settings.gemini_api_key}"},
                    timeout=4.0,
                )
                if resp.status_code in (401, 403) or LOCATION_BLOCK_RE.search(resp.text or ""):
                    self._cool_provider("gemini", 3600.0)
                    log.info(
                        "Gemini unavailable in current region/key (HTTP %d); routing directly to Groq",
                        resp.status_code,
                    )
                elif resp.status_code == 200:
                    data = resp.json().get("data", [])
                    avail = {
                        str(item.get("id") or "").removeprefix("models/")
                        for item in data
                        if isinstance(item, dict) and item.get("id")
                    }
                    if avail:
                        for m in settings.gemini_models:
                            if m not in avail:
                                self._cool_model(m, MAX_COOLDOWN_SEC)
                        log.info("Gemini models probed at warmup (%d available)", len(avail))
            except Exception as exc:
                self._cool_provider("gemini", 300.0)
                log.info("Gemini endpoint unreachable at warmup (%s); using Groq for 5m", exc)

    def handle_utterance(self, wav_bytes: bytes, source: str) -> None:
        if not settings.groq_api_key:
            msg = "Сэр, не указан ключ Groq API в файле env."
            self._state.set_hud(status="idle", title="J.A.R.V.I.S.", subtitle=msg, audio_level=0.0)
            self._speaker.speak_async(msg)
            return

        t0 = time.perf_counter()
        self._state.set_hud(
            status="thinking",
            title="J.A.R.V.I.S.",
            subtitle="Распознаю речь...",
            audio_level=0.05,
        )

        user_text = self._transcribe_groq(wav_bytes)
        t_stt = time.perf_counter() - t0
        if not user_text:
            if source == "wake":
                self._speaker.speak_async("Да, сэр?")
            else:
                self._state.set_hud(status="idle", subtitle="Не расслышал, сэр.", audio_level=0.0)
            return

        cleaned = WAKE_STRIP_RE.sub("", user_text).strip(" .,!?")
        cleaned = WAKE_STRIP_RE.sub("", cleaned).strip(" .,!?")
        if not cleaned:
            self._speaker.speak_async("Слушаю вас, сэр.")
            return

        if cleaned.lower() in STOP_WORDS:
            self._speaker.stop()
            self._state.enqueue_command({"action": "cancel"})
            self._state.set_hud(status="idle", title="J.A.R.V.I.S.", subtitle="Отменено, сэр.", audio_level=0.0)
            return

        teammate_voice_text: str | None = None
        _, _, spy_on = self._state.get_flags()
        if spy_on and VOICE_SPY_PATTERN.search(cleaned):
            self._state.set_hud(
                status="analyzing",
                title="Анализ войса",
                subtitle="Слушаю буфер войс-чата (16с)...",
                audio_level=0.08,
            )
            loop_wav = self._loopback.extract_recent_speech_wav()
            if loop_wav:
                teammate_voice_text = self._transcribe_groq(loop_wav)
                if teammate_voice_text:
                    log.info("Teammate voice (16s): %s", teammate_voice_text)
                    self._state.set_hud(
                        status="analyzing",
                        title="Войс тиммейта",
                        subtitle=f"«{teammate_voice_text}»",
                    )

        self._state.set_hud(
            status="thinking",
            title="J.A.R.V.I.S.",
            subtitle=f"Вы: «{cleaned}»",
        )

        t_llm_start = time.perf_counter()
        in_game, game_state = self._state.get_game_snapshot()
        result = self._ask_llm(cleaned, teammate_voice_text, in_game, game_state)
        t_llm = time.perf_counter() - t_llm_start

        reply = str(result.get("reply") or "").strip()
        commands = result.get("commands") or []

        executed_labels: list[str] = []
        if isinstance(commands, list):
            for cmd in commands:
                if not isinstance(cmd, dict):
                    continue
                action = str(cmd.get("action") or "").strip()
                if action in {"say_chat", "stack_camp", "cancel", "quickbuy", "bug_report"}:
                    self._state.enqueue_command(cmd)
                    executed_labels.append(action)

        self._state.add_history("user", cleaned)
        if reply:
            self._state.add_history("assistant", reply)

        if self._diagnostics is not None:
            self._diagnostics.record_timing(t_stt, t_llm, self._last_model_used)

        log.info(
            "Timing: STT=%.2fs, LLM=%.2fs (%s) | User (%s): %s -> %s (cmds=%s)",
            t_stt,
            t_llm,
            self._last_model_used or "-",
            source,
            cleaned,
            reply,
            executed_labels,
        )

        if reply:
            title = "Команда: Стак" if "stack_camp" in executed_labels else "J.A.R.V.I.S."
            self._speaker.speak_async(reply, title=title)
        else:
            self._state.set_hud(status="idle", audio_level=0.0)

    def _transcribe_groq(self, wav_bytes: bytes) -> str:
        try:
            resp = self._http.post(
                GROQ_STT_URL,
                headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                data={
                    "model": "whisper-large-v3-turbo",
                    "language": "ru",
                    "prompt": WHISPER_DOTA_PROMPT,
                    "response_format": "json",
                    "temperature": "0",
                },
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            )
            if resp.status_code != 200:
                log.warning("Groq STT HTTP %d: %s", resp.status_code, resp.text[:200])
                return ""
            text = str(resp.json().get("text") or "").strip()
            low = text.lower()
            if len(low) < 2 or any(h in low for h in WHISPER_HALLUCINATIONS):
                return ""
            return text
        except Exception as exc:
            log.warning("Groq STT request failed: %s", exc)
            return ""

    def _discover_groq_models(self) -> list[str]:
        if self._cached_groq_models is not None:
            return self._cached_groq_models
        try:
            resp = self._http.get(
                GROQ_MODELS_URL,
                headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            )
            if resp.status_code != 200:
                return []
            discovered: list[str] = []
            for item in resp.json().get("data", []):
                mid = str(item.get("id") or "")
                low = mid.lower()
                if not mid or any(part in low for part in EXCLUDED_MODEL_PARTS):
                    continue
                if mid not in DEFAULT_GROQ_MODELS:
                    discovered.append(mid)
            self._cached_groq_models = discovered
            log.info("Discovered Groq fallback models: %s", discovered)
            return discovered
        except Exception as exc:
            log.warning("Groq model discovery failed: %s", exc)
            return []

    @staticmethod
    def _retry_after_seconds(resp: httpx.Response) -> float:
        raw = resp.headers.get("retry-after", "")
        if raw:
            try:
                return float(raw)
            except ValueError:
                pass
        match = RETRY_DELAY_RE.search(resp.text or "")
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
        return 0.0

    def _is_cooling(self, provider: str, model: str) -> bool:
        now = time.monotonic()
        if now < self._provider_cooldowns.get(provider, 0.0):
            return True
        return now < self._model_cooldowns.get(model, 0.0)

    def _cool_model(self, model: str, seconds: float) -> None:
        self._model_cooldowns[model] = time.monotonic() + max(1.0, min(seconds, MAX_COOLDOWN_SEC))

    def _cool_provider(self, provider: str, seconds: float) -> None:
        self._provider_cooldowns[provider] = time.monotonic() + max(1.0, min(seconds, MAX_COOLDOWN_SEC))

    def _register_failure(self, provider: str, model: str, status: int, wait: float) -> None:
        if status == 429:
            seconds = wait if wait > 0 else DEFAULT_RATE_COOLDOWN_SEC
            self._cool_model(model, seconds)
            log.info("LLM %s rate limited, skipping it for %.0fs", model, min(seconds, MAX_COOLDOWN_SEC))
        elif status == 404:
            self._cool_model(model, MAX_COOLDOWN_SEC)
            log.info("LLM %s not found, skipping it for this session", model)
        elif status in (401, 403):
            self._cool_provider(provider, 3600.0)
            log.warning("LLM provider %s refused the request (HTTP %d: bad key or region), skipping it for 1h", provider, status)
        else:
            self._cool_model(model, 15.0)

    @staticmethod
    def _payload_variants(url: str, model: str, messages: list[dict[str, str]]) -> list[dict[str, Any]]:
        is_gemini = "generativelanguage" in url
        is_groq = "groq.com" in url
        base: dict[str, Any] = {"model": model, "messages": messages}
        if is_gemini:
            base["max_tokens"] = 1200
        else:
            base["temperature"] = 0.45
            base["max_tokens"] = 650
        full = dict(base)
        if is_groq or is_gemini:
            full["response_format"] = {"type": "json_object"}
        if is_gemini or (is_groq and ("gpt-oss" in model or "qwen3" in model)):
            full["reasoning_effort"] = "low"
        variants = [full]
        if "reasoning_effort" in full:
            no_reasoning = dict(full)
            no_reasoning.pop("reasoning_effort")
            variants.append(no_reasoning)
        if "response_format" in full:
            variants.append(dict(base))
        return variants

    def _call_chat_provider(
        self,
        url: str,
        key: str,
        model: str,
        messages: list[dict[str, str]],
    ) -> tuple[dict[str, Any] | None, int, float]:
        last_status = 0
        for payload in self._payload_variants(url, model, messages):
            resp = self._http.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
                timeout=LLM_TIMEOUT,
            )
            if resp.status_code == 400:
                if LOCATION_BLOCK_RE.search(resp.text or ""):
                    return None, 403, 0.0
                log.info("LLM %s HTTP 400, retrying with a simpler payload: %s", model, (resp.text or "")[:160])
                last_status = 400
                continue
            if resp.status_code != 200:
                log.warning("LLM %s HTTP %d: %s", model, resp.status_code, (resp.text or "")[:200])
                return None, resp.status_code, self._retry_after_seconds(resp)

            raw_content = resp.json()["choices"][0]["message"].get("content") or ""
            parsed = self._parse_json_reply(raw_content)
            if parsed is not None:
                self._last_model_used = model
            return parsed, 200, 0.0
        return None, last_status or 400, 0.0

    def _build_chain(self) -> list[tuple[str, str, str, str]]:
        gemini: list[tuple[str, str, str, str]] = []
        if settings.gemini_api_key:
            gemini = [("gemini", GEMINI_CHAT_URL, settings.gemini_api_key, m) for m in settings.gemini_models]
        groq: list[tuple[str, str, str, str]] = []
        if settings.groq_api_key:
            groq = [("groq", GROQ_CHAT_URL, settings.groq_api_key, m) for m in DEFAULT_GROQ_MODELS]
        chain = groq + gemini if settings.llm_provider == "groq" else gemini + groq
        if settings.openrouter_api_key:
            chain.append(("openrouter", OPENROUTER_CHAT_URL, settings.openrouter_api_key, "meta-llama/llama-3.3-70b-instruct:free"))
        return chain

    def _ask_llm(
        self,
        user_text: str,
        teammate_voice_text: str | None,
        in_game: bool,
        game_state: dict[str, Any],
    ) -> dict[str, Any]:
        context_obj: dict[str, Any] = {
            "in_game": in_game,
            "game": game_state,
            "teammate_voice_last_16s": teammate_voice_text or "",
        }
        kb_ref = build_relevant_knowledge(user_text, game_state)
        if kb_ref:
            context_obj["dota_patch_reference"] = kb_ref
        messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages.extend(self._state.get_history())
        messages.append(
            {
                "role": "user",
                "content": (
                    f"Запрос игрока: {user_text}\n"
                    f"Контекст матча JSON: {json.dumps(context_obj, ensure_ascii=False, separators=(',', ':'))}"
                ),
            }
        )
        prompt_chars = sum(len(m["content"]) for m in messages)

        chain = self._build_chain()
        candidates = chain
        skip_cooling = True
        if chain and all(self._is_cooling(e[0], e[3]) for e in chain):
            candidates = [min(chain, key=lambda e: self._model_cooldowns.get(e[3], 0.0))]
            skip_cooling = False

        only_rate_limits = True
        saw_groq_not_found = False
        for provider, url, key, model in candidates:
            if skip_cooling and self._is_cooling(provider, model):
                continue
            try:
                parsed, status, wait = self._call_chat_provider(url, key, model, messages)
            except Exception as exc:
                log.warning("LLM %s error: %s", model, exc)
                self._cool_model(model, 600.0)
                only_rate_limits = False
                continue
            if parsed is not None:
                log.info("LLM answered via %s (prompt ~%d chars)", model, prompt_chars)
                return parsed
            self._register_failure(provider, model, status, wait)
            if status != 429:
                only_rate_limits = False
            if status == 404 and provider == "groq":
                saw_groq_not_found = True

        if settings.groq_api_key and (saw_groq_not_found or self._cached_groq_models):
            for model in self._discover_groq_models():
                try:
                    parsed, _, _ = self._call_chat_provider(GROQ_CHAT_URL, settings.groq_api_key, model, messages)
                    if parsed is not None:
                        log.info("LLM answered via discovered model %s", model)
                        return parsed
                except Exception as exc:
                    log.warning("LLM %s error: %s", model, exc)

        if chain and only_rate_limits:
            return {"reply": "Сэр, лимиты бесплатных моделей на минуту исчерпаны. Повторите запрос через несколько секунд.", "commands": []}
        return {"reply": "Прошу прощения, сэр, облачные серверы сейчас перегружены.", "commands": []}

    @staticmethod
    def _parse_json_reply(raw: str) -> dict[str, Any] | None:
        text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and "reply" in obj:
                obj.setdefault("commands", [])
                return obj
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, flags=re.DOTALL)
            if match:
                try:
                    obj = json.loads(match.group(0))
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
