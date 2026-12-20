from lua_harness import Sim


def test_find_two_step_when_tab_collapsed():
    s = Sim()
    s.mm.request("find_match", None)
    assert len(s.clicks()) == 1 and "PlayButton" in s.clicks()[0]
    s.cls("PlayTabVisible")
    s.run(0.1, 3)
    assert len(s.clicks()) == 1
    s.run(0.1, 2)
    assert len(s.clicks()) == 2
    s.cls("FindingMatch")
    s.run(0.1, 1)
    assert s.result() == ("find_match", "ok", "ui_started")


def test_find_single_click_when_tab_open_and_early_success_same_tick():
    s = Sim()
    s.cls("PlayTabVisible")

    def hook(js):
        s.cls("FindingMatch")

    s.g.ON_CLICK = hook
    s.mm.request("find_match", None)
    assert len(s.clicks()) == 1
    assert s.mm.task is None
    assert s.result() == ("find_match", "ok", "ui_started")


def test_find_timeout_max_four_clicks():
    s = Sim()
    s.cls("PlayTabVisible")
    s.mm.request("find_match", None)
    s.run(0.2, 80)
    assert s.mm.task is None
    assert s.result() == ("find_match", "failed", "no_effect")
    assert len(s.clicks()) <= 4


def test_find_blocked_and_idempotent():
    s = Sim()
    s.g.ENG.ingame = True
    s.mm.request("find_match", None)
    assert s.result() == ("find_match", "blocked", "in_game")
    s.reset()
    s.g.ENG.canacc = True
    s.mm.request("find_match", None)
    assert s.result()[2] == "can_accept"
    s.reset()
    s.cls("CanReconnect")
    s.mm.request("find_match", None)
    assert s.result()[2] == "can_reconnect"
    s.reset()
    s.cls("FindingMatch")
    s.mm.request("find_match", None)
    assert s.result() == ("find_match", "ok", "already_searching")
    assert s.clicks() == []


def test_find_no_panel():
    s = Sim()
    s.g.PANEL_MISSING = True
    s.mm.request("find_match", None)
    assert s.result() == ("find_match", "failed", "no_panel")


def test_new_task_preempts_old():
    s = Sim()
    s.mm.request("find_match", None)
    assert s.mm.task.kind == "find_match"
    s.g.ENG.canacc = True
    s.mm.request("accept_match", None)
    assert s.result() == ("accept_match", "ok", "accepted")
    assert s.g.ACC == 1


def test_gc_find_with_params_and_cancel_by_gc():
    s = Sim()
    s.mm.client_version = 4242
    s.mm.request("find_match", s.gc_cmd([22, 1], [2, 7]))
    assert s.sent_ids() == [7033]
    assert s.clicks() == []
    last = s.g.PB[1]
    assert last["name"] == "CMsgStartFindingMatch"
    for part in ('"matchgroups":132', '"game_modes":4194306', '"match_type":4', '"lane_selection_flags":31', '"client_version":4242'):
        assert part in last["json"], last["json"]
    assert s.mm.task is not None
    s.mm.on_gc(s.gc_msg(8055))
    s.run(0.1, 1)
    assert s.result() == ("find_match", "ok", "gc_started")
    snap = s.mm.snapshot()
    assert snap["is_searching"] is True and snap["gc_searching"] is True and snap["panel_searching"] is False
    s.g.ADV(1)
    s.mm.request("cancel_match", None)
    s.run(0.1, 3)
    assert 7036 in s.sent_ids()
    assert s.result() == ("cancel_match", "ok", "cancelled")
    assert s.mm.gc_searching is False


def test_gc_find_without_version_sends_hello_then_falls_back():
    s = Sim()
    s.mm.request("find_match", s.gc_cmd([1], [2]))
    assert s.sent_ids() == [4006]
    s.run(0.5, 8)
    assert len(s.clicks()) >= 1
    s.cls("FindingMatch")
    s.run(0.1, 1)
    assert s.result() == ("find_match", "ok", "params_not_applied")


def test_client_version_captured_from_gc_message():
    s = Sim()
    s.mm.on_gc(s.gc_msg(4004))
    assert s.mm.client_version == 4242
    assert s.mm.snapshot()["client_version_known"] is True


def test_cancel_idempotent_and_click_then_gc():
    s = Sim()
    s.mm.request("cancel_match", None)
    s.run(0.2, 1)
    s.g.ADV(10)
    s.mm.request("cancel_match", None)
    assert s.result() == ("cancel_match", "ok", "not_searching")
    s.reset()
    s.cls("FindingMatch")
    s.mm.request("cancel_match", None)
    assert any("CancelSearchButton" in c for c in s.clicks())
    s.run(0.2, 8)
    assert 7036 in s.sent_ids()
    s.cls("FindingMatch", False)
    s.run(0.2, 1)
    assert s.result() == ("cancel_match", "ok", "cancelled")


