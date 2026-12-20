import pytest

from jarvis import brain as B
from jarvis.llm_client import ChatResult, LLMUnavailable
from jarvis.queue_prefs import QueuePrefs
from jarvis.state import JarvisState


class Speaker:
    def __init__(self):
        self.said = []

    def speak_async(self, text, title=""):
        self.said.append(text)

    def stop(self):
        self.said.append("<stop>")


class FakeLLM:
    def __init__(self, parsed=None, exc=None):
        self.parsed, self.exc, self.calls, self.last_model = parsed, exc, 0, "fake"

    def chat(self, messages):
        self.calls += 1
        if self.exc:
            raise self.exc
        return ChatResult(self.parsed, "fake", "proxy")

    def transcribe(self, *a, **k):
        return ""

    def warmup_async(self):
        pass


MENU = {"in_game": False, "voice_queue": True, "is_searching": False, "can_accept_match": False,
        "can_reconnect": False, "connecting": False}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_EXPERIMENTAL_QUEUE", "")
    st = JarvisState()
    st.update_from_lua({"in_game": False, "game": {"menu": dict(MENU)}})
    sp = Speaker()
    windows = []

    def make(llm):
        return B.JarvisBrain(st, sp, None, llm=llm, prefs=QueuePrefs(tmp_path / "q.json"), open_listen_window=windows.append)

    return st, sp, make, windows


def cmds(st):
    return [c.get("action") for c in getattr(st, "_commands", [])] if hasattr(st, "_commands") else None


def test_find_match_deterministic_no_llm(env):
    st, sp, make, _ = env
    llm = FakeLLM({"reply": "x", "commands": []})
    b = make(llm)
    assert b.process_text("Джарвис, найди игру") == "Запускаю поиск, сэр."
    assert llm.calls == 0


def test_false_positive_goes_to_llm_without_commands(env):
    st, sp, make, _ = env
    llm = FakeLLM({"reply": "Собирайте BKB, сэр.", "commands": []})
    b = make(llm)
    assert "BKB" in b.process_text("я бы начал с BKB в этой игре")
    assert llm.calls == 1


def test_anti_lie(env):
    st, sp, make, _ = env
    b = make(FakeLLM({"reply": "Я запустил поиск, сэр.", "commands": []}))
    assert b.process_text("как дела с катками") == B.tr("no_action", "ru")


def test_llm_match_command_blocked_by_menu(env):
    st, sp, make, _ = env
    st.menu = {**MENU, "in_game": True}
    b = make(FakeLLM({"reply": "Запускаю поиск", "commands": [{"action": "find_match"}]}))
    assert b.process_text("вруби катку пожалуйста") == B.tr("mm_block_in_game", "ru")


def test_ranked_confirm_flow(env):
    st, sp, make, windows = env
    b = make(FakeLLM({"reply": "", "commands": []}))
    assert "рейтинговый" in b.process_text("ищи рейтинг на сервере россия")
    assert windows == [6.0]
    assert b.process_text("да") == B.tr("mm_start", "ru")


def test_ranked_decline(env):
    st, sp, make, _ = env
    b = make(FakeLLM({"reply": "", "commands": []}))
    b.process_text("ищи рейтинг на сервере россия")
    assert b.process_text("нет") == B.tr("mm_confirm_no", "ru")


def test_stop_does_not_cancel_search(env):
    st, sp, make, _ = env
    b = make(FakeLLM({"reply": "", "commands": []}))
    b.process_text("стоп")
    assert "<stop>" in sp.said


def test_llm_errors_spoken(env):
    st, sp, make, _ = env
    b = make(FakeLLM(exc=LLMUnavailable("quota", "global")))
    assert b.process_text("что собрать на аксе").startswith(B.tr("llm_quota", "ru"))


def test_match_result_speech_and_prefs(env, tmp_path):
    st, sp, make, _ = env
    b = make(FakeLLM())
    b.process_text("поставь турбо на сервере Европа")
    b.on_match_result({"action": "find_match", "result": "ok", "reason": "gc_started"})
    assert QueuePrefs(tmp_path / "q.json").load()
    b.on_match_result({"action": "accept_auto", "result": "failed", "reason": "accept_failed"})
    b.on_match_result({"action": "find_match", "result": "failed", "reason": "no_panel"})
    assert sp.said[-1] == B.tr("mm_res_find_no_panel", "ru")


def test_english(env):
    st, sp, make, _ = env
    st.lang = "en"
    b = make(FakeLLM())
    assert b.process_text("find a match") == "Starting the search, sir."


def test_ranked_rechecks_menu(env):
    st, _, make, _ = env
    brain = make(FakeLLM())
    brain.process_text("ищи рейтинг на сервере россия")
    st.menu["connecting"] = True
    assert brain.process_text("да") == B.tr("mm_block_reconnect", "ru")
    assert not cmds(st)


def test_one_queue_command_per_reply(env):
    st, _, make, _ = env
    brain = make(FakeLLM({"reply": "Запускаю поиск", "commands": [{"action": "find_match"}] * 2}))
    brain.process_text("вруби катку пожалуйста")
    assert cmds(st) == ["find_match"]


def test_advice_is_not_a_claim():
    reply = "Я бы начал с BKB в этой игре."
    assert B.finalize_reply(reply, [], None) == reply
    assert B.finalize_reply("Запускаю поиск", [], None) == B.tr("no_action", "ru")


