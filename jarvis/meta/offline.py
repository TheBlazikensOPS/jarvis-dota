"""Offline fallback from dota_kb_data.json (no winrates, only typical builds from hero tips)."""
from __future__ import annotations

import re
from typing import Any

from .models import Budget, ItemEntry, MetaResult, PatchInfo, Slice
from .provider import hid
from .registry import HeroRegistry


class OfflineProvider:
    name = "offline"

    def __init__(self, registry: HeroRegistry):
        self.registry = registry

    def _res(self, kind: str, data: Any, **kw: Any) -> MetaResult:
        return MetaResult(kind=kind, data=data, source="offline", fetched_at=None, stale=True,
                          slice=Slice(None, "ALL"), position_mode="ignored", **kw)

    def hero_winrates(self, position: int, bracket: str | None = None, budget: Budget | None = None) -> MetaResult:
        return self._res("hero_winrates", [], position=position)

    def counters(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._res("counters", [], position=position, hero_id=hid(hero))

    def synergies(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        return self._res("synergies", [], position=position, hero_id=hid(hero))

    def item_build(self, hero: Any, position: int, budget: Budget | None = None) -> MetaResult:
        h = hid(hero)
        info = self.registry.info(h)
        out: list[ItemEntry] = []
        m = re.search(r"Типичный билд:\s*([^.]+)", info.tip) if info else None
        if m:
            segs = [s.strip() for s in m.group(1).split("->") if s.strip()]
            n = len(segs)
            for i, seg in enumerate(segs):
                phase = "early" if i < 1 else ("mid" if i < max(2, n - 2) else "late")
                for alt in seg.split("/"):
                    alt = alt.strip()
                    if alt:
                        out.append(ItemEntry(0, phase, 0, None, alt))
        return self._res("item_build", out, position=position, hero_id=h,
                         note="typical build from offline base, phases approximate")

    def patch_info(self, budget: Budget | None = None) -> MetaResult:
        return self._res("patch_info", PatchInfo(""))
