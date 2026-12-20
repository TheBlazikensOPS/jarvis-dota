"""MetaService: builds fresh-data context for the LLM, prefetches popular heroes."""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable

import httpx

from .cache import MetaCache
from .composite import CompositeMetaProvider
from .models import Budget, HeroRef, MetaContext, MetaResult, MetaSettings, PHASES, Slice
from .offline import OfflineProvider
from .opendota import OpenDotaClient, OpenDotaProvider
from .registry import HeroRegistry, ItemCatalog, norm
from .stratz import StratzProvider

log = logging.getLogger("jarvis.meta")

MAX_CONTEXT_CHARS = 2500
_SRC_NAME = {"stratz": "STRATZ", "opendota": "OpenDota", "offline": "offline", "none": "-"}
_PH_RU = {"start": "старт", "early": "ранний", "mid": "середина", "late": "поздний"}
_META_RE = re.compile(
    r"\b(билд|собир\w*|мет[аыу]|винрейт\w*|контрпик\w*|контр пик\w*|пик\w*|build\w*|meta|win ?rate|counter\w*|items?)\b")


def is_meta_request(text: str) -> bool:
    return bool(_META_RE.search(norm(text)))


def clip_lines(lines: list[str], max_chars: int = MAX_CONTEXT_CHARS) -> str:
    lines = list(lines)
    while lines and len("\n".join(lines)) > max_chars:
        if len(lines) == 1:
            return lines[0][: max_chars - 3] + "..."
        lines.pop()
    return "\n".join(lines)


def fmt_age(age_s: int | None, lang: str) -> str:
    if age_s is None:
        return ""
    if age_s < 90:
        return "только что" if lang == "ru" else "just now"
    if age_s < 3600:
        n = age_s // 60
        return f"{n} мин назад" if lang == "ru" else f"{n} min ago"
    n = age_s // 3600
    return f"{n} ч назад" if lang == "ru" else f"{n} h ago"


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


