import pytest

from jarvis.meta import HeroRegistry, MetaSettings
from jarvis.meta.registry import ItemCatalog

reg = HeroRegistry()


def names(text):
    return [h.name_en for h in reg.resolve_heroes(text)]


@pytest.mark.parametrize("text,expected", [
    ("террорблейд", "Terrorblade"), ("терорблейд", "Terrorblade"), ("фантомка", "Phantom Assassin"),
    ("антимаг", "Anti-Mage"), ("пудж", "Pudge"), ("инвокер", "Invoker"), ("сларк", "Slark"),
    ("слорк", "Slark"), ("акс", "Axe"), ("лион", "Lion"), ("против акса", "Axe"), ("Terrorblade", "Terrorblade"),
    ("anti-mage", "Anti-Mage"), ("Nature's Prophet", "Nature's Prophet"), ("лине", "Lina"),
])
def test_fuzzy_heroes(text, expected):
    assert expected in names(text)


@pytest.mark.parametrize("text", [
    "лиса", "акт", "мидас", "я бы начал с BKB", "купи мидас и блинк", "акция лиса актер", "привет как дела",
    "сегодня хорошая погода", "я думаю что это нормально", "what time is it", "buy a black king bar",
])
def test_no_false_positives(text):
    assert names(text) == []


def test_order_and_dedup():
    assert names("у врагов Axe, Lion, Terrorblade, Sniper и Jakiro, акс") == [
        "Axe", "Lion", "Terrorblade", "Sniper", "Jakiro"]


def test_ids_and_defaults():
    ref = reg.resolve_heroes("террорблейд")[0]
    assert ref.hero_id == 109 and ref.name_ru == "Террорблейд"
    assert reg.default_position(109) == 1
    assert reg.get(2).name_en == "Axe"


def test_constants_add_new_heroes():
    r = HeroRegistry()
    assert r.update_from_constants({"999": {"id": 999, "name": "npc_dota_hero_newguy", "localized_name": "Newguy Hero"}}) == 1
    assert [h.hero_id for h in r.resolve_heroes("newguy hero")] == [999]


def test_item_catalog():
    c = ItemCatalog()
    c.update_from_constants({"blink": {"id": 1, "dname": "Blink Dagger"}})
    assert c.name(1) == "Blink Dagger" and c.name(2) is None


def test_settings_from_env():
    s = MetaSettings.from_env({"META_DAYS": "14", "META_BRACKET": "legend", "META_TTL_HOURS": "6"})
    assert (s.days, s.bracket, s.ttl_hours) == (14, "LEGEND_ANCIENT", 6.0)
    d = MetaSettings.from_env({"META_DAYS": "x", "META_BRACKET": "zzz", "META_TTL_HOURS": "-1"})
    assert (d.days, d.bracket, d.ttl_hours) == (7, "DIVINE_IMMORTAL", 12.0)
    assert MetaSettings.from_env({"META_DAYS": "99"}).days == 30
