from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any, Callable

from jarvis import matchmaking as mm
from jarvis.audio_io import TeammateAudioBuffer
from jarvis.config import QUEUE_PREFS_PATH, settings
from jarvis.diagnostics import DiagnosticsManager
from jarvis.dota_kb import DOTA_CORE_RULES_PROMPT, WHISPER_DOTA_PROMPT, build_relevant_knowledge, offline_answer
from jarvis.drafts import TelemetryDraftSource, VoiceDraftSource, build_draft_advice, is_draft_request, merge_states
from jarvis.i18n import tr
from jarvis.llm_client import LLMClient, LLMUnavailable
from jarvis.queue_prefs import QueuePrefs
from jarvis.state import JarvisState
from jarvis.tts import JarvisSpeaker

log = logging.getLogger("jarvis.brain")

VOICE_SPY_PATTERN = re.compile(
    r"(войс|голосо|ответи|ответ\b|типу|тиммейт|союзник|челу|мужик|сказал|нес[её]т|ор[её]т|горит|токсик|разнес|фактам|заткн"
    r"|voice chat|teammate|reply to|tell him)",
    re.IGNORECASE,
)

WAKE_STRIP_RE = re.compile(
    r"^\s*(?:эй\s+|окей\s+|привет\s+|hey\s+|ok\s+)?(?:джарвис|джарвиз|ярвис|жарвис|jarvis)[,.:!\s-]*"
    r"|[,.:!\s-]*(?:джарвис|джарвиз|ярвис|жарвис|jarvis)[,.:!\s]*$",
    re.IGNORECASE,
)

STOP_WORDS = {"стоп", "замолчи", "тихо", "отбой", "хватит", "stop", "quiet", "enough", "shut up"}

ALLOWED_ACTIONS = {"say_chat", "stack_camp", "cancel", "quickbuy", "bug_report", "find_match", "cancel_match", "accept_match"}
MATCH_ACTIONS = set(mm.MATCH_ACTIONS)
TITLE_KEYS = {"stack_camp": "title_stack"}

FALSE_CLAIM_RE = re.compile(
    r"(?<!бы )(?<!не )(?<!not )(?<!n't )(?:запускаю(?= поиск)|принимаю(?= игру)|отменяю(?= поиск)|(?:starting|accepting|cancelling)(?= (?:the |a )?(?:search|match|queue))|нажал|запустил|запустила|начал|начала|включил|включила|принял|приняла|отменил|отменила"
    r"|pressed|started|launched|accepted|cancell?ed|queued|have begun)[^.!?]{0,40}(?:поиск|катк|игр|матч|search|match|game|queue)",
    re.IGNORECASE,
)

ACTION_CLAIMS = {
    "say_chat": re.compile(r"\b(?:написал[аи]?|отправил[аи]?|пишу|отправляю|sent|posted|wrote|sending)\b[^.!?]{0,32}\b(?:чат\w*|сообщени\w*|команде|chat|message|team)\b", re.I),
    "quickbuy": re.compile(r"\b(?:купил[аи]?|покупаю|bought|purchased|buying)\b|\b(?:добавил[аи]?|added)\b[^.!?]{0,30}(?:quickbuy|быстр\w+ покупк)", re.I),
    "stack_camp": re.compile(r"\b(?:застакал[аи]?|стакнул[аи]?|stacked (?:the |a )?camp)\b", re.I),
    "bug_report": re.compile(r"\b(?:сохранил[аи]?|создал[аи]?|saved|created)\b[^.!?]{0,20}(?:отч[её]т|report)", re.I),
}


def clean_action(cmd: dict[str, Any], action: str) -> dict[str, str] | None:
    result = {"action": action}
    if action == "say_chat":
        text = cmd.get("text")
        if not isinstance(text, str):
            return None
        text = " ".join(re.sub(r'[\x00-\x1f";\\]', " ", text).split())[:200]
        if not text or cmd.get("channel", "team") not in ("team", "all"):
            return None
        result.update(text=text, channel=cmd.get("channel", "team"))
    elif action == "quickbuy":
        item = cmd.get("item")
        if not isinstance(item, str) or not re.fullmatch(r"[a-zA-Z0-9_]{1,80}", item):
            return None
        result["item"] = item
    elif action == "bug_report" and isinstance(cmd.get("comment"), str):
        result["comment"] = cmd["comment"][:500]
    return result


