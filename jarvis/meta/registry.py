"""Hero registry: id <-> names, fuzzy hero resolution from speech/text, item catalog."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .models import HeroRef

_IDS_PATH = Path(__file__).with_name("hero_ids.json")

# Ordinary words that must never become a hero (extra guard on top of strict thresholds).
_COMMON_WORDS = {"лиса", "лису", "акт", "акты", "мидас", "midas", "акция", "аксиома", "лион", "lions"} - {"лион"}


def norm(text: str) -> str:
    s = (text or "").lower().replace("ё", "е").replace("э", "е").replace("й", "и")
    s = s.replace("'", "").replace("’", "")
    s = re.sub(r"[^a-zа-я0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class HeroInfo:
    hero_id: int
    key: str
    name_en: str
    name_ru: str = ""
    roles: tuple[str, ...] = ()
    tip: str = ""
    aliases: tuple[str, ...] = ()
    pos_hint: int | None = None


def position_fits(roles: list[str] | tuple[str, ...], pos: int) -> bool:
    r = {x.lower() for x in roles}
    sup = "support" in r
    if pos == 1:
        return "carry" in r and not (sup and "durable" not in r and len(r & {"carry"}) == 0)
    if pos == 2:
        return bool(r & {"nuker", "escape"}) and "carry" in r or ("nuker" in r and not sup)
    if pos == 3:
        return bool(r & {"durable", "initiator"}) and not sup
    if pos == 4:
        return sup and bool(r & {"initiator", "disabler", "nuker", "escape"})
    if pos == 5:
        return sup
    return True


class HeroRegistry:
    def __init__(self, kb: dict | None = None, ids_path: Path | None = None):
        if kb is None:
            try:
                from ..dota_kb import load_kb
                kb = load_kb()
            except Exception:
                kb = {}
        self._kb = kb or {}
        self._heroes: dict[int, HeroInfo] = {}
        self._extra: dict[int, list[str]] = {}
        self._build_base(ids_path or _IDS_PATH)
        self._item_words = self._collect_item_words()
        self._reindex()

    # ---- construction -------------------------------------------------
    def _build_base(self, path: Path) -> None:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {"heroes": []}
        kbh = self._kb.get("heroes") or {}
        for h in doc.get("heroes", []):
            k = kbh.get(h["key"], {})
            tip = k.get("tip") or ""
            m = re.search(r"Pos\s*(\d)", tip)
            roles = tuple(x.strip() for x in (k.get("roles") or "").split(",") if x.strip())
            self._heroes[h["id"]] = HeroInfo(
                hero_id=h["id"], key=h["key"], name_en=h["name_en"], name_ru=h.get("name_ru", ""),
                roles=roles, tip=tip, aliases=tuple(k.get("aliases") or ()),
                pos_hint=int(m.group(1)) if m else None,
            )

    def _collect_item_words(self) -> set[str]:
        words: set[str] = set()
        for ik, iv in (self._kb.get("items") or {}).items():
            for c in [ik.replace("_", " "), iv.get("name", "")] + list(iv.get("aliases") or []):
                n = norm(c)
                if n and " " not in n:
                    words.add(n)
        return words

    def _reindex(self) -> None:
        exact: dict[str, set[int]] = {}
        for hid, h in self._heroes.items():
            cands = [h.name_en, h.name_ru, h.key.replace("_", " "), *h.aliases, *self._extra.get(hid, [])]
            kbn = (self._kb.get("heroes") or {}).get(h.key, {}).get("name")
            if kbn:
                cands.append(kbn)
            for c in cands:
                n = norm(c)
                if len(n) < 2:
                    continue
                for v in {n, n.replace(" ", "")}:
                    exact.setdefault(v, set()).add(hid)
        self._exact = {k: next(iter(v)) for k, v in exact.items() if len(v) == 1}
        self._single = sorted((k for k in self._exact if " " not in k and len(k) >= 3))
        self._by_first: dict[str, list[str]] = {}
        for k in self._single:
            self._by_first.setdefault(k[0], []).append(k)

    def update_from_constants(self, obj: dict) -> int:
        """Add heroes from OpenDota /constants/heroes (id -> info). Returns number of new heroes."""
        added = 0
        if not isinstance(obj, dict):
            return 0
        for v in obj.values():
            try:
                hid = int(v["id"])
                en = str(v["localized_name"])
                key = str(v.get("name", "")).replace("npc_dota_hero_", "")
            except (KeyError, TypeError, ValueError):
                continue
            if hid in self._heroes:
                continue
            self._heroes[hid] = HeroInfo(hid, key, en, "", tuple(v.get("roles") or ()), "", (), None)
            added += 1
        if added:
            self._reindex()
        return added

    # ---- lookups ------------------------------------------------------
    def get(self, hero_id: int) -> HeroRef | None:
        h = self._heroes.get(int(hero_id))
        return HeroRef(h.hero_id, h.name_en, h.name_ru) if h else None

    def info(self, hero_id: int) -> HeroInfo | None:
        return self._heroes.get(int(hero_id))

    def all_refs(self) -> list[HeroRef]:
        return [HeroRef(h.hero_id, h.name_en, h.name_ru) for h in self._heroes.values()]

    def default_position(self, hero_id: int) -> int:
        h = self._heroes.get(int(hero_id))
        if not h:
            return 1
        if h.pos_hint:
            return h.pos_hint
        r = {x.lower() for x in h.roles}
        if "support" in r:
            return 5 if not (r & {"nuker", "initiator"}) else 4
        if "carry" in r:
            return 1
        if r & {"durable", "initiator"}:
            return 3
        return 2

    def resolve_name(self, name: str) -> HeroRef | None:
        n = norm(name)
        hid = self._exact.get(n) or self._exact.get(n.replace(" ", ""))
        if hid:
            return self.get(hid)
        refs = self.resolve_heroes(name)
        return refs[0] if len(refs) == 1 else None

    # ---- fuzzy resolution ----------------------------------------------
    def _match_token(self, t: str) -> int | None:
        if len(t) < 2 or t.isdigit():
            return None
        hid = self._exact.get(t)
        if hid:
            return hid
        if t in self._item_words or t in _COMMON_WORDS or len(t) < 4:
            return None
        cands = self._by_first.get(t[0], [])
        hits: set[int] = set()
        for a in cands:  # inflection: alias + short suffix
            if len(a) >= 3 and t.startswith(a) and 0 < len(t) - len(a) <= (1 if len(a) == 3 else 2):
                hits.add(self._exact[a])
            elif len(a) >= 4 and len(t) == len(a) and a[:-1] == t[:-1] and a[-1] in "аяы" and t[-1] in "аеуыюиоя":
                hits.add(self._exact[a])  # case ending: лина -> лине
        if len(hits) == 1:
            return next(iter(hits))
        if hits:
            return None
        if len(t) < 5:
            return None
        best: tuple[float, set[int]] = (0.0, set())
        for a in cands:
            if len(a) < 5 or abs(len(a) - len(t)) > 2:
                continue
            short = min(len(a), len(t)) <= 6
            if short and a[:2] != t[:2]:
                continue
            ratio = SequenceMatcher(None, t, a).ratio()
            if ratio >= (0.8 if short else 0.78):
                if ratio > best[0] + 1e-9:
                    best = (ratio, {self._exact[a]})
                elif abs(ratio - best[0]) <= 1e-9:
                    best[1].add(self._exact[a])
        return next(iter(best[1])) if len(best[1]) == 1 else None

    def resolve_heroes(self, text: str) -> list[HeroRef]:
        tokens = norm(text).split()
        found: list[tuple[int, int]] = []
        used: set[int] = set()
        for n in (4, 3, 2):
            for i in range(len(tokens) - n + 1):
                if any(j in used for j in range(i, i + n)):
                    continue
                hid = self._exact.get(" ".join(tokens[i:i + n]))
                if hid:
                    used.update(range(i, i + n))
                    found.append((i, hid))
        for i, t in enumerate(tokens):
            if i in used:
                continue
            hid = self._match_token(t)
            if hid:
                found.append((i, hid))
        found.sort()
        out: list[HeroRef] = []
        seen: set[int] = set()
        for _, hid in found:
            if hid not in seen:
                seen.add(hid)
                ref = self.get(hid)
                if ref:
                    out.append(ref)
        return out


class ItemCatalog:
    """item_id -> display name (from OpenDota /constants/items)."""

    def __init__(self) -> None:
        self._names: dict[int, str] = {}

    @property
    def loaded(self) -> bool:
        return bool(self._names)

    def update_from_constants(self, obj: dict) -> int:
        n = 0
        if not isinstance(obj, dict):
            return 0
        for k, v in obj.items():
            try:
                iid = int(v["id"])
            except (KeyError, TypeError, ValueError):
                continue
            self._names[iid] = str(v.get("dname") or k)
            n += 1
        return n

    def name(self, item_id: int) -> str | None:
        return self._names.get(int(item_id))
