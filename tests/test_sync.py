from jarvis.state import JarvisState


def packet(seq, ack=0):
    return {"in_game": False, "game": {"menu": {
        "result_seq": seq, "last_action": "find_match", "last_result": "ok",
    }}, "last_ack_id": ack}


def test_sync_ack_and_invalid_game():
    state = JarvisState()
    state.update_from_lua(packet(0))
    one = state.enqueue_command({"action": "find_match"})
    two = state.enqueue_command({"action": "cancel_match"})
    assert [c["id"] for c in state.update_from_lua(packet(0, one))["commands"]] == [two]
    assert not state.update_from_lua(packet(0, two))["commands"]
    state.update_from_lua({"game": []})
    assert state.get_game_snapshot() == (False, {}) and not state.get_menu_snapshot()


def test_result_sequence_restart(monkeypatch):
    state = JarvisState()
    seen = []
    state.on_match_result = lambda data: seen.append(data["seq"])
    monkeypatch.setattr("jarvis.state.threading.Thread.start", lambda thread: thread.run())
    for seq in (4, 4, 5, 5, 0, 1, 1):
        state.update_from_lua(packet(seq))
    assert seen == [5, 1]


def test_timeout_not_extended_by_malformed_heartbeat():
    now = [0.0]
    state = JarvisState(lambda: now[0])
    state.update_from_lua(packet(0))
    now[0] = 3.0
    state.update_from_lua({"game": []})
    now[0] = 3.6
    assert not state.lua_session()
