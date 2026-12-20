"""CompositeMetaProvider: STRATZ -> OpenDota -> cache -> offline."""
from __future__ import annotations

import dataclasses
import logging
import time
from typing import Any, Callable

from .cache import MetaCache
from .models import Budget, MetaResult, MetaSettings, Slice
from .provider import hid

log = logging.getLogger("jarvis.meta")


class CompositeMetaProvider:
    def __init__(self, primary: Any, secondary: Any, cache: MetaCache, offline: Any,
                 settings: MetaSettings | None = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], float] = time.time, patch_ttl_s: float = 3600.0):
        self.primary = primary
        self.secondary = secondary
        self.cache = cache
        self.offline = offline
        self.settings = settings or MetaSettings()
        self.clock = clock
        self._now = now
        self._patch_ttl = patch_ttl_s
        self._last_patch_try: float | None = None
        self.last_errors: list[str] = []

    # ---- core -----------------------------------------------------------
    def _key(self, kind: str, hero_id: int, position: int | None, bracket: str | None) -> str:
        return f"{kind}:{hero_id}:{position or 0}:{bracket or '-'}:{self.settings.days}"

    def _get(self, kind: str, method: str, args: tuple, hero_id: int, position: int | None,
             bracket: str | None, budget: Budget | None, ttl_s: float | None = None,
             refresh: bool = False, check_patch: bool = True) -> MetaResult:
        budget = budget or Budget(self.settings.budget_s, self.clock)
        if check_patch:
            self._maybe_check_patch(budget)
        key = self._key(kind, hero_id, position, bracket)
        entry = self.cache.get(key)
        if entry and not refresh and self.cache.is_fresh(entry, ttl_s):
            return dataclasses.replace(entry, stale=False, cached=True, origin=entry.source)
        errors: list[str] = []
        for p in (self.primary, self.secondary):
            if p is None:
                continue
            if budget.expired:
                errors.append("budget")
                break
            try:
                r = getattr(p, method)(*args, budget=budget)
            except Exception as e:  # provider errors must never break the answer
                errors.append(f"{getattr(p, 'name', '?')}: {e.__class__.__name__}: {e}")
                continue
            if r.empty:
                errors.append(f"{getattr(p, 'name', '?')}: empty")
                continue
            self.cache.put(key, r)
            if budget.expired:  # arrived too late for this answer: keep for next time
                errors.append(f"{getattr(p, 'name', '?')}: late")
                break
            ttl = self.cache.ttl_s if ttl_s is None else ttl_s
            r.stale = r.fetched_at is not None and (self._now() - r.fetched_at) >= ttl
            self.last_errors = errors
            return r
        self.last_errors = errors
        if entry:
            return dataclasses.replace(entry, source="cache", origin=entry.source, stale=True, cached=True)
        r = getattr(self.offline, method)(*args, budget=budget)
        if r.empty:
            return dataclasses.replace(r, source="none")
        return r

    # ---- patch handling -----------------------------------------------
    def _maybe_check_patch(self, budget: Budget) -> None:
        now = self._now()
        if self._last_patch_try is not None and now - self._last_patch_try < min(self.cache.ttl_s, 3 * 3600):
            return
        stored = self.cache.get_meta("patch")
        if stored and now - float(stored.get("checked_at", 0)) < min(self.cache.ttl_s, 3 * 3600):
            self._last_patch_try = now
            return
        self.check_patch(budget.sub(0.5), force=True)

    def check_patch(self, budget: Budget | None = None, force: bool = False) -> bool:
        """Fetch patch_info; wipe the cache if the patch changed. Returns True when wiped."""
        self._last_patch_try = self._now()
        try:
            r = self._get("patch_info", "patch_info", (), 0, None, None, budget or Budget(self.settings.budget_s, self.clock),
                          ttl_s=self._patch_ttl, refresh=force, check_patch=False)
        except Exception:
            return False
        if r.empty or r.source in ("offline", "none", "cache"):
            return False
        cur = {"patch": r.data.patch, "patch_id": r.data.patch_id, "checked_at": self._now()}
        stored = self.cache.get_meta("patch")
        changed = bool(stored) and (stored.get("patch") != cur["patch"] or stored.get("patch_id") != cur["patch_id"])
        if changed:
            log.info("meta: patch changed %s -> %s, cache cleared", stored.get("patch"), cur["patch"])
            self.cache.clear()
        self.cache.set_meta("patch", cur)
        return changed

    # ---- MetaProvider ---------------------------------------------------
    def hero_winrates(self, position: int, bracket: str | None = None, budget: Budget | None = None) -> MetaResult:
        bracket = bracket or self.settings.bracket
        return self._get("hero_winrates", "hero_winrates", (position, bracket), 0, position, bracket, budget)

    def counters(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._get("counters", "counters", (hero, position), hid(hero), position, None, budget)

    def synergies(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._get("synergies", "synergies", (hero, position), hid(hero), position, None, budget)

    def item_build(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._get("item_build", "item_build", (hero, position), hid(hero), position, None, budget)

    def patch_info(self, budget: Budget | None = None) -> MetaResult:
        return self._get("patch_info", "patch_info", (), 0, None, None, budget, ttl_s=self._patch_ttl,
                         check_patch=False)
