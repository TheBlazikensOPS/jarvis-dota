"""Data models shared by the meta providers."""
from __future__ import annotations

import time
from dataclasses import dataclass, asdict, field
from typing import Any, Callable

BRACKETS = ("DIVINE_IMMORTAL", "LEGEND_ANCIENT", "ALL")
PHASES = ("start", "early", "mid", "late")
SOURCES = ("stratz", "opendota", "cache", "offline", "none")

_BRACKET_LABEL = {
    "DIVINE_IMMORTAL": ("Divine и выше", "Divine and above"),
    "LEGEND_ANCIENT": ("Legend и Ancient", "Legend and Ancient"),
    "ALL": ("все ранги", "all ranks"),
}


def ru_plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 100 in (11, 12, 13, 14):
        return many
    if n % 10 == 1:
        return one
    if n % 10 in (2, 3, 4):
        return few
    return many


@dataclass(frozen=True)
class HeroRef:
    hero_id: int
    name_en: str
    name_ru: str = ""

    def name(self, lang: str = "ru") -> str:
        return (self.name_ru or self.name_en) if lang == "ru" else self.name_en


@dataclass(frozen=True)
class Slice:
    days: int | None
    bracket: str

    def key(self) -> str:
        return f"{self.days or 0}d:{self.bracket}"

    def label(self, lang: str = "ru") -> str:
        ru, en = _BRACKET_LABEL.get(self.bracket, (self.bracket, self.bracket))
        if lang == "ru":
            if self.days:
                return f"по данным за {self.days} {ru_plural(self.days, 'день', 'дня', 'дней')}, {ru}"
            return f"по данным за недавний период, {ru}"
        if self.days:
            return f"based on {self.days} {'day' if self.days == 1 else 'days'}, {en}"
        return f"based on recent data, {en}"


@dataclass
class WinrateEntry:
    hero_id: int
    matches: int
    wins: int
    winrate: float


@dataclass
class MatchupEntry:
    hero_id: int
    matches: int
    winrate: float


@dataclass
class ItemEntry:
    item_id: int
    phase: str
    matches: int
    pickrate: float | None = None
    name: str | None = None


@dataclass
class PatchInfo:
    patch: str
    patch_id: int = 0

    def __bool__(self) -> bool:
        return bool(self.patch)


_KIND_CLS = {
    "hero_winrates": WinrateEntry,
    "counters": MatchupEntry,
    "synergies": MatchupEntry,
    "item_build": ItemEntry,
}


@dataclass
class MetaResult:
    kind: str
    data: Any
    source: str
    fetched_at: float | None
    stale: bool
    slice: Slice
    position: int | None = None
    position_mode: str = "exact"  # exact | roles | ignored
    hero_id: int | None = None
    note: str = ""
    origin: str = ""   # original source when source == "cache"
    cached: bool = False

    @property
    def empty(self) -> bool:
        return not self.data

    def age_s(self, now: float | None = None) -> int | None:
        if self.fetched_at is None:
            return None
        return max(0, int((now if now is not None else time.time()) - self.fetched_at))


def encode_result(r: MetaResult) -> dict:
    data = asdict(r.data) if r.kind == "patch_info" and r.data else (
        [asdict(x) for x in r.data] if isinstance(r.data, list) else None)
    return {
        "v": 1, "kind": r.kind, "source": r.origin or r.source, "fetched_at": r.fetched_at,
        "slice": {"days": r.slice.days, "bracket": r.slice.bracket},
        "position": r.position, "position_mode": r.position_mode, "hero_id": r.hero_id,
        "note": r.note, "data": data,
    }


def decode_result(obj: dict) -> MetaResult:
    kind = obj["kind"]
    raw = obj.get("data")
    if kind == "patch_info":
        data: Any = PatchInfo(**raw) if raw else PatchInfo("")
    else:
        cls = _KIND_CLS[kind]
        data = [cls(**x) for x in (raw or [])]
    s = obj.get("slice") or {}
    return MetaResult(
        kind=kind, data=data, source=obj.get("source", "cache"), fetched_at=obj.get("fetched_at"),
        stale=False, slice=Slice(s.get("days"), s.get("bracket", "ALL")), position=obj.get("position"),
        position_mode=obj.get("position_mode", "exact"), hero_id=obj.get("hero_id"), note=obj.get("note", ""),
    )


class Budget:
    """Time budget with an injectable clock."""

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._end = clock() + max(0.0, seconds)

    def remaining(self) -> float:
        return max(0.0, self._end - self._clock())

    @property
    def expired(self) -> bool:
        return self.remaining() <= 0.0

    def sub(self, max_s: float) -> "Budget":
        b = Budget(0.0, self._clock)
        b._end = min(self._end, self._clock() + max_s)
        return b


def timeout_for(budget: Budget | None, default: float = 5.0) -> float:
    if budget is None:
        return default
    return max(0.05, min(default, budget.remaining()))


@dataclass
class MetaSettings:
    days: int = 7
    bracket: str = "DIVINE_IMMORTAL"
    ttl_hours: float = 12.0
    budget_s: float = 1.5
    min_matchup_games: int = 30

    @property
    def ttl_s(self) -> float:
        return self.ttl_hours * 3600.0

    @classmethod
    def from_env(cls, env: dict | None = None) -> "MetaSettings":
        import os
        e = os.environ if env is None else env
        s = cls()
        try:
            s.days = min(30, max(1, int(str(e.get("META_DAYS", s.days)).strip())))
        except ValueError:
            pass
        b = str(e.get("META_BRACKET", "")).strip().upper().replace(" ", "_").replace("+", "")
        alias = {"DIVINE": "DIVINE_IMMORTAL", "IMMORTAL": "DIVINE_IMMORTAL", "DIVINE_IMMORTAL": "DIVINE_IMMORTAL",
                 "LEGEND_ANCIENT": "LEGEND_ANCIENT", "LEGEND": "LEGEND_ANCIENT", "ANCIENT": "LEGEND_ANCIENT",
                 "ALL": "ALL"}
        if b in alias:
            s.bracket = alias[b]
        try:
            t = float(str(e.get("META_TTL_HOURS", s.ttl_hours)).strip())
            if t > 0:
                s.ttl_hours = t
        except ValueError:
            pass
        return s


@dataclass
class MetaContext:
    text: str
    heroes: list[str] = field(default_factory=list)
    source: str = "none"
    stale: bool = False
    age_s: int | None = None
    slice: str = ""
