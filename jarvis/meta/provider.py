from __future__ import annotations

from typing import Protocol

from .models import Budget, HeroRef, MetaResult


class MetaProvider(Protocol):
    def hero_winrates(self, position: int, bracket: str | None = None, budget: Budget | None = None) -> MetaResult: ...
    def counters(self, hero: HeroRef | int, position: int, budget: Budget | None = None) -> MetaResult: ...
    def synergies(self, hero: HeroRef | int, position: int, budget: Budget | None = None) -> MetaResult: ...
    def item_build(self, hero: HeroRef | int, position: int, budget: Budget | None = None) -> MetaResult: ...
    def patch_info(self, budget: Budget | None = None) -> MetaResult: ...


def hid(hero: "HeroRef | int") -> int:
    return int(getattr(hero, "hero_id", hero))
