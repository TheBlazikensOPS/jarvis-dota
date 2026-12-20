import re
from pathlib import Path

from lupa.lua54 import LuaRuntime

LUA_PATH = Path(__file__).resolve().parent.parent / "lua" / "jarvis_voice.lua"

HARNESS = r"""
CLOCK = 0.0
os.clock = function() return CLOCK end
function ADV(d) CLOCK = CLOCK + d end
%(K)s
LOGS = {}
local function push_log(c, t) LOGS[#LOGS + 1] = c .. ":" .. t end
local function sw(v) return {Get = function() return v end} end
ui = {allow_match = sw(true), auto_accept = sw(false), confirm_ranked = sw(true), client_version = sw("")}
state = {force_sync = false}
local function j_decode(text)
    local v = text:match('"version"%%s*:%%s*(%%d+)')
    if v then return {version = tonumber(v)} end
    return nil
end
script = {}
PB = {}
protobuf = {
    encodeFromJSON = function(name, json) PB[#PB + 1] = {name = name, json = json} return {binary = 1, size = 2} end,
    free = function() end,
    decodeToJSON = function(name, buf, size)
        if name == "CMsgStartFindingMatchResult" then return {result = 1} end
        return '{"version": 4242}' end,
}
GCSENT = {}
GC = {SendMessage = function(b, id, sz) GCSENT[#GCSENT + 1] = id end}
PANEL = {cls = {}}
function PANEL:IsValid() return true end
function PANEL:HasClass(n) return self.cls[n] == true end
PANEL_MISSING = false
Panorama = {GetPanelByName = function() if PANEL_MISSING then return nil end return PANEL end}
ENG = {ingame = false, canacc = false, lobby = false}
ACC = 0
Engine = {
    IsInGame = function() return ENG.ingame end,
    IsInLobby = function() return ENG.lobby end,
    CanAcceptMatch = function() return ENG.canacc end,
    AcceptMatch = function(x) ACC = ACC + x end,
}
CLICKS = {}
ON_CLICK = nil
Engine.RunScript = function(js, p) CLICKS[#CLICKS + 1] = js if ON_CLICK then ON_CLICK(js) end end
%(MM)s
return mm
"""


def load_source() -> str:
    return LUA_PATH.read_text(encoding="utf-8")


def build():
    src = load_source()
    k_start = src.index("local K = {")
    k_end = src.index("\nlocal ui = {}")
    k_block = src[k_start:k_end].replace("local K = {", "K = {", 1)
    m_start = src.index("local mm = {")
    m_end = src.index("local function handle_commands")
    mm_block = src[m_start:m_end].replace("local mm = {", "mm = {", 1)
    lua = LuaRuntime(unpack_returned_tuples=True)
    mm = lua.execute(HARNESS % {"K": k_block, "MM": mm_block})
    return lua, mm, lua.globals()


class Sim:
    def __init__(self):
        self.lua, self.mm, self.g = build()
        self.reset()

    def reset(self):
        g = self.g
        g.CLICKS = self.lua.table()
        g.GCSENT = self.lua.table()
        g.PB = self.lua.table()
        g.PANEL.cls = self.lua.table()
        g.PANEL_MISSING = False
        g.ON_CLICK = None
        g.ENG.ingame = False
        g.ENG.canacc = False
        g.ACC = 0
        g.ui.auto_accept = self.lua.eval("{Get = function() return false end}")
        self.mm.task = None
        self.mm.gc_searching = False
        self.mm.last_find_at = -100.0
        self.mm.last_accept_at = -10.0
        self.mm.client_version = None
        self.mm.next_tick = 0.0
        g.ADV(20)

    def run(self, dt, n):
        for _ in range(n):
            self.g.ADV(dt)
            self.mm.tick()

    def cls(self, name, value=True):
        self.g.PANEL.cls[name] = value

    def clicks(self):
        return [self.g.CLICKS[i] for i in range(1, len(self.g.CLICKS) + 1)]

    def sent_ids(self):
        return [self.g.GCSENT[i] for i in range(1, len(self.g.GCSENT) + 1)]

    def result(self):
        return self.mm.last_action, self.mm.last_result, self.mm.last_reason

    def cmd(self, **fields):
        return self.lua.table_from(fields) if fields else None

    def list_table(self, items):
        return self.lua.table_from(list(items))

    def gc_cmd(self, modes, regions, match_type=4, lanes=31):
        return self.lua.table_from(
            {
                "mode_ids": self.list_table(modes),
                "region_bits": self.list_table(regions),
                "match_type": match_type,
                "lane_flags": lanes,
            }
        )

    def gc_msg(self, msg_type):
        return self.lua.table_from({"msg_type": msg_type, "binary_buffer_recv": 1, "binary_buffer_send": 1, "size": 4})
