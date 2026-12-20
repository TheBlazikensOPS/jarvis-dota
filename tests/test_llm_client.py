import json

import httpx
import pytest

from jarvis.llm_client import LLMClient, LLMUnavailable, clean_transcript, parse_json_reply


def make(handler):
    return LLMClient(http=httpx.Client(transport=httpx.MockTransport(handler)))


def ok(reply="Да, сэр."):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"reply": reply, "commands": []})}}]})


@pytest.fixture(autouse=True)
def proxy_env(monkeypatch, tmp_path):
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "")
    monkeypatch.setenv("JARVIS_PROXY_URL", "https://p.example")
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))


def test_proxy_chat_headers_and_model():
    seen = []

    def h(req):
        if req.url.path == "/v1/config":
            return httpx.Response(200, json={"models": [{"name": "m1", "provider": "groq"}]})
        seen.append((req.headers.get("x-jarvis-install"), json.loads(req.content)["model"]))
        return ok()

    r = make(h).chat([{"role": "user", "content": "hi"}])
    assert r.parsed["reply"] == "Да, сэр." and seen[0][1] == "m1" and len(seen[0][0]) == 36


def test_quota_and_too_old_and_kill():
    for status, body, kind in [(429, {"code": "quota_exceeded", "scope": "ip", "reset_at": 5}, "quota"),
                               (426, {"code": "client_too_old"}, "too_old"),
                               (503, {"code": "kill_switch"}, "kill")]:
        c = make(lambda req, s=status, b=body: httpx.Response(404) if req.url.path == "/v1/config" else httpx.Response(s, json=b))
        with pytest.raises(LLMUnavailable) as e:
            c.chat([{"role": "user", "content": "x"}])
        assert e.value.kind == kind


def test_fallback_on_rate_limit():
    calls = []

    def h(req):
        if req.url.path == "/v1/config":
            return httpx.Response(404)
        m = json.loads(req.content)["model"]
        calls.append(m)
        return httpx.Response(429, json={"code": "upstream_rate_limited", "retry_after": 30}) if len(calls) == 1 else ok()

    assert make(h).chat([{"role": "user", "content": "x"}]).model != calls[0]


def test_reasoning_dropped_on_400():
    bodies = []

    def h(req):
        if req.url.path == "/v1/config":
            return httpx.Response(404)
        b = json.loads(req.content)
        bodies.append(b)
        return httpx.Response(400, json={"code": "bad_request"}) if "reasoning_effort" in b else ok()

    make(h).chat([{"role": "user", "content": "x"}])
    assert "reasoning_effort" in bodies[0] and "reasoning_effort" not in bodies[-1]


def test_stt_proxy_and_filter():
    c = make(lambda req: httpx.Response(200, json={"text": "Субтитры сделал DimaTorzok"}) if req.url.path == "/v1/stt" else httpx.Response(404))
    assert c.transcribe(b"RIFF", "ru") == ""
    assert clean_transcript(" найди игру ") == "найди игру"


def test_parse_reply():
    assert parse_json_reply('```json\n{"reply":"a"}\n```')["commands"] == []
    assert parse_json_reply("") is None


def test_save_key_switches_to_direct_without_restart(monkeypatch, tmp_path):
    from jarvis import config, key_setup
    monkeypatch.setattr(config, "ENV_PATH", tmp_path / ".env")
    config.ENV_PATH.write_text("JARVIS_LANG=en\\n")
    calls = []

    def respond(request):
        calls.append(request.url.host)
        return ok()

    client = make(respond)
    assert client.uses_proxy_for_chat()
    with pytest.raises(ValueError):
        key_setup.save_key("invalid")
    key_setup.save_key("gsk_" + "x" * 24)
    assert not client.uses_proxy_for_chat() and not client.uses_proxy_for_stt()
    assert "JARVIS_LANG=en" in config.ENV_PATH.read_text()
    client.chat([])
    assert calls == ["api.groq.com"]


def test_proxy_connect_failure_is_bounded(monkeypatch):
    sleeps = []
    monkeypatch.setattr("jarvis.llm_client.time.sleep", sleeps.append)

    def offline(req):
        raise httpx.ConnectError("offline")

    with pytest.raises(LLMUnavailable) as err:
        make(offline).chat([])
    assert err.value.kind == "down" and sleeps == [0.1]
