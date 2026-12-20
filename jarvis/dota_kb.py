from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import APP_DIR, BUNDLE_DIR

WHISPER_DOTA_PROMPT = (
    "Dota 2 русский игровой сленг: Джарвис, БКБ, Аганим, Шард, Рошан, "
    "Терзатель, Торментор, руна мудрости, лотус, смок, стак, мид, керри, оффлейн, "
    "саппорт, Сларк, Акс, Лион, СФ, Пудж, Инвокер, Кез, Ларго, Рингмастер, "
    "Террорблейд, Морфлинг, Джаггернаут, Фантомка, Антимаг, Спектра, Медуза, Войд, Гуля, Урса, "
    "Дифуза, Нулифаер, Сильвер, Дагер, Блинк, БМ, Гост, Хекс, Шива, Скади, "
    "Манта, Сатаник, Дезоль, Радианс, БФ, Мидас, Еул, Линка, Лотус, Форс, Глиммер."
)

DOTA_CORE_RULES_PROMPT = """АКТУАЛЬНЫЙ ПАТЧ DOTA 2:
Тайминги: Баунти 0:00 + каждые 3:00; Руны воды 2:00 и 4:00; Power-руны с 6:00 каждые 2:00; Лотосы каждые 3:00; Руна мудрости с 7:00 каждые 7:00; Стак x:53-x:55; Терзатель с 15:00 (+10:00 респавн, даёт Shard); Рошан 8:00-11:00; Нейтралки T1 0:00, T2 15:00, T3 30:00, T4 50:00; Байбек 8:00; Глиф 5:00 (сброс за каждый T1).
Контрпики и слоты: Ghost/Eul/Glimmer/Force/Aeon -> Nullifier (обязательно упоминай на керри против сейв-слотов саппортов); жирные пассивки (Spectre/Bristle/PA/Timber/DK/Axe) -> Silver Edge; уклонение -> MKB/Bloodthorn; хил (Necro/Huskar/Alch/Morph/Bristle) -> Vessel/Shiva/Skadi; контроль/магия/Blade Mail у врага -> BKB, точечный сквозь BKB -> Linken's.
Запреты: не выдумывай несуществующие предметы; не предлагай Glimmer/Force/Eul/Меку для Pos 1 керри; для рецептов и новых героев (Kez, Largo, Ringmaster) бери факты строго из dota_patch_reference."""


def _kb_path() -> Path:
    p1 = Path(__file__).resolve().parent / "data" / "dota_kb_data.json"
    if p1.exists():
        return p1
    p2 = BUNDLE_DIR / "jarvis" / "data" / "dota_kb_data.json"
    if p2.exists():
        return p2
    return APP_DIR / "jarvis" / "data" / "dota_kb_data.json"


