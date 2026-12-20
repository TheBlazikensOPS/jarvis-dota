from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from jarvis.config import APP_DIR, BUNDLE_DIR, normalize_lang
from jarvis.i18n import join_list, tr
from jarvis.queue_prefs import QueuePrefs

MATCH_ACTIONS = ("find_match", "cancel_match", "accept_match")
CONFIRM_TTL_SEC = 15.0
CONFIRM_LISTEN_SEC = 6.0

_NOT_COMMAND_RE = re.compile(
    r"^(?:как|что|почему|где|зачем|можно ли|how|what|why|where|can you tell)\b|\b(?:предмет|герой|героя|сборк|билд|item|hero|build)\b"
)
_FIND_RE = re.compile(
    r"\b(?:найди|найдите|запусти|запустите|начни|начните|поставь|поставьте|ищи|ищите|поищи|стартуй|включи)\b.{0,30}?"
    r"\b(?:игру|игры|катку|катки|матч|поиск|очередь|турбо|рейтинг\w*|ранкед|ранговую|как в прошлый раз)\b"
    r"|\b(?:find|start|launch|queue|begin|search|look for)\b.{0,25}?\b(?:match|game|queue|search|matchmaking|turbo|ranked|unranked)\b"
    r"|\b(?:ищи|ищем|search again|queue again|queue)\b.{0,10}?\b(?:как в прошлый раз|same as last time|like last time)\b"
)
_CANCEL_RE = re.compile(
    r"\b(?:отмени\w*|останови\w*|прекрати\w*|сними)\b.{0,20}?\b(?:поиск\w*|очеред\w*|катк\w*|игру|игры|матчмейкинг\w*)\b"
    r"|\b(?:cancel|stop|abort)\b.{0,20}?\b(?:search|queue|matchmaking|match|finding)\b"
)
_ACCEPT_RE = re.compile(
    r"\b(?:прими|принимай|принять|принимаю)\b.{0,15}?\b(?:игру|игры|катку|катки|матч\w*)\b|^(?:прими|принимай)$"
    r"|\baccept\b.{0,15}?\b(?:match|game)\b|^accept$"
)
_REPEAT_RE = re.compile(r"как в прошлый раз|как раньше|same as last time|like last time|same as before")
_UNKNOWN_REGION_RE = re.compile(r"\b(?:на сервере|на регионе|регион|сервер|on server|server|region)\s+([a-zа-я0-9]+(?:\s+[a-zа-я0-9]+)?)")
_UNKNOWN_MODE_RE = re.compile(r"\b(?:в режиме|режиме|режим|mode)\s+([a-zа-я0-9]+(?:\s+[a-zа-я0-9]+)?)")
_YES_RE = re.compile(
    r"^(?:да|ага|угу|подтверждаю|подтверди|давай|запускай|поехали|го|конечно|верно|yes|yeah|yep|sure|confirm|go ahead|go|do it|affirmative)\b"
)
_NO_RE = re.compile(
    r"^(?:нет|неа|не надо|не нужно|отмена|отмени|отбой|стоп|no|nope|cancel|stop|abort|negative)\b"
)


def normalize_text(text: str) -> str:
    low = text.lower().replace("ё", "е").replace("’", "'")
    low = re.sub(r"[^\w\s']", " ", low, flags=re.UNICODE)
    return re.sub(r"\s+", " ", low).strip()


def detect_intent(text: str) -> str | None:
    norm = normalize_text(text)
    if not norm or _NOT_COMMAND_RE.search(norm):
        return None
    if _ACCEPT_RE.search(norm):
        return "accept_match"
    if _CANCEL_RE.search(norm):
        return "cancel_match"
    if _FIND_RE.search(norm):
        return "find_match"
    return None


@lru_cache(maxsize=1)
def load_tables() -> dict[str, Any]:
    candidates = (
        Path(__file__).resolve().parent / "data" / "queue_tables.json",
        BUNDLE_DIR / "jarvis" / "data" / "queue_tables.json",
        APP_DIR / "jarvis" / "data" / "queue_tables.json",
    )
    for path in candidates:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    raise FileNotFoundError("queue_tables.json not found")


@dataclass
class SearchParams:
    mode: str | None = None
    regions: list[str] = field(default_factory=list)
    roles: list[int] = field(default_factory=list)
    repeat_last: bool = False
    unknown: list[tuple[str, str]] = field(default_factory=list)

    @property
    def has_any(self) -> bool:
        return bool(self.mode or self.regions or self.roles)