BLOCK_REASON_KEYS = {
    "in_game": "mm_block_in_game",
    "can_accept": "mm_block_can_accept",
    "can_reconnect": "mm_block_reconnect",
    "connecting": "mm_block_reconnect",
    "voice_disabled": "mm_voice_disabled",
    "nothing_to_accept": "mm_block_nothing_to_accept",
}


def finalize_reply(reply: str, executed: list[str], blocked: str | None, lang: str = "ru") -> str:
    if blocked:
        return blocked
    for action, pattern in ACTION_CLAIMS.items():
        for match in pattern.finditer(reply):
            if re.search(r"\b(?:не|бы|not|never|didn't|haven't|hasn't|ты|он|вы|you|he|she|they)\s+$", reply[:match.start()], re.I):
                continue
            if action not in executed:
                return tr("no_action", lang)
            return tr("dispatch_" + action, lang)
    if reply and FALSE_CLAIM_RE.search(reply):
        for label in executed:
            if label == "find_match":
                return tr("mm_start", lang)
            if label == "cancel_match":
                return tr("mm_cancel", lang)
            if label == "accept_match":
                return tr("mm_accept", lang)
        return tr("no_action", lang)
    return reply


def result_message(res: dict[str, Any], lang: str) -> str | None:
    action, result, reason = res.get("action", ""), res.get("result", ""), res.get("reason", "")
    if action == "accept_auto":
        return None
    if result == "blocked":
        key = BLOCK_REASON_KEYS.get(reason)
        return tr(key, lang) if key else tr("mm_res_blocked", lang)
    if result == "ok":
        if action == "find_match" and reason == "params_not_applied":
            return tr("mm_res_find_params_not_applied", lang)
        return None
    if result == "failed":
        if action == "find_match":
            if reason in ("gc_rejected", "gc_unconfirmed"):
                return tr("mm_" + reason, lang)
            return tr("mm_res_find_no_panel" if reason == "no_panel" else "mm_res_find_failed", lang)
        if action == "cancel_match":
            return tr("mm_res_cancel_failed", lang)
        if action == "accept_match":
            return tr("mm_res_accept_failed", lang)
    return None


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
- Запустить поиск игры (нажать «ИГРАТЬ» с тем режимом, который уже выбран у игрока в Доте; работает только в главном меню):
  {"action": "find_match"}
- Отменить поиск игры (только когда поиск идёт):
  {"action": "cancel_match"}
- Принять найденную игру (только когда игра найдена и есть кнопка принятия):
  {"action": "accept_match"}
- Сохранить диагностический баг-репорт / логи ошибки (если игрок просит сохранить баг-репорт или записать ошибку):
  {"action": "bug_report", "comment": "краткое описание проблемы со слов игрока"}