@lru_cache(maxsize=1)
def load_kb() -> dict[str, Any]:
    path = _kb_path()
    if not path.exists():
        return {"heroes": {}, "items": {}, "neutral_tiers": {}, "meta": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize(text: str) -> str:
    s = (text or "").lower().replace("ё", "е").replace("э", "е").replace("й", "и")
    return re.sub(r"\s+", " ", s).strip()


def _tokenize_words(norm_text: str) -> set[str]:
    return set(re.findall(r"[a-zа-я0-9_'-]+", norm_text))


def _matches_alias(norm_text: str, words: set[str], alias: str) -> bool:
    al = _normalize(alias)
    if not al:
        return False
    if " " in al or "-" in al:
        return al in norm_text
    if len(al) <= 3:
        return al in words
    if al in words or any(w.startswith(al[: min(len(al), 5)]) for w in words if len(w) >= len(al) - 1):
        return True
    if len(al) >= 7:
        return any(
            len(w) >= 7 and w[:2] == al[:2] and SequenceMatcher(None, w, al).ratio() >= 0.72
            for w in words
        )
    return False


def _extract_game_entity_names(game_state: dict[str, Any] | None) -> list[str]:
    if not game_state or not isinstance(game_state, dict):
        return []
    names: list[str] = []
    me = game_state.get("me")
    if isinstance(me, dict):
        if me.get("hero"):
            names.append(str(me["hero"]))
        for it in me.get("items") or []:
            names.append(str(it))
    for group in ("allies", "enemies"):
        for ent in game_state.get(group) or []:
            if isinstance(ent, dict):
                if ent.get("hero"):
                    names.append(str(ent["hero"]))
                for it in ent.get("items") or []:
                    names.append(str(it))
    return names


def build_relevant_knowledge(user_text: str, game_state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Selects relevant heroes, items, and neutral timings from live KB JSON for RAG grounding."""
    kb = load_kb()
    heroes = kb.get("heroes") or {}
    items = kb.get("items") or {}
    tiers = kb.get("neutral_tiers") or {}

    combined_parts = [user_text or ""] + _extract_game_entity_names(game_state)
    norm = _normalize(" ".join(combined_parts))
    words = _tokenize_words(norm)

    matched_heroes: dict[str, Any] = {}
    for hkey, hval in heroes.items():
        candidates = [hkey.replace("_", " "), hval.get("name", "")] + list(hval.get("aliases") or [])
        if any(_matches_alias(norm, words, c) for c in candidates):
            compact_h: dict[str, Any] = {
                "name": hval.get("name"),
                "attr": hval.get("attr"),
                "abilities": hval.get("abilities"),
            }
            if hval.get("tip"):
                compact_h["tip"] = hval["tip"]
            matched_heroes[hkey] = compact_h
        if len(matched_heroes) >= 6:
            break

    matched_items: dict[str, Any] = {}
    for ikey, ival in items.items():
        candidates = [ikey.replace("_", " "), ival.get("name", "")] + list(ival.get("aliases") or [])
        if any(_matches_alias(norm, words, c) for c in candidates):
            compact_i: dict[str, Any] = {"name": ival.get("name"), "cost": ival.get("cost")}
            if ival.get("components"):
                compact_i["components"] = ival["components"]
            if ival.get("note"):
                compact_i["note"] = ival["note"]
            matched_items[ikey] = compact_i
        if len(matched_items) >= 8:
            break

    if any(k in matched_items for k in ("ghost", "cyclone", "glimmer_cape", "aeon_disk")) and "nullifier" in items and "nullifier" not in matched_items:
        nv = items["nullifier"]
        matched_items["nullifier"] = {"name": nv.get("name"), "cost": nv.get("cost"), "note": nv.get("note")}

    out: dict[str, Any] = {}
    if matched_heroes:
        out["heroes"] = matched_heroes
    if matched_items:
        out["items"] = matched_items
    if any(k in norm for k in ("нейтрал", "neutral", "тир", "tier", "мадстоун", "madstone")):
        out["neutral_tiers"] = tiers
    return out


def offline_answer(text: str, lang: str) -> str:
    """Use only entities in the question, never unrelated heroes from a snapshot."""
    from jarvis.i18n import tr

    ref = build_relevant_knowledge(text)
    info = ""
    if ref.get("items"):
        item = next(iter(ref["items"].values()))
        if item.get("cost") is not None:
            info = tr("offline_cost", lang, name=item["name"], cost=item["cost"])
        parts = item.get("components")
        if parts:
            info += " " + tr("offline_recipe", lang, items=", ".join(parts).replace("_", " "))
        if lang == "ru" and item.get("note"):
            info += " " + item["note"]
    elif ref.get("heroes"):
        hero = next(iter(ref["heroes"].values()))
        build = hero.get("tip", "").partition("Типичный билд:")[2].strip(" .")
        if build and not re.search(r"способност|скилл|кулдаун|skills?|abilities|cooldown", text, re.I):
            info = tr("offline_build", lang, name=hero["name"], items=build.replace(" -> ", ", "))
        elif hero.get("abilities"):
            info = tr("offline_skills", lang, name=hero["name"], skills=", ".join(hero["abilities"]))
    return tr("offline_info", lang, info=info.strip()) if info.strip() else ""