def _collect_matches(norm: str) -> list[tuple[int, int, str, str]]:
    tables = load_tables()
    padded = f" {norm} "
    found: list[tuple[int, int, str, str]] = []
    groups = (("mode", tables["modes"]), ("region", tables["regions"]), ("role", tables["roles"]))
    for kind, items in groups:
        for item in items:
            for lang in ("ru", "en"):
                for alias in item.get(lang, []):
                    needle = f" {normalize_text(alias)} "
                    start = padded.find(needle)
                    while start != -1:
                        found.append((start, start + len(needle) - 1, kind, item["key"]))
                        start = padded.find(needle, start + 1)
    found.sort(key=lambda m: (-(m[1] - m[0]), m[0]))
    chosen: list[tuple[int, int, str, str]] = []
    for match in found:
        if all(match[1] <= c[0] or match[0] >= c[1] for c in chosen):
            chosen.append(match)
    return sorted(chosen, key=lambda m: m[0])


def parse_search_params(text: str) -> SearchParams:
    norm = normalize_text(text)
    params = SearchParams(repeat_last=bool(_REPEAT_RE.search(norm)))
    matches = _collect_matches(norm)
    tables = load_tables()
    pos_by_key = {r["key"]: r["pos"] for r in tables["roles"]}
    for _, _, kind, key in matches:
        if kind == "mode" and params.mode is None:
            params.mode = key
        elif kind == "region" and key not in params.regions:
            params.regions.append(key)
        elif kind == "role" and pos_by_key[key] not in params.roles:
            params.roles.append(pos_by_key[key])
    matched_text = " ".join(norm[m[0]:m[1]] for m in matches)
    region_match = _UNKNOWN_REGION_RE.search(norm)
    if region_match and not params.regions:
        value = region_match.group(1).strip()
        if value and value.split()[0] not in matched_text.split():
            params.unknown.append(("region", value))
    mode_match = _UNKNOWN_MODE_RE.search(norm)
    if mode_match and params.mode is None:
        value = mode_match.group(1).strip()
        if value:
            params.unknown.append(("mode", value))
    return params


def _label(item: dict[str, Any], lang: str) -> str:
    return str(item.get("label", {}).get(lang) or item["key"])


def available_labels(kind: str, lang: str, experimental: bool) -> list[str]:
    items = load_tables()["modes" if kind == "mode" else "regions"]
    out = []
    for item in items:
        usable = item.get("id" if kind == "mode" else "bit") is not None
        if usable and (item["verified"] or experimental):
            out.append(_label(item, lang))
    return out


@dataclass
class MatchPlan:
    kind: str
    reply: str
    command: dict[str, Any] | None = None
    mode_key: str | None = None
    region_keys: list[str] = field(default_factory=list)
    title_key: str = ""
    roles: list[int] = field(default_factory=list)


def block_reason(action: str, menu: dict[str, Any]) -> str | None:
    if not menu:
        return None
    if action == "find_match":
        if menu.get("in_game"):
            return "mm_block_in_game"
        if menu.get("is_searching"):
            return "mm_block_searching"
        if menu.get("can_accept_match"):
            return "mm_block_can_accept"
        if menu.get("can_reconnect") or menu.get("connecting"):
            return "mm_block_reconnect"
    elif action == "cancel_match":
        if menu.get("in_game"):
            return "mm_block_in_game"
        if menu.get("is_searching") is False and not menu.get("busy"):
            return "mm_block_not_searching"
    elif action == "accept_match":
        if menu.get("in_game"):
            return "mm_block_in_game"
        if menu.get("can_accept_match") is False:
            return "mm_block_nothing_to_accept"
    return None


def plan_simple(action: str, menu: dict[str, Any], lang: str) -> MatchPlan:
    lang = normalize_lang(lang)
    if menu and menu.get("voice_queue") is False:
        return MatchPlan("speak", tr("mm_voice_disabled", lang))
    reason = block_reason(action, menu)
    if reason:
        return MatchPlan("speak", tr(reason, lang))
    reply_key = "mm_cancel" if action == "cancel_match" else "mm_accept"
    title_key = "title_cancel_match" if action == "cancel_match" else "title_accept"
    return MatchPlan("send", tr(reply_key, lang), {"action": action}, title_key=title_key)


