import json
import threading

import httpx

from jarvis.meta import MAX_CONTEXT_CHARS, MetaSettings, clip_lines, is_meta_request
from test_meta_helpers import FakeClock, FakeProxy, make_service, od_handler, fx


def tb_ctx(svc, **kw):
    return svc.build_context("что собирать на террорблейде", None, "ru", **kw)


def test_context_from_stratz_ru():
    proxy = FakeProxy()
    svc = make_service(proxy)
    svc.ensure_static()
    ctx = tb_ctx(svc)
    assert ctx.source == "stratz" and ctx.heroes == ["Terrorblade"] and not ctx.stale
    assert "по данным за 7 дней, Divine и выше" in ctx.text and ctx.slice.startswith("по данным за 7 дней")
    assert "Manta Style" in ctx.text and "Axe 46.0%" in ctx.text and "53.0%" in ctx.text
    assert len(ctx.text) <= MAX_CONTEXT_CHARS
    assert ctx.age_s is not None


def test_context_en_and_position():
    svc = make_service(FakeProxy())
    svc.ensure_static()
    ctx = svc.build_context("build for terrorblade", None, "en", position=1)
    assert "based on 7 days, Divine and above" in ctx.text and "position 1" in ctx.text
    assert "hero default" not in ctx.text


def test_hero_from_game_state():
    svc = make_service(FakeProxy())
    ctx = svc.build_context("что собирать", {"me": {"hero": "Terrorblade"}}, "ru")
    assert ctx.heroes == ["Terrorblade"]


def test_no_hero_no_context():
    svc = make_service(FakeProxy())
    ctx = svc.build_context("привет", None, "ru")
    assert ctx.text == "" and ctx.source == "none"


def test_ttl_cache_hit_then_expire_refetch():
    proxy = FakeProxy()
    now = FakeClock(1000100.0)
    svc = make_service(proxy, now=now)
    tb_ctx(svc)
    n1 = len(proxy.calls)
    tb_ctx(svc)
    assert len(proxy.calls) == n1  # served from cache
    now.advance(13 * 3600)
    tb_ctx(svc)
    assert len(proxy.calls) > n1


def test_cache_persisted_on_disk_and_stale_on_failure(tmp_path):
    proxy = FakeProxy()
    now = FakeClock(1000100.0)
    svc = make_service(proxy, cache_dir=tmp_path, now=now)
    tb_ctx(svc)
    assert list(tmp_path.glob("r_counters*.json"))
    now.advance(20 * 3600)
    # new service on the same dir, everything down
    def dead(req):
        raise httpx.ConnectError("down")
    svc2 = make_service(FakeProxy(fail=RuntimeError("down")), handler=dead, cache_dir=tmp_path, now=now)
    ctx = tb_ctx(svc2)
    assert ctx.source == "cache" and ctx.stale is True and "кэш (STRATZ)" in ctx.text
    assert ctx.age_s >= 20 * 3600 - 1000


def test_fallback_to_opendota_when_stratz_down():
    svc = make_service(FakeProxy(fail=RuntimeError("down")))
    svc.ensure_static()
    ctx = tb_ctx(svc)
    assert ctx.source == "opendota"
    assert "OpenDota" in ctx.text and "Позиция не учтена" in ctx.text


def test_offline_fallback():
    def dead(req):
        raise httpx.ConnectError("down")
    svc = make_service(FakeProxy(fail=RuntimeError("down")), handler=dead)
    ctx = tb_ctx(svc)
    assert ctx.source == "offline" and ctx.stale is True
    assert "Типичный билд (офлайн" in ctx.text and "Винрейт: данных нет" in ctx.text


def test_none_when_nothing():
    def dead(req):
        raise httpx.ConnectError("down")
    svc = make_service(FakeProxy(fail=RuntimeError("down")), handler=dead)
    ctx = svc.build_context("что собирать на лионе", None, "ru")  # Lion: no offline build tip may exist
    assert "данных нет" in ctx.text.lower()
    assert ctx.source in ("offline", "none")


def test_budget_slow_stratz_uses_cache_or_offline():
    clock = FakeClock(100.0)
    proxy = FakeProxy(on_call=lambda body, t: clock.advance(2.0))  # each call "takes" 2s
    svc = make_service(proxy, clock=clock)
    ctx = tb_ctx(svc)
    # answer is built from offline data (late STRATZ result is discarded), not from stratz
    assert ctx.source in ("offline", "none")
    assert len(proxy.calls) <= 4  # budget stops further requests
    # the late data was cached, next call is instant and fresh
    proxy.on_call = None
    n = len(proxy.calls)
    ctx2 = tb_ctx(svc)
    assert ctx2.source == "stratz"


def test_budget_real_timeout_is_passed():
    seen = []
    proxy = FakeProxy(on_call=lambda body, t: seen.append(t))
    svc = make_service(proxy)
    tb_ctx(svc)
    assert seen and all(t <= 1.5 for t in seen)


def test_context_size_hard_limit():
    lines = ["header"] + [f"line {i} " + "x" * 200 for i in range(40)]
    out = clip_lines(lines)
    assert len(out) <= MAX_CONTEXT_CHARS and out.startswith("header")
    assert len(clip_lines(["y" * 5000])) <= MAX_CONTEXT_CHARS


def test_patch_change_clears_cache():
    proxy = FakeProxy()
    now = FakeClock(1000100.0)
    svc = make_service(proxy, now=now)
    comp = svc.provider
    tb_ctx(svc)
    assert svc.cache.get("counters:109:1:-:7") is not None
    assert comp.check_patch(force=True) is False  # same patch
    assert svc.cache.get("counters:109:1:-:7") is not None
    proxy.patch = "7.38"
    assert comp.check_patch(force=True) is True
    assert svc.cache.get("counters:109:1:-:7") is None
    assert svc.cache.get_meta("patch")["patch"] == "7.38"


def test_static_constants_names_items_and_new_hero():
    svc = make_service(FakeProxy())
    assert svc.catalog.name(147) is None
    svc.ensure_static()
    assert svc.catalog.name(147) == "Manta Style"
    assert [h.hero_id for h in svc.resolve_heroes("newguy hero")] == [999]


def test_prefetch_async_daemon_and_cache():
    proxy = FakeProxy()
    svc = make_service(proxy)
    t = svc.prefetch_popular_async(top_per_position=1)
    assert t.daemon
    t.join(10)
    assert not t.is_alive()
    assert svc.cache.get("hero_winrates:0:1:DIVINE_IMMORTAL:7") is not None
    assert svc.cache.get("counters:109:1:-:7") is not None


def test_prefetch_never_raises():
    def dead(req):
        raise RuntimeError("boom")
    svc = make_service(FakeProxy(fail=RuntimeError("x")), handler=dead)
    t = svc.prefetch_popular_async()
    t.join(10)
    assert not t.is_alive()


def test_is_meta_request():
    assert is_meta_request("что собирать на террорблейде") and is_meta_request("what is the meta")
    assert not is_meta_request("привет")
