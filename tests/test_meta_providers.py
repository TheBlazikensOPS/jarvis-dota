import httpx
import pytest

from jarvis.meta import (HttpProxyClient, MetaSettings, OpenDotaProvider, ProviderUnavailable, RateLimited,
                         StratzProvider)
from jarvis.meta.errors import ProxyError
from test_meta_helpers import FakeProxy, fx, od_client, od_handler


def od(handler=od_handler, sleep=lambda s: None):
    return OpenDotaProvider(od_client(handler, sleep), MetaSettings(), now=lambda: 5.0)


def test_opendota_winrates_divine_sum():
    r = od().hero_winrates(1, "DIVINE_IMMORTAL")
    tb = next(e for e in r.data if e.hero_id == 109)
    assert tb.matches == 1000 and tb.wins == 522 and r.source == "opendota"
    assert r.position_mode == "roles" and all(e.hero_id != 26 for e in r.data)  # Lion is not pos 1


def test_opendota_all_brackets_includes_ancient():
    r = od().hero_winrates(0, "ALL")
    assert next(e for e in r.data if e.hero_id == 109).matches == 1900


def test_opendota_counters_items_patch():
    p = od()
    c = p.counters(109, 1)
    assert c.position_mode == "ignored" and abs(c.data[0].winrate - 0.45) < 1e-9
    it = p.item_build(109, 1)
    assert {e.phase for e in it.data} == {"start", "early", "mid", "late"}
    assert it.data[0].item_id == 44 and it.data[0].pickrate is None
    pi = p.patch_info()
    assert pi.data.patch == "7.37" and pi.data.patch_id == 58


def test_opendota_429_retry_once_then_ok():
    state = {"n": 0}
    slept = []

    def h(req):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return od_handler(req)

    r = od(h, slept.append).hero_winrates(1)
    assert state["n"] == 2 and slept == [1.0] and r.data


def test_opendota_429_twice_raises():
    def h(req):
        return httpx.Response(429, headers={"Retry-After": "1"})

    with pytest.raises(RateLimited) as ei:
        od(h).counters(109, 1)
    assert ei.value.retry_after == 1.0


def test_opendota_429_long_retry_after_no_sleep():
    slept = []
    with pytest.raises(RateLimited):
        od(lambda r: httpx.Response(429, headers={"Retry-After": "60"}), slept.append).counters(109, 1)
    assert slept == []


def test_opendota_http_error_and_bad_json():
    with pytest.raises(ProviderUnavailable):
        od(lambda r: httpx.Response(500)).counters(109, 1)
    with pytest.raises(ProviderUnavailable):
        od(lambda r: httpx.Response(200, content=b"not json")).counters(109, 1)


def test_stratz_parsing():
    proxy = FakeProxy()
    p = StratzProvider(proxy, MetaSettings(), now=lambda: 5.0)
    r = p.hero_winrates(1, "DIVINE_IMMORTAL")
    assert r.source == "stratz" and r.fetched_at == 1000000 and r.slice.days == 7
    assert proxy.calls[0] == ("hero_winrates", {"position": 1, "bracket": "DIVINE_IMMORTAL", "days": 7})
    assert r.data[0].hero_id == 109 and 0.5 < r.data[0].winrate < 0.6
    c = p.counters(109, 1)
    assert proxy.calls[-1] == ("counters", {"hero_id": 109, "position": 1, "days": 7})
    assert any(e.hero_id == 2 and e.winrate == 0.46 for e in c.data)
    it = p.item_build(109, 1)
    assert it.data[0].phase == "start" and it.data[0].pickrate == 0.8
    assert p.patch_info().data.patch == "7.37"


@pytest.mark.parametrize("err,exc", [
    (ProxyError("quota_exceeded", 429, "install", 2000000), RateLimited),
    (ProxyError("upstream_error", 502), ProviderUnavailable),
    (RuntimeError("boom"), ProviderUnavailable),
])
def test_stratz_errors(err, exc):
    p = StratzProvider(FakeProxy(fail=err), MetaSettings())
    with pytest.raises(exc) as ei:
        p.counters(109, 1)
    if exc is RateLimited:
        assert ei.value.scope == "install" and ei.value.reset_at == 2000000


def test_stratz_disabled_cooldown():
    now = 100.0
    proxy = FakeProxy(fail=ProxyError("stratz_disabled", 503))
    provider = StratzProvider(proxy, now=lambda: now)
    for now in (100.0, 1899.9):
        with pytest.raises(ProviderUnavailable):
            provider.patch_info()
    assert len(proxy.calls) == 1
    proxy.fail = None
    now = 1900.0
    assert provider.patch_info().data.patch == "7.37"
    assert len(proxy.calls) == 2


def test_http_proxy_client_headers_and_errors():
    seen = {}

    def h(req: httpx.Request):
        seen["h"] = dict(req.headers)
        seen["body"] = req.content
        if req.url.path.endswith("/v1/meta/stratz"):
            import json
            q = json.loads(req.content)["query"]
            if q == "patch_info":
                return httpx.Response(200, json=fx("stratz_patch_info.json"))
            if q == "counters":
                return httpx.Response(429, json=fx("stratz_error_429.json"))
            return httpx.Response(502, json=fx("stratz_error_502.json"))
        return httpx.Response(404)

    pc = HttpProxyClient("https://proxy.example/", httpx.Client(transport=httpx.MockTransport(h)),
                         {"X-Jarvis-Install": "abc", "X-Jarvis-Version": "1.0"})
    p = StratzProvider(pc, MetaSettings())
    assert p.patch_info().data.patch == "7.37"
    assert seen["h"]["x-jarvis-install"] == "abc" and seen["h"]["x-jarvis-version"] == "1.0"
    with pytest.raises(RateLimited) as ei:
        p.counters(109, 1)
    assert ei.value.reset_at == 2000000
    with pytest.raises(ProviderUnavailable):
        p.item_build(109, 1)