def plan_find_match(
    text: str,
    menu: dict[str, Any],
    lang: str,
    *,
    experimental: bool,
    prefs: QueuePrefs,
) -> MatchPlan:
    lang = normalize_lang(lang)
    tables = load_tables()
    if menu and menu.get("voice_queue") is False:
        return MatchPlan("speak", tr("mm_voice_disabled", lang))
    reason = block_reason("find_match", menu)
    if reason:
        return MatchPlan("speak", tr(reason, lang))

    params = parse_search_params(text)
    if params.repeat_last:
        saved = prefs.load()
        if saved is None:
            return MatchPlan("speak", tr("mm_no_previous", lang))
        params = SearchParams(mode=saved["mode"], regions=list(saved["regions"]), roles=saved["roles"])

    if params.unknown:
        kind, value = params.unknown[0]
        available = join_list(available_labels(kind, lang, experimental), lang)
        reply = tr("mm_unknown_value", lang, kind=tr(f"kind_{kind}", lang), value=value)
        return MatchPlan("speak", f"{reply} " + (tr("mm_need_mode" if kind == "mode" else "mm_need_region", lang, available=available)))

    modes = {m["key"]: m for m in tables["modes"]}
    regions = {r["key"]: r for r in tables["regions"]}
    roles = {r["pos"]: r for r in tables["roles"]}

    def refuse(what: str, kind: str) -> MatchPlan:
        if kind == "role":
            available = tr("roles_available", lang)
        else:
            available = join_list(available_labels(kind, lang, experimental), lang)
        return MatchPlan("speak", tr("mm_unsupported", lang, what=what, available=available))

    if params.roles and not experimental:
        return refuse(tr("what_role", lang), "role")
    for pos in params.roles:
        if roles[pos].get("bit") is None:
            return refuse(tr("what_role", lang), "role")
    if not params.has_any:
        return MatchPlan("send", tr("mm_start", lang), {"action": "find_match"}, title_key="title_find")

    saved = prefs.load()
    mode_key = params.mode or (saved["mode"] if saved else None)
    region_keys = params.regions or (list(saved["regions"]) if saved else [])
    if mode_key in modes:
        mode = modes[mode_key]
        if mode.get("id") is None or (not mode["verified"] and not experimental):
            return refuse(tr("what_mode", lang, value=_label(mode, lang)), "mode")
    for key in region_keys:
        if key not in regions:
            continue
        region = regions[key]
        if region.get("bit") is None or (not region["verified"] and not experimental):
            return refuse(tr("what_region", lang, value=_label(region, lang)), "region")

    if not mode_key or mode_key not in modes:
        available = join_list(available_labels("mode", lang, experimental), lang)
        return MatchPlan("speak", tr("mm_need_mode", lang, available=available))
    if not region_keys or any(k not in regions for k in region_keys):
        available = join_list(available_labels("region", lang, experimental), lang)
        return MatchPlan("speak", tr("mm_need_region", lang, available=available))

    mode = modes[mode_key]
    lane_flags = int(mode.get("lane_flags", 0))
    if params.roles and mode_key != "ranked":
        return MatchPlan("speak", tr("mm_roles_ranked_only", lang))
    if params.roles:
        lane_flags = 0
        for pos in params.roles:
            lane_flags |= 1 << int(roles[pos]["bit"])
    command: dict[str, Any] = {
        "action": "find_match",
        "mode_ids": [int(mode["id"])],
        "match_type": int(mode.get("match_type", 0)),
        "lane_flags": lane_flags,
        "region_bits": [int(regions[k]["bit"]) for k in region_keys],
    }
    desc = f"{_label(mode, lang)}, " + join_list([_label(regions[k], lang) for k in region_keys], lang)
    plan = MatchPlan(
        "send",
        tr("mm_start_params", lang, desc=desc),
        command,
        mode_key=mode_key,
        region_keys=region_keys,
        roles=params.roles,
        title_key="title_find",
    )
    if mode_key == "ranked" and menu.get("confirm_ranked", True) is not False:
        plan.kind = "confirm"
        plan.reply = tr("mm_ranked_confirm", lang)
    return plan


class ConfirmGate:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._plan: MatchPlan | None = None
        self._until = 0.0
        self._lang = "ru"

    def arm(self, plan: MatchPlan, lang: str) -> None:
        self._plan = plan
        self._until = self._clock() + CONFIRM_TTL_SEC
        self._lang = normalize_lang(lang)

    @property
    def pending(self) -> bool:
        return self._plan is not None

    def clear(self) -> None:
        self._plan = None

    def expire_if_due(self) -> str | None:
        if self._plan is not None and self._clock() > self._until:
            self._plan = None
            return tr("mm_confirm_expired", self._lang)
        return None

    def resolve(self, text: str) -> tuple[str, MatchPlan | None]:
        if self._plan is None:
            return "none", None
        if self._clock() > self._until:
            self._plan = None
            return "expired", None
        norm = normalize_text(text)
        plan = self._plan
        self._plan = None
        if _YES_RE.fullmatch(norm):
            return "yes", plan
        if _NO_RE.fullmatch(norm):
            return "no", plan
        return "other", None
