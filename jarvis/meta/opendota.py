"""OpenDota adapter (no key). Position is not available in OpenDota."""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

import httpx

from .errors import NotSupported, ProviderUnavailable, RateLimited
from .models import (Budget, ItemEntry, MatchupEntry, MetaResult, MetaSettings, PatchInfo, Slice,
                     WinrateEntry, timeout_for)
from .provider import hid
from .registry import position_fits

log = logging.getLogger("jarvis.meta")

BASE = "https://api.opendota.com/api"
# heroStats rank-bracket fields "<n>_pick"/"<n>_win": 1 Herald ... 7 Divine, 8 Immortal. UNVERIFIED (from memory).
_BRACKET_FIELDS = {
    "DIVINE_IMMORTAL": (7, 8),
    "LEGEND_ANCIENT": (5, 6),
    "ALL": (1, 2, 3, 4, 5, 6, 7, 8),
}
_PHASE_KEYS = {"start_game_items": "start", "early_game_items": "early",
               "mid_game_items": "mid", "late_game_items": "late"}


class OpenDotaClient:
    def __init__(self, http: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 max_retry_wait_s: float = 2.0, base_url: str = BASE):
        self._http = http or httpx.Client()
        self._sleep = sleep
        self._max_wait = max_retry_wait_s
        self._base = base_url.rstrip("/")

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float:
        try:
            return max(0.0, float(resp.headers.get("Retry-After", "1")))
        except ValueError:
            return 1.0

    def get_json(self, path: str, budget: Budget | None = None, params: dict | None = None) -> Any:
        url = self._base + path
        for attempt in (0, 1):
            try:
                resp = self._http.get(url, params=params, timeout=timeout_for(budget))
            except httpx.HTTPError as e:
                raise ProviderUnavailable(f"opendota network error: {e.__class__.__name__}") from e
            if resp.status_code == 429:
                ra = self._retry_after(resp)
                if attempt == 1 or ra > self._max_wait or (budget is not None and ra >= budget.remaining()):
                    raise RateLimited("opendota rate limit (429)", retry_after=ra)
                self._sleep(ra)
                continue
            if resp.status_code >= 400:
                raise ProviderUnavailable(f"opendota http {resp.status_code}", status=resp.status_code)
            try:
                return resp.json()
            except ValueError as e:
                raise ProviderUnavailable("opendota bad json") from e
        raise RateLimited("opendota rate limit (429)")  # pragma: no cover


class OpenDotaProvider:
    name = "opendota"

    def __init__(self, client: OpenDotaClient, settings: MetaSettings | None = None,
                 now: Callable[[], float] = time.time, max_items_per_phase: int = 8):
        self.client = client
        self.settings = settings or MetaSettings()
        self._now = now
        self._max_items = max_items_per_phase

    def _res(self, kind: str, data: Any, sl: Slice, **kw: Any) -> MetaResult:
        return MetaResult(kind=kind, data=data, source="opendota", fetched_at=self._now(), stale=False, slice=sl, **kw)

    def hero_winrates(self, position: int, bracket: str | None = None, budget: Budget | None = None) -> MetaResult:
        bracket = bracket or self.settings.bracket
        fields = _BRACKET_FIELDS.get(bracket, _BRACKET_FIELDS["ALL"])
        rows = self.client.get_json("/heroStats", budget)
        if not isinstance(rows, list):
            raise ProviderUnavailable("heroStats: unexpected shape")
        out: list[WinrateEntry] = []
        have_fields = False
        for r in rows:
            try:
                hero_id = int(r["id"])
            except (KeyError, TypeError, ValueError):
                continue
            picks = wins = 0
            for n in fields:
                if f"{n}_pick" in r:
                    have_fields = True
                picks += int(r.get(f"{n}_pick") or 0)
                wins += int(r.get(f"{n}_win") or 0)
            if picks <= 0:
                continue
            if position and not position_fits(r.get("roles") or [], position):
                continue
            out.append(WinrateEntry(hero_hid(hero_id), picks, wins, wins / picks))
        if not have_fields:
            raise ProviderUnavailable("heroStats: no rank fields")
        return self._res("hero_winrates", out, Slice(None, bracket), position=position, position_mode="roles",
                         note="position approximated by hero roles")

    def counters(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        h = hid(hero)
        rows = self.client.get_json(f"/heroes/{h}/matchups", budget)
        if not isinstance(rows, list):
            raise ProviderUnavailable("matchups: unexpected shape")
        out = []
        for r in rows:
            try:
                g = int(r["games_played"])
                # UNVERIFIED: "wins" = wins of the requested hero against hero_id.
                w = int(r["wins"])
                if g > 0:
                    out.append(MatchupEntry(int(r["hero_id"]), g, w / g))
            except (KeyError, TypeError, ValueError):
                continue
        return self._res("counters", out, Slice(None, "ALL"), position=position, position_mode="ignored",
                         hero_id=h, note="OpenDota has no position or rank filter here")

    def synergies(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        raise NotSupported("OpenDota has no synergy data")

    def item_build(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        h = hid(hero)
        obj = self.client.get_json(f"/heroes/{h}/itemPopularity", budget)
        if not isinstance(obj, dict):
            raise ProviderUnavailable("itemPopularity: unexpected shape")
        out: list[ItemEntry] = []
        for key, phase in _PHASE_KEYS.items():
            d = obj.get(key) or {}
            pairs = []
            for k, v in d.items():
                try:
                    pairs.append((int(k), int(v)))
                except (TypeError, ValueError):
                    continue
            pairs.sort(key=lambda x: -x[1])
            for iid, cnt in pairs[: self._max_items]:
                out.append(ItemEntry(iid, phase, cnt, None))
        return self._res("item_build", out, Slice(None, "ALL"), position=position, position_mode="ignored",
                         hero_id=h)

    def patch_info(self, budget: Budget | None = None) -> MetaResult:
        rows = self.client.get_json("/constants/patch", budget)  # UNVERIFIED shape: [{"id":58,"name":"7.37"},...]
        if not isinstance(rows, list) or not rows:
            raise ProviderUnavailable("patch: unexpected shape")
        try:
            last = max(rows, key=lambda r: int(r.get("id", 0)))
            info = PatchInfo(str(last["name"]), int(last.get("id", 0)))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ProviderUnavailable("patch: bad rows") from e
        return self._res("patch_info", info, Slice(None, "ALL"))


def hero_hid(x: int) -> int:
    return int(x)