def test_repeat_ranked_roles(env, monkeypatch):
    st, _, make, _ = env
    monkeypatch.setenv("JARVIS_EXPERIMENTAL_QUEUE", "1")
    brain = make(FakeLLM())
    brain.process_text("ищи рейтинг на миде на сервере россия")
    brain.process_text("да")
    brain.on_match_result({"action": "find_match", "result": "ok", "reason": "gc_started"})
    brain.process_text("queue like last time")
    brain.process_text("yes")
    assert [c["lane_flags"] for c in st._commands] == [2, 2]
    monkeypatch.setenv("JARVIS_EXPERIMENTAL_QUEUE", "")
    brain.process_text("ищи как в прошлый раз")
    assert not brain._gate.pending


def test_cancel_before_menu_refresh(env):
    st, _, make, _ = env
    brain = make(FakeLLM())
    brain.process_text("найди игру")
    brain.process_text("отмени поиск")
    assert cmds(st) == ["find_match", "cancel_match"]


def test_offline_mutes_and_forgets_session(env, monkeypatch):
    state, speaker, make, _ = env
    now = [state._clock()]
    monkeypatch.setattr(state, "_clock", lambda: now[0])
    llm = FakeLLM()
    monkeypatch.setattr(llm, "transcribe", lambda *a: pytest.fail("offline STT"))
    brain = make(llm)
    brain.process_text("найди игру")
    brain.process_text("ищи рейтинг на сервере россия")
    assert brain._gate.pending
    now[0] += 4
    brain.handle_utterance(b"audio", "wake")
    assert brain.process_text("у меня сейчас запущена дота") == ""
    assert speaker.said[-1] == "<stop>" and llm.calls == 0
    assert not brain._gate.pending
    assert state.get_flags() == (False, False, False)
    assert state.get_game_snapshot() == (False, {})
    assert not state.get_history()
    assert state.update_from_lua({"in_game": False, "game": {"menu": MENU}})["commands"] == []


def test_reconnect_discards_inflight_llm_response(env, monkeypatch):
    state, _, make, _ = env
    now = [state._clock()]
    monkeypatch.setattr(state, "_clock", lambda: now[0])
    llm = FakeLLM()

    def delayed(messages):
        now[0] += 4
        state.update_from_lua({"in_game": False, "game": {"menu": MENU}})
        return ChatResult({"reply": "Запускаю поиск", "commands": [{"action": "find_match"}]}, "fake", "proxy")

    monkeypatch.setattr(llm, "chat", delayed)
    assert make(llm).process_text("вруби катку пожалуйста") == ""
    assert not cmds(state)


def test_dota_status_only_reports_lua_connection(env):
    state, _, make, _ = env
    llm = FakeLLM()
    brain = make(llm)
    assert brain.process_text("Джарвис, у меня сейчас запущена дота?") == B.tr("lua_connected", "ru")
    state.lang = "en"
    assert brain.process_text("Is Dota running?") == B.tr("lua_connected", "en")
    assert llm.calls == 0


@pytest.mark.parametrize("reply,action", [
    ("Я написал в чат", "say_chat"), ("Я купил BKB", "quickbuy"),
    ("I sent a message", "say_chat"), ("I bought BKB", "quickbuy"),
    ("Застакал лагерь", "stack_camp"), ("Сохранил отчёт", "bug_report"),
])
def test_claim_requires_its_own_command(reply, action):
    assert B.finalize_reply(reply, ["cancel"], None) == B.tr("no_action", "ru")
    assert B.finalize_reply(reply, [action], None) == B.tr("dispatch_" + action, "ru")


def test_clean_commands(env):
    st, _, make, _ = env
    brain = make(FakeLLM({"reply": "Я купил BKB", "commands": [
        {"action": "quickbuy", "item": "invalid;item"},
        {"action": "say_chat", "text": 'hi;"' + "a" * 250, "extra": True},
    ]}))
    assert brain.process_text("передай привет") == B.tr("no_action", "ru")
    assert cmds(st) == ["say_chat"]
    assert st._commands[0]["text"] == "hi " + "a" * 197
    assert "extra" not in st._commands[0]
    for advice in ("Я бы купил BKB", "Я не написал в чат", "You bought BKB"):
        assert B.finalize_reply(advice, [], None) == advice


def test_proxy_prompt_limited_across_failures(env, monkeypatch):
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "")
    _, sp, make, _ = env
    brain = make(FakeLLM(exc=LLMUnavailable("quota")))
    calls = []
    brain._key_prompt = calls.append
    now = [0]
    brain._clock = lambda: now[0]
    assert brain.process_text("hello") == B.tr("llm_quota", "ru")
    now[0] = 599
    assert brain.process_text("hello") == ""
    assert len(sp.said) == 1 and calls == ["ru"]
    now[0] = 600
    assert brain.process_text("hello") and len(calls) == 2


def test_local_recognition_and_offline_reply(env, monkeypatch):
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "")
    st, sp, make, _ = env
    llm = FakeLLM(exc=LLMUnavailable("down"))

    def unavailable(*args):
        raise OSError("offline")

    llm.transcribe = unavailable
    brain = make(llm)
    brain._local_stt = lambda wav, lang: "сколько стоит бкб"
    brain.handle_utterance(b"sample", "ptt")
    assert "Black King Bar" in sp.said[-1] and "устаревшими" in sp.said[-1]
    assert not cmds(st)
    st.lang = "en"
    assert "Blink Dagger" in brain.process_text("what to build on axe")
    assert "outdated" in sp.said[-1]


def test_gemini_only_uses_local_stt(env, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    st, _, make, _ = env
    llm = FakeLLM()
    llm.transcribe = lambda *a: pytest.fail("unexpected proxy audio")
    brain = make(llm)
    brain._local_stt = lambda wav, lang: "найди игру"
    brain.handle_utterance(b"sample", "ptt")
    assert cmds(st) == ["find_match"]
