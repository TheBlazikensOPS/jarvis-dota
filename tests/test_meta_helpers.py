"""Shared helpers for meta tests (no tests here)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx

from jarvis.meta import (CompositeMetaProvider, HeroRegistry, MetaCache, MetaService, MetaSettings,
                         OfflineProvider, OpenDotaClient, OpenDotaProvider, StratzProvider)
from jarvis.meta.errors import ProxyError

FIX = Path(__file__).parent / "fixtures" / "meta"
HERO_KEY = {109: "terrorblade", 2: "axe", 26: "lion", 35: "sniper", 64: "jakiro"}


def fx(name: str):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeClock:
    def __init__(self, t: float = 0.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, d: float) -> None:
        self.t += d


class FakeProxy:
    """ProxyClient serving STRATZ fixtures (proxy format)."""

    def __init__(self, fail: Exception | None = None, on_call=None, patch: str | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail
        self.on_call = on_call
        self.patch = patch

    def post_json(self, path: str, body: dict, timeout: float) -> dict:
        assert path == "/v1/meta/stratz"
        self.calls.append((body["query"], body["params"]))
        if self.on_call:
            self.on_call(body, timeout)
        if self.fail:
            raise self.fail
        q, p = body["query"], body["params"]
        if q == "hero_winrates":
            return fx(f"stratz_hero_winrates_pos{p['position']}.json") if p["position"] in (1, 3) else {"ok": True, "data": {"heroes": []}, "fetched_at": 1000000}
        if q in ("counters", "item_build"):
            key = HERO_KEY.get(p["hero_id"])
            name = f"stratz_{q}_{key}.json"
            if key and (Path(__file__).parent / "fixtures" / "meta" / name).exists():
                return fx(name)
            return {"ok": True, "data": {"vs": [], "items": []}, "cached": False, "fetched_at": 1000000}
        if q == "patch_info":
            d = fx("stratz_patch_info.json")
            if self.patch:
                d["data"]["patch"] = self.patch
            return d
        raise ProxyError("bad_query", 400)


def od_handler(request: httpx.Request) -> httpx.Response:
    p = request.url.path
    if p.endswith("/heroStats"):
        return httpx.Response(200, json=fx("opendota_heroStats.json"))
    if p.endswith("/heroes/109/matchups"):
        return httpx.Response(200, json=fx("opendota_matchups_terrorblade.json"))
    if p.endswith("/heroes/2/matchups"):
        return httpx.Response(200, json=fx("opendota_matchups_axe.json"))
    if p.endswith("/heroes/109/itemPopularity"):
        return httpx.Response(200, json=fx("opendota_itemPopularity_terrorblade.json"))
    if p.endswith("/constants/heroes"):
        return httpx.Response(200, json=fx("opendota_constants_heroes.json"))
    if p.endswith("/constants/items"):
        return httpx.Response(200, json=fx("opendota_constants_items.json"))
    if p.endswith("/constants/patch"):
        return httpx.Response(200, json=fx("opendota_patch.json"))
    return httpx.Response(404, json={})


def od_client(handler=od_handler, sleep=lambda s: None) -> OpenDotaClient:
    return OpenDotaClient(httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleep)


def make_service(proxy=None, handler=od_handler, cache_dir=None, clock=None, now=None, settings=None,
                 use_stratz=True) -> MetaService:
    settings = settings or MetaSettings()
    clock = clock or FakeClock(100.0)
    now = now or FakeClock(1000100.0)
    reg = HeroRegistry()
    cache = MetaCache(cache_dir, settings.ttl_s, now)
    od = od_client(handler)
    primary = StratzProvider(proxy, settings, now) if (use_stratz and proxy is not None) else None
    comp = CompositeMetaProvider(primary, OpenDotaProvider(od, settings, now), cache, OfflineProvider(reg),
                                 settings, clock, now)
    return MetaService(comp, reg, settings, cache, od, clock=clock, now=now)
