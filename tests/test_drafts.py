import json

import httpx
import pytest

from jarvis.drafts import (DraftState, LuaDraftSource, TelemetryDraftSource, VoiceDraftSource,
                           build_draft_advice, is_draft_request, merge_states, parse_position)
from test_meta_helpers import FakeProxy, make_service


@pytest.fixture(scope="module")
def svc():
    return make_service(FakeProxy())


@pytest.mark.parametrize("t", ["что пикнуть против них", "кого брать", "нужен контрпик", "what should I pick",
                               "counter pick please", "help me with draft", "Против них что лучше?"])
def test_is_draft_request_true(t):
    assert is_draft_request(t)


@pytest.mark.parametrize("t", ["что собирать на акс", "привет", "сколько времени", "what is the time"])
def test_is_draft_request_false(t):
    assert not is_draft_request(t)


@pytest.mark.parametrize("t,p", [
    ("я на тройке", 3), ("играю мид", 2), ("я на миду", 2), ("сейф лайн", 1), ("изи", 1), ("оффлейн", 3),
    ("я саппорт", 4), ("четвёрка", 4), ("пятёрка", 5), ("керри", 1), ("pos 2", 2), ("I play position 4", 4),
    ("позиция 5", 5), ("hard support", 5), ("мидас купить", None), ("привет", None),
])
def test_parse_position(t, p):
    assert parse_position(t) == p


def test_voice_ru(svc):
    st = VoiceDraftSource("у врагов Axe, Lion, Terrorblade, Sniper и Jakiro, я на тройке", svc.registry).get()
    assert [h.name_en for h in st.enemy] == ["Axe", "Lion", "Terrorblade", "Sniper", "Jakiro"]
    assert st.position == 3 and st.ally == []


def test_voice_en_and_allies(svc):
    st = VoiceDraftSource("enemy has Axe and Lion, my allies are Pudge and Slardar, I play position 2", svc.registry).get()
    assert [h.name_en for h in st.enemy] == ["Axe", "Lion"]
    assert [h.name_en for h in st.ally] == ["Pudge", "Slardar"]
    assert st.position == 2


def test_voice_ru_allies_and_pool(svc):
    st = VoiceDraftSource("мои союзники пудж и сларк, у врагов акс, в пуле лион и антимаг", svc.registry).get()
    assert [h.name_en for h in st.ally] == ["Pudge", "Slark"]
    assert [h.name_en for h in st.enemy] == ["Axe"]
    assert [h.name_en for h in st.pool] == ["Lion", "Anti-Mage"]


def test_voice_none(svc):
    assert VoiceDraftSource("привет", svc.registry).get() is None


def test_telemetry_source(svc):
    game = {"me": {"hero": "Slardar"}, "allies": [{"hero": "Pudge"}],
            "enemies": [{"hero": "Axe", "items": ["item_ghost"]}, {"hero": "Terrorblade"}, {"hero": "???"}]}
    st = TelemetryDraftSource(svc.registry, lambda: game).get()
    assert st.me.name_en == "Slardar" and [h.name_en for h in st.ally] == ["Pudge"]
    assert [h.name_en for h in st.enemy] == ["Axe", "Terrorblade"]
    assert TelemetryDraftSource(svc.registry, {}).get() is None


def test_lua_stub():
    assert LuaDraftSource().get() is None and LuaDraftSource.UNVERIFIED


def test_merge(svc):
    a = DraftState(position=2)
    b = DraftState(enemy=svc.registry.resolve_heroes("axe"))
    m = merge_states(a, b)
    assert m.position == 2 and m.enemy


def advice(svc, text="у врагов Axe, Lion, Terrorblade, Sniper и Jakiro, я на тройке"):
    st = VoiceDraftSource(text, svc.registry).get()
    return build_draft_advice(st, svc, "ru")


def test_picks_with_fact(svc):
    a = advice(svc)
    assert not a.no_data and a.source == "stratz"
    assert 1 <= len(a.picks) <= 3
    top = a.picks[0]
    assert top.hero.name_en == "Mars"  # best mean counter vs this enemy team in fixtures
    assert top.vs_enemy is not None and top.vs_winrate is not None and top.vs_winrate > 0.5
    assert all(p.hero.name_en not in ("Axe", "Lion", "Terrorblade", "Sniper", "Jakiro") for p in a.picks)
    assert a.avoid  # something is bad against this team


def test_card_context_spoken(svc):
    a = advice(svc)
    for lang in ("ru", "en"):
        lines = a.card_lines(lang)
        assert 1 <= len(lines) <= 10 and all(len(x) <= 60 for x in lines)
        sp = a.spoken(lang)
        assert sp.count(". ") + 1 <= 3 and ("Mars" in sp or "Марс" in sp)
    ctx = a.to_context()
    assert len(json.dumps(ctx, ensure_ascii=False)) <= 1800
    assert ctx["picks"][0]["hero"] == "Mars" and ctx["picks"][0]["winrate_vs"] > 0.5
    assert "по данным за 7 дней, Divine и выше" in a.spoken("ru")
    assert "based on 7 days, Divine and above" in a.spoken("en")


def test_items_from_rules(svc):
    a = advice(svc, "против акса и терорблейда")
    assert any(i.name == "Silver Edge" for i in a.items)  # Axe is a fat passive hero


def test_pool_restricts_candidates(svc):
    a = advice(svc, "у врагов Axe, Lion, я на тройке, в пуле Slardar и Pudge")
    assert {p.hero.name_en for p in a.picks} <= {"Slardar", "Pudge"}


def test_no_enemies(svc):
    a = build_draft_advice(DraftState(position=3), svc, "ru")
    assert a.no_enemies and "враг" in a.spoken("ru").lower()
    assert build_draft_advice(None, svc, "en").card_lines("en")


def test_no_data_is_honest():
    def dead(req):
        raise httpx.ConnectError("down")
    s = make_service(FakeProxy(fail=RuntimeError("down")), handler=dead)
    st = VoiceDraftSource("у врагов Axe, Lion, я на тройке", s.registry).get()
    a = build_draft_advice(st, s, "ru")
    assert a.no_data and not a.picks
    assert "данных" in a.spoken("ru") and "нет" in a.spoken("ru")
    assert any("Данных нет" in x for x in a.card_lines("ru"))
    assert a.to_context()["no_data"] is True


def test_opendota_fallback_still_advises():
    s = make_service(FakeProxy(fail=RuntimeError("down")))
    st = VoiceDraftSource("у врагов Axe и Terrorblade", s.registry).get()  # no position
    a = build_draft_advice(st, s, "en")
    assert a.source == "opendota" and a.position is None
    assert a.card_lines("en")