def test_cancel_failed_when_search_never_stops():
    s = Sim()
    s.cls("FindingMatch")
    s.mm.request("cancel_match", None)
    s.run(0.2, 40)
    assert s.result() == ("cancel_match", "failed", "cancel_failed")


def test_cancel_waits_for_search_to_appear_after_recent_find():
    s = Sim()
    s.cls("PlayTabVisible")
    s.mm.request("find_match", None)
    s.mm.request("cancel_match", None)
    assert s.mm.task is not None and s.mm.task.kind == "cancel_match"
    s.cls("FindingMatch")
    s.run(0.1, 2)
    assert any("CancelSearchButton" in c for c in s.clicks())


def test_accept_ok_blocked_and_auto():
    s = Sim()
    s.g.ENG.canacc = True
    s.mm.request("accept_match", None)
    assert s.result() == ("accept_match", "ok", "accepted") and s.g.ACC == 1
    s.reset()
    s.mm.request("accept_match", None)
    s.run(0.2, 20)
    assert s.result() == ("accept_match", "blocked", "nothing_to_accept")
    s.reset()
    s.g.ENG.canacc = True
    s.mm.tick()
    assert s.g.ACC == 0
    s.g.ui.auto_accept = s.lua.eval("{Get = function() return true end}")
    s.run(0.3, 2)
    assert s.g.ACC == 1
    assert s.result() == ("accept_auto", "ok", "auto")
    s.run(0.3, 2)
    assert s.g.ACC == 1


def test_result_seq_and_snapshot_fields():
    s = Sim()
    before = s.mm.result_seq
    s.g.ENG.ingame = True
    s.mm.request("find_match", None)
    assert s.mm.result_seq == before + 1
    snap = s.mm.snapshot()
    for key in (
        "is_searching", "can_accept_match", "can_reconnect", "connecting", "play_tab_visible", "in_lobby",
        "panel_ready", "voice_queue", "auto_accept", "confirm_ranked", "busy", "result_seq", "last_action",
        "last_result", "in_game",
    ):
        assert key in snap, key
    assert snap["last_result"] == "blocked"


def test_cancel_immediate_panel_success():
    s = Sim()
    s.cls("FindingMatch")
    s.g.ON_CLICK = lambda js: s.cls("FindingMatch", False)
    s.mm.request("cancel_match", None)
    assert s.result() == ("cancel_match", "ok", "cancelled")


def test_reconnect_blocks_second_click():
    s = Sim()
    s.mm.request("find_match", None)
    s.cls("CanReconnect")
    s.run(0.5, 4)
    assert len(s.clicks()) == 1
    assert s.result() == ("find_match", "blocked", "can_reconnect")


def test_cancel_pending_gc_before_panel():
    s = Sim()
    s.mm.client_version = 4242
    s.mm.request("find_match", s.gc_cmd([22], [2]))
    s.mm.request("cancel_match", None)
    s.mm.on_gc(s.gc_msg(8055))
    s.run(0.1, 1)
    assert s.sent_ids() == [7033, 7036]
    assert s.result() == ("cancel_match", "ok", "cancelled")


def test_accept_false_is_not_success():
    s = Sim()
    s.g.ENG.canacc = True
    s.g.Engine.AcceptMatch = lambda value: False
    s.mm.request("accept_match", None)
    s.run(0.2, 24)
    assert s.result() == ("accept_match", "failed", "accept_failed")


def test_gc_result_requires_confirmation():
    for value, reason in [(101, "gc_rejected"), ("k_EStartFindingMatchResult_FailGeneric", "gc_rejected"),
                          (0, "gc_unconfirmed"), (None, "gc_unconfirmed")]:
        s = Sim()
        s.mm.client_version = 4242
        s.g.protobuf.decodeToJSON = s.lua.eval("function() return {result=RESULT} end")
        s.g.RESULT = value
        s.mm.request("find_match", s.gc_cmd([22], [2]))
        s.mm.on_gc(s.gc_msg(8055))
        s.run(0.2, 24)
        assert s.result() == ("find_match", "failed", reason)
        assert not s.mm.snapshot()["is_searching"] and not s.clicks()


def test_gc_already_searching_and_outgoing_version():
    s = Sim()
    s.g.protobuf.decodeToJSON = s.lua.eval("function() return {client_version=9012, result=2} end")
    s.mm.on_gc(s.gc_msg(7033))
    assert s.mm.client_version == 9012
    s.mm.request("find_match", s.gc_cmd([22], [2]))
    s.mm.on_gc(s.gc_msg(8055))
    assert s.result() == ("find_match", "ok", "already_searching")
    assert s.mm.snapshot()["is_searching"]