class MetaService:
    def __init__(self, provider: CompositeMetaProvider, registry: HeroRegistry, settings: MetaSettings | None = None,
                 cache: MetaCache | None = None, opendota: OpenDotaClient | None = None,
                 catalog: ItemCatalog | None = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], float] = time.time):
        self.provider = provider
        self.registry = registry
        self.settings = settings or provider.settings
        self.cache = cache or provider.cache
        self.opendota = opendota
        self.catalog = catalog or ItemCatalog()
        self.clock = clock
        self._now = now
        self._stop = threading.Event()
        self._load_static_from_cache()

    # ---- factory ----------------------------------------------------------
    @classmethod
    def from_env(cls, cache_dir: Any = None, proxy: Any = None, http_client: httpx.Client | None = None,
                 env: dict | None = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], float] = time.time, kb: dict | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> "MetaService":
        settings = MetaSettings.from_env(env)
        registry = HeroRegistry(kb)
        cache = MetaCache(cache_dir, settings.ttl_s, now)
        od = OpenDotaClient(http_client, sleep=sleep)
        primary = StratzProvider(proxy, settings, now) if proxy is not None else None
        secondary = OpenDotaProvider(od, settings, now)
        composite = CompositeMetaProvider(primary, secondary, cache, OfflineProvider(registry), settings, clock, now)
        return cls(composite, registry, settings, cache, od, ItemCatalog(), clock, now)

    # ---- static data ----------------------------------------------------------
    def _load_static_from_cache(self) -> None:
        h = self.cache.get_raw("constants_heroes")
        if h:
            self.registry.update_from_constants(h)
        i = self.cache.get_raw("constants_items")
        if i:
            self.catalog.update_from_constants(i)

    def ensure_static(self, budget: Budget | None = None, items: bool = True) -> None:
        """Load hero/item constants from OpenDota (cached). Never raises."""
        if self.opendota is None:
            return
        try:
            if self.cache.get_raw("constants_heroes") is None:
                obj = self.opendota.get_json("/constants/heroes", budget)
                self.cache.put_raw("constants_heroes", obj)
                self.registry.update_from_constants(obj)
            if items and not self.catalog.loaded and self.cache.get_raw("constants_items") is None:
                if budget is None or budget.remaining() >= 0.8:
                    obj = self.opendota.get_json("/constants/items", budget)
                    slim = {k: {"id": v.get("id"), "dname": v.get("dname")} for k, v in obj.items() if isinstance(v, dict)}
                    self.cache.put_raw("constants_items", slim)
                    self.catalog.update_from_constants(slim)
        except Exception as e:
            log.info("meta: static load failed: %s", e)

    # ---- resolve ----------------------------------------------------------------
    def resolve_heroes(self, text: str) -> list[HeroRef]:
        return self.registry.resolve_heroes(text)

    # ---- context ----------------------------------------------------------------
    def build_context(self, user_text: str, game_state: dict | None = None, lang: str = "ru",
                      position: int | None = None, budget_s: float | None = None) -> MetaContext:
        lang = "en" if lang == "en" else "ru"
        budget = Budget(self.settings.budget_s if budget_s is None else budget_s, self.clock)
        refs = self.registry.resolve_heroes(user_text)
        if not refs and isinstance(game_state, dict):
            me = (game_state.get("me") or {}).get("hero") if isinstance(game_state.get("me"), dict) else None
            ref = self.registry.resolve_name(str(me)) if me else None
            if ref:
                refs = [ref]
        refs = refs[:2]
        sl = Slice(self.settings.days, self.settings.bracket)
        if not refs:
            return MetaContext("", [], "none", False, None, sl.label(lang))
        self.ensure_items_if_cheap(budget)
        results: list[MetaResult] = []
        blocks: list[list[str]] = []
        for ref in refs:
            blocks.append(self._hero_block(ref, position, lang, budget, results))
        real = [r for r in results if not r.empty]
        if not real:
            src, stale, age, slice_lbl = "none", False, None, sl.label(lang)
        else:
            main = real[0]
            src = main.source
            stale = any(r.stale for r in real)
            ages = [r.age_s(self._now()) for r in real if r.age_s(self._now()) is not None]
            age = max(ages) if ages else None
            slice_lbl = main.slice.label(lang)
        src_disp = _SRC_NAME.get(src, src)
        if src == "cache":
            origin = next((r.origin for r in real if r.origin), "")
            src_disp = ("кэш" if lang == "ru" else "cache") + (f" ({_SRC_NAME.get(origin, origin)})" if origin else "")
        if lang == "ru":
            head = f"МЕТА-ДАННЫЕ: {slice_lbl}. Источник: {src_disp}."
            if age is not None:
                head += f" Получено {fmt_age(age, lang)}."
            if stale:
                head += " Данные могли устареть."
            guard = "Используй только эти цифры. Если данных нет, так и скажи, ничего не выдумывай."
        else:
            head = f"META DATA: {slice_lbl}. Source: {src_disp}."
            if age is not None:
                head += f" Fetched {fmt_age(age, lang)}."
            if stale:
                head += " Data may be outdated."
            guard = "Use only these numbers. If there is no data, say so, do not invent anything."
        lines = [head, guard] + [ln for b in blocks for ln in b]
        return MetaContext(clip_lines(lines), [r.name_en for r in refs], src, stale, age, slice_lbl)

    def ensure_items_if_cheap(self, budget: Budget) -> None:
        if not self.catalog.loaded:
            self.ensure_static(budget, items=True) if self.cache.get_raw("constants_items") is None else None

    def _item_name(self, e: Any) -> str | None:
        return e.name or self.catalog.name(e.item_id)

    def _hero_block(self, ref: HeroRef, position: int | None, lang: str, budget: Budget,
                    results: list[MetaResult]) -> list[str]:
        ru = lang == "ru"
        pos = position or self.registry.default_position(ref.hero_id)
        defaulted = position is None
        prov = self.provider
        wr = prov.hero_winrates(pos, self.settings.bracket, budget=budget)
        ct = prov.counters(ref, pos, budget=budget)
        ib = prov.item_build(ref, pos, budget=budget)
        results.extend([wr, ct, ib])
        pos_txt = (f"позиция {pos}" if ru else f"position {pos}") + ((" (по умолчанию для героя)" if ru else " (hero default)") if defaulted else "")
        lines = [f"{'Герой' if ru else 'Hero'}: {ref.name_en}, {pos_txt}"]
        if all(r.empty for r in (wr, ct, ib)):
            lines.append(f"Данных по {ref.name_en} нет." if ru else f"No data for {ref.name_en}.")
            return lines
        if any(r.position_mode == "ignored" for r in (wr, ct, ib) if not r.empty):
            lines.append("Позиция не учтена: источник OpenDota не делит по позициям." if ru
                         else "Position not applied: OpenDota has no per-position data.")
        row = next((x for x in wr.data if x.hero_id == ref.hero_id), None) if not wr.empty else None
        if row:
            lines.append(f"{'Винрейт' if ru else 'Winrate'}: {pct(row.winrate)} ({row.matches} {'матчей' if ru else 'matches'})")
        else:
            lines.append("Винрейт: данных нет." if ru else "Winrate: no data.")
        if not ib.empty:
            offline = ib.source == "offline"
            for ph in PHASES:
                names = []
                items = sorted((e for e in ib.data if e.phase == ph), key=lambda e: -e.matches)
                for e in items:
                    n = self._item_name(e)
                    if n and n not in names:
                        names.append(n)
                    if len(names) >= (4 if ph != "start" else 5):
                        break
                if names:
                    lab = _PH_RU[ph] if ru else ph
                    pre = ("Типичный билд (офлайн, без цифр), " if ru else "Typical build (offline, no numbers), ") if offline else ("Билд, " if ru else "Build, ")
                    lines.append(f"{pre}{lab}: {', '.join(names)}")
        else:
            lines.append("Билд: данных нет." if ru else "Build: no data.")
        if not ct.empty:
            worst = sorted((e for e in ct.data if e.matches >= self.settings.min_matchup_games), key=lambda e: e.winrate)
            parts = []
            for e in worst:
                h = self.registry.get(e.hero_id)
                if h:
                    parts.append(f"{h.name_en} {pct(e.winrate)}")
                if len(parts) >= 5:
                    break
            if parts:
                lines.append((f"Контрпики к {ref.name_en} (его винрейт против них): " if ru
                              else f"Counters to {ref.name_en} (its winrate against them): ") + ", ".join(parts))
        else:
            lines.append("Контрпики: данных нет." if ru else "Counters: no data.")
        return lines

    # ---- prefetch --------------------------------------------------------------------
    def stop_prefetch(self) -> None:
        self._stop.set()

    def prefetch_popular_async(self, top_per_position: int = 2, total_budget_s: float = 40.0) -> threading.Thread:
        def run() -> None:
            try:
                b = Budget(total_budget_s, self.clock)
                self.ensure_static(b)
                self.provider.check_patch(b.sub(5.0))
                seen: set[tuple[int, int]] = set()
                for pos in range(1, 6):
                    if self._stop.is_set() or b.expired:
                        return
                    wr = self.provider.hero_winrates(pos, self.settings.bracket, budget=b)
                    top = sorted(wr.data or [], key=lambda e: -e.matches)[:top_per_position]
                    for e in top:
                        if (e.hero_id, pos) in seen:
                            continue
                        seen.add((e.hero_id, pos))
                        for fn in (self.provider.counters, self.provider.item_build):
                            if self._stop.is_set() or b.expired:
                                return
                            try:
                                fn(e.hero_id, pos, budget=b)
                            except Exception as ex:
                                log.info("meta prefetch step failed: %s", ex)
            except Exception as ex:
                log.info("meta prefetch failed: %s", ex)

        t = threading.Thread(target=run, name="meta-prefetch", daemon=True)
        t.start()
        return t