ЖЁСТКОЕ ПРАВИЛО ЧЕСТНОСТИ О ДЕЙСТВИЯХ (важнее всех остальных правил):
- Ты НИКОГДА не имеешь права говорить или намекать «я нажал», «запустил», «начал поиск», «принял игру», «отменил», «сделал», «готово», если в массиве `commands` этого же ответа нет соответствующей команды из списка выше.
- Если подходящей команды в списке нет или игрок просит то, что ты не умеешь, честно скажи, что этого действия у тебя нет, и ничего не изображай.
- Для поиска, отмены и принятия игры смотри `menu` в контексте: `is_searching` (поиск идёт), `can_accept_match` (можно принять), `can_reconnect` (есть незавершённая игра), `in_game` (игрок в матче), `last_action` (итог прошлой команды меню).
- Если `in_game` равно true, поиск запустить нельзя: скажи об этом и не добавляй `find_match`.
- Если `is_searching` равно true, не добавляй `find_match`: скажи, что поиск уже идёт.
- Если `is_searching` равно false, не добавляй `cancel_match`: скажи, что поиск сейчас не идёт.
- Если `can_accept_match` равно false, не добавляй `accept_match`: скажи, что принимать пока нечего.
- Если `can_reconnect` равно true, поиск недоступен: игроку нужно вернуться в незавершённую игру.
- Когда добавляешь `find_match`, `cancel_match` или `accept_match`, говори только в будущем времени и осторожно: «Запускаю поиск, сэр», «Принимаю игру, сэр». Результат ты узнаешь только из `menu.last_action` при следующем запросе, поэтому не сообщай заранее, что всё получилось.
- Если `menu` пуст, состояние меню неизвестно: не утверждай ничего о поиске.
"""
)



EN_DIRECTIVE = (
    "\n\nLANGUAGE OVERRIDE: the player speaks English. Reply ONLY in English, address the player as 'sir', "
    "keep the same strict JSON format and the same honesty rules about actions."
)


def system_prompt(lang: str) -> str:
    return SYSTEM_PROMPT + (EN_DIRECTIVE if lang == "en" else "")


class JarvisBrain:
    def __init__(
        self,
        state: JarvisState,
        speaker: JarvisSpeaker,
        loopback_buffer: TeammateAudioBuffer,
        diagnostics: DiagnosticsManager | None = None,
        llm: LLMClient | None = None,
        meta: Any | None = None,
        prefs: QueuePrefs | None = None,
        open_listen_window: Callable[[float], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        key_prompt: Callable[[str], None] | None = None,
        local_stt: Callable[[bytes, str], str] | None = None,
    ) -> None:
        self._state = state
        self._speaker = speaker
        self._loopback = loopback_buffer
        self._diagnostics = diagnostics
        self._llm = llm or LLMClient()
        self._meta = meta
        self._prefs = prefs or QueuePrefs(QUEUE_PREFS_PATH)
        self._open_listen_window = open_listen_window
        self._clock = clock
        self._key_prompt = key_prompt
        self._local_stt = local_stt
        self._notice_lock = threading.Lock()
        self._next_notice = 0.0
        self._find_until = 0.0
        self._gate = mm.ConfirmGate(clock)
        self._pending_prefs: tuple[str, list[str], list[int]] | None = None
        self._timer: threading.Timer | None = None
        state.on_match_result = self.on_match_result
        state.on_disconnect = self._disconnect

    def _disconnect(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._gate.clear()
        self._pending_prefs = None
        self._find_until = 0.0
        self._speaker.stop()

    def warmup_async(self) -> None:
        self._llm.warmup_async()

    def on_match_result(self, res: dict[str, Any]) -> None:
        lang = self._state.get_lang()
        if res.get("action") == "find_match" and res.get("result") == "ok" and self._pending_prefs:
            mode_key, regions, roles = self._pending_prefs
            self._pending_prefs = None
            if res.get("reason") == "gc_started":
                try:
                    self._prefs.save(mode_key, regions, roles)
                except Exception as exc:
                    log.warning("Could not save queue prefs: %s", exc)
        elif res.get("action") == "find_match":
            self._pending_prefs = None
        msg = result_message(res, lang)
        if msg:
            self._speaker.speak_async(msg)

    def _say_error(self, exc: LLMUnavailable, lang: str) -> str:
        if exc.kind in ("quota", "down") and not settings.has_own_key:
            with self._notice_lock:
                now = self._clock()
                if now < self._next_notice:
                    return ""
                self._next_notice = now + 600.0
            if self._key_prompt:
                self._key_prompt(lang)
            return tr("llm_quota" if exc.kind == "quota" else "proxy_key", lang)
        key = {"quota": "llm_quota", "rate": "llm_rate", "too_old": "llm_too_old", "kill": "llm_kill"}.get(exc.kind, "llm_down")
        return tr(key, lang)

    def _expire_confirm(self) -> None:
        if not self._state.lua_session():
            return
        msg = self._gate.expire_if_due()
        if msg:
            self._state.set_hud(status="idle", subtitle=msg, audio_level=0.0)
            if msg:
                self._speaker.speak_async(msg)

    def _arm_confirm(self, plan: mm.MatchPlan, lang: str) -> None:
        self._gate.arm(plan, lang)
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(mm.CONFIRM_TTL_SEC + 0.3, self._expire_confirm)
        self._timer.daemon = True
        self._timer.start()
        if self._open_listen_window:
            self._open_listen_window(mm.CONFIRM_LISTEN_SEC)

    def _enqueue_match(self, plan: mm.MatchPlan) -> None:
        assert plan.command
        self._find_until = self._clock() + 4.0 if plan.command["action"] == "find_match" else 0.0
        self._pending_prefs = (plan.mode_key, plan.region_keys, plan.roles) if plan.mode_key else None
        self._state.enqueue_command(plan.command)

    def _apply_plan(self, plan: mm.MatchPlan, lang: str) -> str:
        title = tr(plan.title_key, lang) if plan.title_key else "J.A.R.V.I.S."
        if plan.kind == "send" and plan.command:
            self._enqueue_match(plan)
        elif plan.kind == "confirm":
            self._arm_confirm(plan, lang)
        self._speaker.speak_async(plan.reply, title=title)
        self._state.add_history("assistant", plan.reply)
        return plan.reply

    def handle_utterance(self, wav_bytes: bytes, source: str) -> None:
        session = self._state.lua_session()
        if not session:
            return
        lang = self._state.get_lang()
        t0 = time.perf_counter()
        self._state.set_hud(status="thinking", title="J.A.R.V.I.S.", subtitle=tr("hud_recognizing", lang), audio_level=0.05)
        failure = None
        user_text = ""
        local_only = bool(settings.gemini_api_key and not settings.groq_api_key)
        if not local_only:
            try:
                user_text = self._llm.transcribe(wav_bytes, lang, WHISPER_DOTA_PROMPT if lang == "ru" else "")
            except LLMUnavailable as exc:
                failure = exc
            except Exception as exc:
                log.warning("STT failed: %s", type(exc).__name__)
                failure = LLMUnavailable("down")
        if self._state.lua_session() != session:
            return
        if local_only or failure:
            if self._local_stt and (not failure or failure.kind in ("quota", "rate", "down")):
                user_text = self._local_stt(wav_bytes, lang)
            if self._state.lua_session() != session:
                return
            if not user_text:
                msg = self._say_error(failure, lang) if failure else tr("stt_down", lang)
                self._state.set_hud(status="idle", subtitle=msg, audio_level=0.0)
                if msg:
                    self._speaker.speak_async(msg)
                return
        t_stt = time.perf_counter() - t0
        if not user_text:
            if source == "wake":
                self._speaker.speak_async(tr("say_yes_sir", lang))
            else:
                self._state.set_hud(status="idle", subtitle=tr("hud_not_heard", lang), audio_level=0.0)
            return
        teammate = None if failure or local_only else self._teammate_text(user_text)
        if self._state.lua_session() == session:
            self.process_text(user_text, source, teammate, t_stt)

    def _teammate_text(self, user_text: str) -> str | None:
        _, _, spy_on = self._state.get_flags()
        if not (spy_on and VOICE_SPY_PATTERN.search(user_text)):
            return None
        loop_wav = self._loopback.extract_recent_speech_wav()
        if not loop_wav:
            return None
        try:
            return self._llm.transcribe(loop_wav, self._state.get_lang(), "") or None
        except Exception:
            return None

    def process_text(self, user_text: str, source: str = "ptt", teammate: str | None = None, t_stt: float = 0.0) -> str:
        session = self._state.lua_session()
        if not session:
            return ""
        lang = self._state.get_lang()
        cleaned = WAKE_STRIP_RE.sub("", user_text).strip(" .,!?")
        cleaned = WAKE_STRIP_RE.sub("", cleaned).strip(" .,!?")
        if not cleaned:
            msg = tr("say_listening", lang)
            self._speaker.speak_async(msg)
            return msg
        norm = mm.normalize_text(cleaned)

        if norm in STOP_WORDS:
            self._gate.clear()
            self._speaker.stop()
            self._state.enqueue_command({"action": "cancel"})
            msg = tr("hud_cancelled", lang)
            self._state.set_hud(status="idle", title="J.A.R.V.I.S.", subtitle=msg, audio_level=0.0)
            return msg

        menu = self._state.get_menu_snapshot()
        if self._clock() < self._find_until:
            menu = {**menu, "busy": True}
        if self._gate.pending:
            verdict, plan = self._gate.resolve(cleaned)
            if self._timer and verdict != "none":
                self._timer.cancel()
            if verdict == "yes" and plan is not None:
                check = mm.plan_find_match("", menu, lang, experimental=False, prefs=self._prefs)
                if check.kind != "send":
                    return self._apply_plan(check, lang)
                plan.kind = "send"
                plan.reply = tr("mm_start", lang)
                return self._apply_plan(plan, lang)
            if verdict == "no":
                msg = tr("mm_confirm_no", lang)
                self._speaker.speak_async(msg)
                return msg
            if verdict == "expired":
                msg = tr("mm_confirm_expired", lang)
                self._speaker.speak_async(msg)
                return msg

        intent = mm.detect_intent(cleaned)
        if not intent and re.search(r"\b(?:дота|доту|доты|dota)\b", norm) and re.search(
            r"\b(?:запущена|запущен|открыта|running|open)\b", norm
        ):
            msg = tr("lua_connected", lang)
            self._speaker.speak_async(msg)
            return msg

        if intent == "find_match":
            return self._apply_plan(
                mm.plan_find_match(cleaned, menu, lang, experimental=settings.experimental_queue, prefs=self._prefs), lang
            )
        if intent in ("cancel_match", "accept_match"):
            return self._apply_plan(mm.plan_simple(intent, menu, lang), lang)
        return self._ask_and_answer(cleaned, source, teammate, menu, lang, t_stt, session)

    def _ask_and_answer(self, text: str, source: str, teammate: str | None, menu: dict[str, Any], lang: str, t_stt: float, session: int) -> str:
        in_game, game_state = self._state.get_game_snapshot()
        self._state.set_hud(status="thinking", title="J.A.R.V.I.S.", subtitle=tr("hud_you", lang, text=text))
        context: dict[str, Any] = {"in_game": in_game, "menu": menu or {}, "game": game_state, "teammate_voice_last_16s": teammate or ""}
        kb_ref = build_relevant_knowledge(text, game_state)
        if kb_ref:
            context["dota_patch_reference"] = kb_ref
        hud_lines: list[str] | None = None
        if self._meta is not None:
            try:
                if is_draft_request(text):
                    reg = self._meta.registry
                    ds = merge_states(VoiceDraftSource(text, reg).get(), TelemetryDraftSource(reg, game_state).get())
                    advice = build_draft_advice(ds, self._meta, lang)
                    if advice.no_data and advice.no_enemies:
                        msg = tr("draft_nodata", lang)
                        self._speaker.speak_async(msg)
                        return msg
                    context["draft_advice"] = advice.to_context()
                    hud_lines = advice.card_lines(lang)[:10]
                else:
                    mctx = self._meta.build_context(text, game_state, lang)
                    if mctx.text:
                        context["meta"] = mctx.text
            except Exception as exc:
                log.warning("Meta context failed: %s", exc)
        if hud_lines:
            self._state.set_hud(status="thinking", subtitle="\n".join(hud_lines))
        messages = [{"role": "system", "content": system_prompt(lang)}]
        messages.extend(self._state.get_history())
        messages.append({"role": "user", "content": f"Запрос игрока: {text}\nКонтекст матча JSON: {json.dumps(context, ensure_ascii=False, separators=(',', ':'))}"})
        if self._state.lua_session() != session:
            return ""
        t_llm0 = time.perf_counter()
        try:
            res = self._llm.chat(messages)
            parsed = res.parsed
        except LLMUnavailable as exc:
            if self._state.lua_session() != session:
                return ""
            msg = self._say_error(exc, lang)
            if exc.kind in ("down", "rate", "quota"):
                local = offline_answer(text, lang)
                if local:
                    msg = " ".join(filter(None, (msg, local)))
            self._state.set_hud(status="idle", subtitle=msg, audio_level=0.0)
            if msg:
                self._speaker.speak_async(msg)
            return msg
        if self._state.lua_session() != session:
            return ""
        menu = self._state.get_menu_snapshot()
        t_llm = time.perf_counter() - t_llm0
        reply = str(parsed.get("reply") or "").strip()
        executed: list[str] = []
        blocked: str | None = None
        match_seen = False
        commands = parsed.get("commands")
        for cmd in commands if isinstance(commands, list) else []:
            if not isinstance(cmd, dict):
                continue
            action = str(cmd.get("action") or "").strip()
            if action not in ALLOWED_ACTIONS:
                continue
            if action in MATCH_ACTIONS:
                if match_seen:
                    continue
                match_seen = True
                plan = (mm.plan_find_match(text, menu, lang, experimental=settings.experimental_queue, prefs=self._prefs)
                        if action == "find_match" else mm.plan_simple(action, menu, lang))
                if plan.kind == "confirm":
                    self._arm_confirm(plan, lang)
                if plan.kind != "send" or not plan.command:
                    blocked = blocked or plan.reply
                    continue
                self._enqueue_match(plan)
            else:
                safe = clean_action(cmd, action)
                if not safe or not self._state.enqueue_command(safe):
                    continue
            executed.append(action)
        reply = finalize_reply(reply, executed, blocked, lang)
        self._state.add_history("user", text)
        if reply:
            self._state.add_history("assistant", reply)
        if self._diagnostics is not None:
            self._diagnostics.record_timing(t_stt, t_llm, self._llm.last_model)
        log.info("Timing: STT=%.2fs, LLM=%.2fs (cmds=%s)", t_stt, t_llm, executed)
        if reply:
            title = next((tr(TITLE_KEYS[a], lang) for a in executed if a in TITLE_KEYS), "J.A.R.V.I.S.")
            if "find_match" in executed:
                title = tr("title_find", lang)
            self._speaker.speak_async(reply, title=title)
        else:
            self._state.set_hud(status="idle", audio_level=0.0)
        return reply
