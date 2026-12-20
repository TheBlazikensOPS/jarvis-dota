import hashlib
import re

from lua_harness import LUA_PATH, load_source
from lupa.lua54 import LuaRuntime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_compiles_and_style_rules():
    src = load_source()
    lua = LuaRuntime(unpack_returned_tuples=True)
    fn, err = lua.eval('function(s) local f,e=load(s,"jv") return f,e end')(src)
    assert fn is not None, err
    lines = src.split("\n")
    assert not any("--" in ln for ln in lines[317:])
    assert not any("\u2014" in ln or "\u2013" in ln for ln in lines)
    assert not any(re.match(r"^ +\S", ln) for ln in lines[317:])
    assert len([ln for ln in lines if ln.startswith("local ")]) <= 200


def test_qlocalization_block_untouched_marker():
    lines = load_source().split("\n")
    prefix = ("\n".join(lines[:317]) + "\n").encode("utf-8")
    assert hashlib.sha256(prefix).hexdigest() == "c3b2cf74ae291c0fc6c79dbe9722ba3a09f97f6f981c015f7b9276ae23b75e2a"


def test_en_ru_keys_flat_and_in_parity():
    src = load_source()
    keys = re.findall(r"^\t\t(jv_[a-z0-9_]+) = ", src, re.M)
    assert keys
    from collections import Counter

    counts = Counter(keys)
    bad = {k: c for k, c in counts.items() if c != 2}
    assert not bad, bad
    assert not re.search(r"^\t\tjv_[a-z0-9_]*\.[a-z0-9_.]* = ", src, re.M)


def test_version_sync():
    src = load_source()
    ver = re.search(r'JV_VERSION = "([^"]+)"', src).group(1)
    assert ver == (ROOT / "latest.txt").read_text().strip()
    assert f'__version__ = "{ver}"' in (ROOT / "jarvis" / "__init__.py").read_text()


def test_full_script_loads_without_global_script():
    src = load_source()
    lua = LuaRuntime(unpack_returned_tuples=True)
    shim = """
local function dummy_menu()
	local m = {}
	local mt = { __index = function(_, k)
		return function(...) return m end
	end }
	setmetatable(m, mt)
	m.Get = function() return 0 end
	m.List = function() return {'English', 'Russian'} end
	m.Name = function() return 'x' end
	m.Type = function() return 0 end
	return m
end
Menu = setmetatable({ Find = function() return dummy_menu() end, Create = function() return dummy_menu() end }, { __index = function() return function() return dummy_menu() end end })
Render = setmetatable({ LoadFont = function() return 1 end, ScreenSize = function() return {x=1920,y=1080} end }, { __index = function() return function() return {x=0,y=0} end end })
Config = { ReadInt = function(_,_,d) return d or 0 end, ReadFloat = function(_,_,d) return d or 0 end, ReadString = function(_,_,d) return d or '' end, WriteInt = function() end, WriteFloat = function() end, WriteString = function() end }
Engine = { IsInGame = function() return false end, IsInLobby = function() return false end, GetBuildVersion = function() return 6000 end }
Input = { GetCursorPos = function() return 0, 0 end, IsInputCaptured = function() return false end }
GlobalVars = { GetAbsFrameTime = function() return 0.016 end }
HTTP = { Request = function() end }
Log = { Write = function() end }
Vec2 = function(x,y) return {x=x,y=y} end
Color = function(r,g,b,a) return {r=r,g=g,b=b,a=a} end
Enum = setmetatable({}, { __index = function() return setmetatable({}, { __index = function() return 0 end }) end })
Heroes = { GetLocal = function() return nil end, GetAll = function() return {} end }
Players = { GetLocal = function() return nil end }
Entity = {}
NPC = {}
Ability = {}
Item = {}
GameRules = {}
Panorama = {}
GC = {}
JSON = { encode = function() return '{}' end, decode = function() return {} end }
protobuf = {}
local allowed = {
	_G=true, _VERSION=true, assert=true, collectgarbage=true, error=true, getmetatable=true,
	ipairs=true, load=true, next=true, pairs=true, pcall=true, print=true, rawequal=true,
	rawget=true, rawlen=true, rawset=true, select=true, setmetatable=true, tonumber=true,
	tostring=true, type=true, xpcall=true, coroutine=true, debug=true, io=true, math=true,
	os=true, package=true, string=true, table=true, utf8=true, unpack=true,
	Menu=true, Render=true, Config=true, Engine=true, Input=true, GlobalVars=true, HTTP=true,
	Log=true, Vec2=true, Color=true, Enum=true, Heroes=true, Players=true, Entity=true,
	NPC=true, Ability=true, Item=true, GameRules=true, Panorama=true, GC=true, JSON=true, protobuf=true
}
setmetatable(_G, {
	__index = function(_, k)
		if not allowed[k] then error('UNDECLARED GLOBAL READ: ' .. tostring(k), 2) end
		return nil
	end,
	__newindex = function(_, k, v)
		error('UNDECLARED GLOBAL WRITE: ' .. tostring(k), 2)
	end
})
"""
    lua.execute(shim)
    result = lua.execute(src)
    for cb in ("OnFrame", "OnGCMessage", "OnUpdateEx", "OnKeyEvent", "OnUpdate", "OnGameEnd"):
        assert result[cb] is not None, f"missing callback {cb}"
