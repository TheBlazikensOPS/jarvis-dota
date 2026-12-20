import tempfile
from pathlib import Path

from jarvis import matchmaking as mm
from jarvis.queue_prefs import QueuePrefs
from jarvis.i18n import keys, tr

MENU = {"in_game": False, "voice_queue": True, "is_searching": False, "can_accept_match": False,
        "can_reconnect": False, "connecting": False, "confirm_ranked": True}


def plan(text, menu=None, lang="ru", experimental=False, prefs=None):
    return mm.plan_find_match(text, menu if menu is not None else MENU, lang, experimental=experimental, prefs=prefs or QueuePrefs(Path(tempfile.mkdtemp()) / 'q.json'))


def test_intents():
    assert mm.detect_intent("найди игру") == "find_match"
    assert mm.detect_intent("find a match") == "find_match"
    assert mm.detect_intent("отмени поиск") == "cancel_match"
    assert mm.detect_intent("прими игру") == "accept_match"
    assert mm.detect_intent("как найти игру") is None
    assert mm.detect_intent("найди мне героя против лины") is None
    assert mm.detect_intent("я бы начал с BKB в этой игре") is None


def test_plain_find_is_way_a():
    p = plan("найди игру")
    assert p.kind == "send" and p.command == {"action": "find_match"}


def test_params_turbo_eu():
    p = plan("поставь турбо на сервере Европа")
    assert p.kind == "send"
    assert p.command["mode_ids"] == [23] and p.command["region_bits"] == [2]


def test_role_refused_without_experimental():
    p = plan("ищи рейтинг на миде")
    assert p.kind == "speak" and p.command is None


def test_ranked_needs_confirm():
    p = plan("ищи рейтинг на сервере россия")
    assert p.kind == "confirm" and p.command["match_type"] == 4


def test_blocked_states():
    assert plan("найди игру", {**MENU, "in_game": True}).kind == "speak"
    assert plan("найди игру", {**MENU, "is_searching": True}).kind == "speak"
    assert mm.plan_simple("cancel_match", MENU, "ru").kind == "speak"
    assert mm.plan_simple("accept_match", {**MENU, "can_accept_match": True}, "ru").kind == "send"
    assert plan("найди игру", {**MENU, "voice_queue": False}).kind == "speak"


def test_confirm_gate():
    t = [0.0]
    g = mm.ConfirmGate(lambda: t[0])
    p = plan("ищи рейтинг на сервере россия")
    g.arm(p, "ru")
    assert g.resolve("да")[0] == "yes"
    for phrase in ("да нет", "да не надо", "yes but wait", "cancel the search"):
        g.arm(p, "ru")
        assert g.resolve(phrase)[0] == "other" and not g.pending
    g.arm(p, "ru")
    assert g.resolve("нет")[0] == "no"
    g.arm(p, "ru")
    assert g.resolve("а что там по мете")[0] == "other" and not g.pending
    g.arm(p, "en")
    t[0] = 16
    assert g.expire_if_due() == tr("mm_confirm_expired", "en")
    g.arm(p, "ru")
    t[0] = 40
    assert g.resolve("да")[0] == "expired"


def test_english_and_unknown():
    assert plan("find a turbo match on eu west", lang="en").command["mode_ids"] == [23]
    assert plan("найди игру на сервере австралия").kind == "speak"


def test_i18n_parity():
    from string import Formatter

    def fields(text):
        return {key for _, key, _, _ in Formatter().parse(text) if key}

    for k in keys():
        ru, en = tr(k, "ru"), tr(k, "en")
        assert ru and en and k not in (ru, en)
        assert fields(ru) == fields(en), k


def test_saved_experimental_mode_cannot_bypass_flag(tmp_path):
    prefs = QueuePrefs(tmp_path / "q.json")
    prefs.save("ability_draft", ["eu_west"])
    assert plan("найди игру на сервере россия", prefs=prefs).command is None


def test_cancel_pending_find():
    assert mm.plan_simple("cancel_match", {**MENU, "busy": True}, "ru").kind == "send"
