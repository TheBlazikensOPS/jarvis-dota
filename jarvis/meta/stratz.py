"""STRATZ adapter: only through the Cloudflare proxy (ProxyClient)."""
from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Protocol

import httpx

from .errors import ProviderUnavailable, ProxyError, RateLimited
from .models import (BRACKETS, Budget, ItemEntry, MatchupEntry, MetaResult, MetaSettings, PatchInfo,
                     PHASES, Slice, WinrateEntry, timeout_for)
from .provider import hid

STRATZ_PATH = "/v1/meta/stratz"


class ProxyClient(Protocol):
    def post_json(self, path: str, body: dict, timeout: float) -> dict: ...


class HttpProxyClient:
    """Reference ProxyClient over an injected httpx.Client (headers: X-Jarvis-Install, X-Jarvis-Version)."""

    def __init__(self, base_url: str, http: httpx.Client,
                 headers: Mapping[str, str] | Callable[[], Mapping[str, str]] | None = None):
        self._base = base_url.rstrip("/")
        self._http = http
        self._headers = headers or {}

    def post_json(self, path: str, body: dict, timeout: float) -> dict:
        h = dict(self._headers() if callable(self._headers) else self._headers)
        try:
            resp = self._http.post(self._base + path, json=body, headers=h, timeout=timeout)
        except httpx.HTTPError as e:
            raise ProxyError("network_error", 0) from e
        try:
            obj = resp.json()
        except ValueError:
            obj = {}
        if resp.status_code >= 400:
            raise ProxyError(str(obj.get("code") or "http_error"), resp.status_code,
                             obj.get("scope"), obj.get("reset_at"))
        return obj


def _f(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _wr(v: Any) -> float | None:
    w = _f(v)
    if w is None:
        return None
    return w / 100.0 if w > 1.0 else w


class StratzProvider:
    name = "stratz"

    def __init__(self, proxy: ProxyClient, settings: MetaSettings | None = None,
                 now: Callable[[], float] = time.time):
        self.proxy = proxy
        self.settings = settings or MetaSettings()
        self._now = now
        self._disabled_until: float = 0.0

    def _call(self, query: str, params: dict, budget: Budget | None) -> tuple[Any, float]:
        if self._now() < self._disabled_until:
            raise ProviderUnavailable("stratz error: stratz_disabled", status=503)
        try:
            resp = self.proxy.post_json(STRATZ_PATH, {"query": query, "params": params}, timeout_for(budget))
        except Exception as e:  # ProxyError or a duck-typed equivalent
            status = getattr(e, "status", None)
            code = getattr(e, "code", None)
            if code == "quota_exceeded" or status == 429:
                raise RateLimited(f"stratz quota: {code}", scope=getattr(e, "scope", None),
                                  reset_at=getattr(e, "reset_at", None)) from e
            if code == "stratz_disabled":
                self._disabled_until = self._now() + 1800.0
            raise ProviderUnavailable(f"stratz error: {code or e.__class__.__name__}", status=status) from e
        if not isinstance(resp, dict) or not resp.get("ok") or "data" not in resp:
            raise ProviderUnavailable("stratz: bad response")
        fa = _f(resp.get("fetched_at"))
        return resp["data"], (fa if fa else self._now())

    def _slice(self, bracket: str | None = None) -> Slice:
        return Slice(self.settings.days, bracket or self.settings.bracket)

    def _mk(self, kind: str, data: Any, fetched: float, sl: Slice, **kw: Any) -> MetaResult:
        return MetaResult(kind=kind, data=data, source="stratz", fetched_at=fetched, stale=False, slice=sl, **kw)

    def hero_winrates(self, position: int, bracket: str | None = None, budget: Budget | None = None) -> MetaResult:
        bracket = bracket if bracket in BRACKETS else self.settings.bracket
        pos = min(5, max(1, int(position or 1)))
        data, fa = self._call("hero_winrates", {"position": pos, "bracket": bracket, "days": self.settings.days}, budget)
        out = []
        for r in (data or {}).get("heroes") or []:
            try:
                m = int(r["matches"])
                w = int(r.get("wins") or 0)
                wr = _wr(r.get("winrate"))
                if wr is None:
                    wr = w / m if m else None
                if wr is not None and m > 0:
                    out.append(WinrateEntry(int(r["hero_id"]), m, w, wr))
            except (KeyError, TypeError, ValueError):
                continue
        return self._mk("hero_winrates", out, fa, self._slice(bracket), position=pos)

    def _matchups(self, kind: str, field: str, hero: Any, position: int, budget: Budget | None) -> MetaResult:
        h = hid(hero)
        pos = min(5, max(1, int(position or 1)))
        # The proxy contract has no bracket param for these; the Worker default is assumed (UNVERIFIED).
        data, fa = self._call(kind, {"hero_id": h, "position": pos, "days": self.settings.days}, budget)
        out = []
        for r in (data or {}).get(field) or []:
            try:
                wr = _wr(r.get("winrate"))
                m = int(r["matches"])
                if wr is not None and m > 0:
                    out.append(MatchupEntry(int(r["hero_id"]), m, wr))
            except (KeyError, TypeError, ValueError):
                continue
        return self._mk(kind, out, fa, self._slice(), position=pos, hero_id=h)

    def counters(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._matchups("counters", "vs", hero, position, budget)

    def synergies(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._matchups("synergies", "with", hero, position, budget)

    def item_build(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        h = hid(hero)
        pos = min(5, max(1, int(position or 1)))
        data, fa = self._call("item_build", {"hero_id": h, "position": pos, "days": self.settings.days}, budget)
        out = []
        for r in (data or {}).get("items") or []:
            try:
                ph = r.get("phase")
                if ph in PHASES:
                    out.append(ItemEntry(int(r["item_id"]), ph, int(r.get("matches") or 0), _wr(r.get("pickrate"))))
            except (KeyError, TypeError, ValueError):
                continue
        return self._mk("item_build", out, fa, self._slice(), position=pos, hero_id=h)

    def patch_info(self, budget: Budget | None = None) -> MetaResult:
        data, fa = self._call("patch_info", {}, budget)
        try:
            info = PatchInfo(str(data["patch"]), int(data.get("patch_id") or 0))
        except (KeyError, TypeError, ValueError) as e:
            raise ProviderUnavailable("stratz: bad patch_info") from e
        return self._mk("patch_info", info, fa, self._slice())
