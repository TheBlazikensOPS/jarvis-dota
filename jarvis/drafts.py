"""Draft and counter-pick hints. Voice-triggered only; decisions are made by code from MetaProvider data."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .meta.models import Budget, HeroRef, MetaResult
from .meta.registry import HeroRegistry, norm

LUA_DRAFT_UNVERIFIED = True  # reading the draft screen from Umbrella Lua is NOT confirmed
UNVERIFIED = LUA_DRAFT_UNVERIFIED


@dataclass
class DraftState:
    ally: list[HeroRef] = field(default_factory=list)
    enemy: list[HeroRef] = field(default_factory=list)
    position: int | None = None
    pool: list[HeroRef] = field(default_factory=list)
    me: HeroRef | None = None
    enemy_items: list[str] = field(default_factory=list)


class DraftSource(Protocol):
    def get(self) -> DraftState | None: ...


# ---------------------------------------------------------------- parsing
_DRAFT_RE = re.compile("|".join([
    r"что (?:мне )?(?:пик|бра|взят|выбра)\w*", r"кого (?:мне )?(?:пик|бра|взят|выбра)\w*",
    r"контр ?пик\w*", r"контрит\w*", r"против них", r"против врагов", r"против противник\w*", r"драфт\w*",
    r"what (?:should|do|to|can) (?:i )?(?:pick|draft|play)", r"who (?:should|to|do) (?:i )?(?:pick|play|take)",
    r"counter ?pick\w*", r"\bdraft\w*", r"pick against", r"who counters", r"counter (?:them|their|the enemy)",
]))


def is_draft_request(text: str) -> bool:
    return bool(_DRAFT_RE.search(norm(text)))


_POS_PATTERNS: list[tuple[str, int]] = [
    (r"\b(?:позици\w*|поз|pos|position|p)\s*([1-5])\b", 0),
    (r"\b([1-5])\s*(?:позици\w*|pos|position)\b", 0),
    (r"\bpos(?:ition)?\s*(one|two|three|four|five)\b", -1),
    (r"\bhard support\b|\bхард саппорт\w*|\bхард суп\w*|\bпятерк\w*|\bпятая\b|\bпятой\b", 5),
    (r"\bsoft support\b|\bсофт саппорт\w*|\bсофт суп\w*|\bчетверк\w*|\bчетвертая\b|\bчетвертой\b|\bроумер\w*|\broamer\b", 4),
    (r"\bоффлейн\w*|\bофлейн\w*|\boff ?lane\w*|\bхардлайн\w*|\bхард лайн\w*|\bтроик\w*|\bтрешк\w*|\bтретья\b|\bтретьей\b", 3),
    (r"\bмид(?:а|у|е|ом|лан\w*|лейн\w*)?\b|\bmid(?:lane|dle)?\b|\bдвоик\w*|\bвторая\b|\bвторой\b", 2),
    (r"\bкерри\b|\bcarry\b|\bсейф\w*|\bsafe ?lane\w*|\bизи\b|\bединичк\w*|\bодинок\w*|\bпервая\b|\bпервой\b", 1),
    (r"\bсаппорт\w*|\bsupport\b|\bсуп\b", 4),
]
_POS_PATTERNS = [(pat.replace("й", "и").replace("ё", "е").replace("э", "е"), v) for pat, v in _POS_PATTERNS]
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def parse_position(text: str) -> int | None:
    n = norm(text)
    best: tuple[int, int] | None = None  # (start, pos)
    for pat, val in _POS_PATTERNS:
        for m in re.finditer(pat, n):
            if val == 0:
                p = int(m.group(1))
            elif val == -1:
                p = _WORDNUM[m.group(1)]
            else:
                p = val
            if best is None or m.start() < best[0]:
                best = (m.start(), p)
            break
    return best[1] if best else None


_MARKERS: dict[str, list[str]] = {
    "ally": ["мои союзники", "мои союзник", "союзники", "союзник", "у нас", "в моей команде", "моя команда",
             "наши", "my allies", "my ally", "allies", "ally", "my team", "our team", "we have", "teammates"],
    "enemy": ["у врагов", "враги", "враг", "у них", "против", "у противников", "противники", "вражеская команда",
              "enemy has", "enemy team", "enemies", "enemy", "they have", "against", "versus", "vs"],
    "pool": ["мой пул", "в пуле", "пул", "могу играть на", "могу играть", "умею играть", "my pool", "pool",
             "i can play", "i play heroes"],
}
_MARK_RE = re.compile(
    r"(?<![a-zа-я0-9])(" + "|".join(sorted({norm(m) for v in _MARKERS.values() for m in v}, key=len, reverse=True)) + r")(?![a-zа-я0-9])")
_MARK_KIND = {norm(m): k for k, v in _MARKERS.items() for m in v}


class VoiceDraftSource:
    def __init__(self, text: str, registry: HeroRegistry):
        self.text = text
        self.registry = registry

    def get(self) -> DraftState | None:
        n = norm(self.text)
        marks = [(m.start(), m.end(), _MARK_KIND[m.group(1)]) for m in _MARK_RE.finditer(n)]
        st = DraftState(position=parse_position(self.text))
        segs: list[tuple[str, str]] = []
        if not marks:
            segs.append(("enemy", n))
        else:
            if n[: marks[0][0]].strip():
                segs.append(("enemy", n[: marks[0][0]]))
            for i, (s, e, kind) in enumerate(marks):
                end = marks[i + 1][0] if i + 1 < len(marks) else len(n)
                segs.append((kind, n[e:end]))
        buckets = {"ally": st.ally, "enemy": st.enemy, "pool": st.pool}
        seen: dict[str, set[int]] = {"ally": set(), "enemy": set(), "pool": set()}
        for kind, seg in segs:
            for ref in self.registry.resolve_heroes(seg):
                if ref.hero_id not in seen[kind]:
                    seen[kind].add(ref.hero_id)
                    buckets[kind].append(ref)
        if not (st.ally or st.enemy or st.pool or st.position):
            return None
        return st


class TelemetryDraftSource:
    """In match: heroes from state.game (game.allies[].hero, game.enemies[].hero, game.me.hero)."""

    def __init__(self, registry: HeroRegistry, game: Callable[[], dict] | dict):
        self.registry = registry
        self._game = game

    def get(self) -> DraftState | None:
        g = self._game() if callable(self._game) else self._game
        if not isinstance(g, dict) or not g:
            return None
        st = DraftState()
        me = g.get("me")
        if isinstance(me, dict) and me.get("hero"):
            st.me = self.registry.resolve_name(str(me["hero"]))
        for key, dst in (("allies", st.ally), ("enemies", st.enemy)):
            for ent in g.get(key) or []:
                if isinstance(ent, dict) and ent.get("hero"):
                    ref = self.registry.resolve_name(str(ent["hero"]))
                    if ref and ref not in dst:
                        dst.append(ref)
                    if key == "enemies":
                        st.enemy_items += [str(i) for i in (ent.get("items") or [])]
        if st.me:
            st.position = self.registry.default_position(st.me.hero_id)
        if not (st.ally or st.enemy):
            return None
        return st


class LuaDraftSource:
    """Stub. UNVERIFIED: Umbrella API for reading the draft is not confirmed."""
    UNVERIFIED = True

    def get(self) -> DraftState | None:
        return None


def merge_states(primary: DraftState | None, fallback: DraftState | None) -> DraftState | None:
    if primary is None:
        return fallback
    if fallback is None:
        return primary
    return DraftState(ally=primary.ally or fallback.ally, enemy=primary.enemy or fallback.enemy,
                      position=primary.position or fallback.position, pool=primary.pool or fallback.pool,
                      me=primary.me or fallback.me, enemy_items=primary.enemy_items or fallback.enemy_items)


# ---------------------------------------------------------------- items by rules (offline)
# Source: rules in dota_kb.DOTA_CORE_RULES_PROMPT. EVASION set is from memory (UNVERIFIED).
_SAVE_ITEMS = {"ghost", "cyclone", "glimmer cape", "force staff", "aeon disk", "eul", "glimmer", "force", "aeon"}
_FAT_PASSIVE = {"spectre", "bristleback", "phantom_assassin", "shredder", "dragon_knight", "axe", "timber"}
_HEALERS = {"necrolyte", "huskar", "alchemist", "morphling", "bristleback"}
_EVASION = {"phantom_assassin", "windrunner", "brewmaster"}
_ITEM_NAMES = {"nullifier": "Nullifier", "silver_edge": "Silver Edge", "mkb": "Monkey King Bar",
               "bkb": "Black King Bar", "spirit_vessel": "Spirit Vessel"}


@dataclass
class ItemAdvice:
    key: str
    name: str
    heroes: list[HeroRef]


def items_against(enemies: list[HeroRef], registry: HeroRegistry, enemy_items: list[str] | None = None) -> list[ItemAdvice]:
    out: list[ItemAdvice] = []

    def keyof(r: HeroRef) -> str:
        i = registry.info(r.hero_id)
        return i.key if i else ""

    if any(any(s in norm(it) for s in ("ghost", "cyclone", "eul", "glimmer", "force", "aeon")) for it in (enemy_items or [])):
        out.append(ItemAdvice("nullifier", _ITEM_NAMES["nullifier"], []))
    for code, group in (("silver_edge", _FAT_PASSIVE), ("mkb", _EVASION), ("spirit_vessel", _HEALERS)):
        hs = [e for e in enemies if keyof(e) in group]
        if hs:
            out.append(ItemAdvice(code, _ITEM_NAMES[code], hs))
    disablers = [e for e in enemies if registry.info(e.hero_id) and "disabler" in {x.lower() for x in registry.info(e.hero_id).roles}]
    if len(disablers) >= 2:
        out.append(ItemAdvice("bkb", _ITEM_NAMES["bkb"], disablers))
    return out[:4]


# ---------------------------------------------------------------- advice
@dataclass
class PickOption:
    hero: HeroRef
    score: float
    own_winrate: float | None
    vs_enemy: HeroRef | None
    vs_winrate: float | None  # winrate of this pick against vs_enemy


@dataclass
class AvoidOption:
    hero: HeroRef
    enemy: HeroRef | None
    enemy_winrate: float | None  # winrate of enemy against this hero


@dataclass
class DraftAdvice:
    state: DraftState
    picks: list[PickOption] = field(default_factory=list)
    avoid: list[AvoidOption] = field(default_factory=list)
    items: list[ItemAdvice] = field(default_factory=list)
    source: str = "none"
    stale: bool = False
    age_s: int | None = None
    slice_ru: str = ""
    slice_en: str = ""
    position: int | None = None
    no_data: bool = False
    no_enemies: bool = False

    def _slice(self, lang: str) -> str:
        return self.slice_ru if lang == "ru" else self.slice_en

    def to_context(self) -> dict:
        def build(np: int, na: int, ni: int) -> dict:
            d: dict[str, Any] = {
                "position": self.position, "enemy": [h.name_en for h in self.state.enemy],
                "ally": [h.name_en for h in self.state.ally], "source": self.source, "stale": self.stale,
                "age_s": self.age_s, "slice": self.slice_en, "no_data": self.no_data,
                "picks": [{"hero": p.hero.name_en, "own_winrate": _r(p.own_winrate),
                           "beats": p.vs_enemy.name_en if p.vs_enemy else None, "winrate_vs": _r(p.vs_winrate)}
                          for p in self.picks[:np]],
                "avoid": [{"hero": a.hero.name_en, "loses_to": a.enemy.name_en if a.enemy else None,
                           "enemy_winrate": _r(a.enemy_winrate)} for a in self.avoid[:na]],
                "items": [{"item": i.name, "vs": [h.name_en for h in i.heroes]} for i in self.items[:ni]],
                "rules": "use only these facts; if no_data say so",
            }
            return d
        for np_, na, ni in ((3, 2, 4), (3, 1, 3), (2, 1, 2), (1, 0, 1), (1, 0, 0)):
            d = build(np_, na, ni)
            if len(json.dumps(d, ensure_ascii=False)) <= 1800:
                return d
        d = build(0, 0, 0)
        d["enemy"] = d["enemy"][:5]
        d["ally"] = d["ally"][:4]
        return d

    def card_lines(self, lang: str = "ru") -> list[str]:
        ru = lang == "ru"
        L: list[str] = []
        pos = f"{'поз' if ru else 'pos'} {self.position}" if self.position else ("позиция не названа" if ru else "no position")
        L.append(("Драфт: " if ru else "Draft: ") + pos)
        if self.no_enemies:
            L.append("Назови героев врагов" if ru else "Name the enemy heroes")
            L.append("Пример: у врагов Axe, Lion; я на 3" if ru else "Example: enemy has Axe, Lion; I play 3")
            return [_clip(x) for x in L][:10]
        L.append(("Враги: " if ru else "Enemy: ") + ", ".join(h.name(lang) for h in self.state.enemy))
        if self.no_data:
            L.append("Данных нет, по статистике не подскажу" if ru else "No data, cannot advise from stats")
        for i, p in enumerate(self.picks[:3], 1):
            fact = ""
            if p.vs_enemy and p.vs_winrate is not None:
                fact = f" > {p.vs_enemy.name(lang)} {p.vs_winrate * 100:.0f}%"
            L.append(f"{i}. {p.hero.name(lang)}{fact}")
        if self.avoid:
            L.append(("Избегать: " if ru else "Avoid: ") + ", ".join(a.hero.name(lang) for a in self.avoid[:2]))
        for it in self.items[:3]:
            who = ", ".join(h.name(lang) for h in it.heroes[:2])
            L.append(f"{it.name}" + (f" ({who})" if who else ""))
        if self.slice_ru and not self.no_data:
            L.append(_clip(self._slice(lang) + (", устарело" if ru else ", stale") if self.stale else self._slice(lang)))
        return [_clip(x) for x in L][:10]

    def spoken(self, lang: str = "ru") -> str:
        ru = lang == "ru"
        if self.no_enemies:
            return ("Назови героев врагов, например: у врагов Axe и Lion, я на тройке." if ru
                    else "Name the enemy heroes, for example: enemy has Axe and Lion, I play position 3.")
        s: list[str] = []
        enemies = ", ".join(h.name(lang) for h in self.state.enemy[:5])
        if self.no_data or not self.picks:
            s.append(f"По драфту против {enemies} данных сейчас нет, статистикой подсказать не могу." if ru
                     else f"There is no draft data against {enemies} right now, I cannot advise from stats.")
        else:
            p = self.picks[0]
            pos = (f" на позиции {self.position}" if ru else f" at position {self.position}") if self.position else ""
            fact = ""
            if p.vs_enemy and p.vs_winrate is not None:
                fact = (f", он выигрывает у {p.vs_enemy.name(lang)} {p.vs_winrate * 100:.0f}%" if ru
                        else f", it wins {p.vs_winrate * 100:.0f}% against {p.vs_enemy.name(lang)}")
            s.append((f"Против {enemies}{pos} бери {p.hero.name(lang)}{fact}, {self._slice(lang)}." if ru
                      else f"Against {enemies}{pos} pick {p.hero.name(lang)}{fact}, {self._slice(lang)}."))
            rest = [x.hero.name(lang) for x in self.picks[1:3]]
            av = [a.hero.name(lang) for a in self.avoid[:2]]
            part = []
            if rest:
                part.append(("Запасные: " if ru else "Alternatives: ") + ", ".join(rest))
            if av:
                part.append(("избегай " if ru else "avoid ") + ", ".join(av))
            if part:
                s.append("; ".join(part)[:1].upper() + "; ".join(part)[1:] + ".")
            if self.stale:
                s.append("Данные могли устареть." if ru else "The data may be outdated.")
        if self.items and len(s) < 3:
            it = self.items[0]
            who = ", ".join(h.name(lang) for h in it.heroes[:2])
            s.append((f"Из предметов: {it.name}" + (f" против {who}" if who else "") + " (по офлайн-базе)." if ru
                      else f"Item: {it.name}" + (f" against {who}" if who else "") + " (offline base)."))
        return " ".join(s[:3])


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 3)


def _clip(s: str, n: int = 60) -> str:
    return s if len(s) <= n else s[: n - 3] + "..."


def build_draft_advice(state: DraftState | None, service: Any, lang: str = "ru", budget_s: float = 3.0) -> DraftAdvice:
    reg: HeroRegistry = service.registry
    prov = service.provider
    st = service.settings
    if state is None or not state.enemy:
        return DraftAdvice(state or DraftState(), no_enemies=True, no_data=True,
                           position=state.position if state else None)
    budget = Budget(budget_s, service.clock)
    enemies = state.enemy[:5]
    position = state.position
    taken = {h.hero_id for h in state.ally + state.enemy}
    if state.me:
        taken.add(state.me.hero_id)
    results: list[MetaResult] = []

    own: dict[int, float] = {}
    top_ids: list[int] = []
    if position:
        wr = prov.hero_winrates(position, st.bracket, budget=budget)
        results.append(wr)
        if not wr.empty:
            own = {e.hero_id: e.winrate for e in wr.data}
            top_ids = [e.hero_id for e in sorted(wr.data, key=lambda e: -e.matches)[:40]]
    vs: dict[int, dict[int, Any]] = {}
    for e in enemies:
        r = prov.counters(e, reg.default_position(e.hero_id), budget=budget)
        results.append(r)
        if not r.empty:
            vs[e.hero_id] = {m.hero_id: m for m in r.data if m.matches >= st.min_matchup_games}
    real = [r for r in results if not r.empty]
    adv = DraftAdvice(state, items=items_against(enemies, reg, state.enemy_items), position=position)
    if not vs:
        adv.no_data = True
        return adv
    main = next((r for r in real if r.kind == "counters"), real[0])
    adv.source, adv.stale = main.source, any(r.stale for r in real)
    ages = [a for a in (r.age_s(service._now()) for r in real) if a is not None]
    adv.age_s = max(ages) if ages else None
    adv.slice_ru, adv.slice_en = main.slice.label("ru"), main.slice.label("en")

    if state.pool:
        cands = [h.hero_id for h in state.pool]
    elif top_ids:
        cands = top_ids
    else:
        cands = sorted({hid for d in vs.values() for hid in d})
    scored: list[tuple[float, int, HeroRef | None, float | None, HeroRef | None, float | None]] = []
    for hid_ in cands:
        if hid_ in taken:
            continue
        ref = reg.get(hid_)
        if not ref:
            continue
        diffs: list[tuple[float, HeroRef]] = []
        for e in enemies:
            m = vs.get(e.hero_id, {}).get(hid_)
            if m:
                diffs.append((1.0 - m.winrate, e))
        if not diffs:
            continue
        mean = sum(d for d, _ in diffs) / len(diffs) - 0.5
        score = mean + (0.5 * (own[hid_] - 0.5) if hid_ in own else 0.0)
        best = max(diffs, key=lambda x: x[0])
        worst = min(diffs, key=lambda x: x[0])
        scored.append((score, hid_, ref, best[0], best[1], worst[0]))
    if not scored:
        adv.no_data = True
        return adv
    scored.sort(key=lambda x: -x[0])
    for score, hid_, ref, bwr, be, _w in scored[:3]:
        adv.picks.append(PickOption(ref, score, own.get(hid_), be, bwr))
    for score, hid_, ref, _b, _be, wwr in sorted(scored, key=lambda x: x[0])[:2]:
        if score < -0.01 and not any(p.hero.hero_id == hid_ for p in adv.picks):
            # enemy that beats this hero the most
            ws = min(((1.0 - vs[e.hero_id][hid_].winrate, e) for e in enemies if hid_ in vs.get(e.hero_id, {})),
                     key=lambda x: x[0])
            adv.avoid.append(AvoidOption(ref, ws[1], 1.0 - ws[0]))
    return adv
