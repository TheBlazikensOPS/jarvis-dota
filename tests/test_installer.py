from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from jarvis import config, installer


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "MODELS_DIR", data / "models")
    monkeypatch.setattr(config, "META_DIR", data / "meta")
    monkeypatch.setattr(config, "LOGS_DIR", data / "logs")
    monkeypatch.setattr(config, "INSTALL_JSON", data / "install.json")
    monkeypatch.setattr(config, "APP_DIR", tmp_path / "app")
    monkeypatch.setattr(config, "BUNDLE_DIR", tmp_path / "bundle")
    monkeypatch.delenv("JARVIS_UMBRELLA_DIR", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    return tmp_path


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def _make_lua(tmp_path: Path, text: str = "-- lua v1") -> Path:
    src = tmp_path / "app" / "lua"
    src.mkdir(parents=True, exist_ok=True)
    (src / "jarvis_voice.lua").write_text(text, encoding="utf-8")
    return src / "jarvis_voice.lua"


def _vosk_zip(name: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{name}/am/final.mdl", "x")
    return buf.getvalue()


def test_manifest_consistent_with_config_and_presets() -> None:
    from jarvis import tts

    files = installer.load_manifest()
    assert all(f.sha256 and len(f.sha256) == 64 and len(bytes.fromhex(f.sha256)) == 32 for f in files)
    for lang, (name, url) in config.VOSK_MODELS.items():
        entry = next(f for f in files if f.kind == "vosk" and f.lang == lang)
        assert entry.url == url and entry.extract_dir == name
        assert entry.mirrors and all(m.endswith(name + ".zip") for m in entry.mirrors)
    piper_ids = {f.voice_id for f in files if f.kind == "piper"}
    assert piper_ids == {v for v, p in tts.VOICE_PRESETS.items() if p["engine"] == "piper"}
    for vid in piper_ids:
        stem = tts.VOICE_PRESETS[vid]["repo_path"].rsplit("/", 1)[1]
        names = {Path(f.dest).name for f in installer.piper_voice_files(vid)}
        assert names == {f"{stem}.onnx", f"{stem}.onnx.json"}
    assert installer.default_voice_id("ru") == "piper_dmitri"
    assert installer.default_voice_id("en") == "piper_ryan"
    assert all(f.mirrors for f in files if f.kind == "piper")


def test_download_resumes_with_range(tmp_path: Path) -> None:
    payload = bytes(range(256)) * 40
    seen: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers.get("Range"))
        rng = req.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            return httpx.Response(206, content=payload[start:])
        return httpx.Response(200, content=payload)

    dst = tmp_path / "f.bin"
    (tmp_path / "f.bin.part").write_bytes(payload[:1000])
    calls: list[tuple[str, int, int]] = []
    installer.download_file(
        ["https://x/f"], dst, sha256=hashlib.sha256(payload).hexdigest(), client=_client(handler),
        on_progress=lambda *a: calls.append(a),
    )
    assert dst.read_bytes() == payload
    assert seen == ["bytes=1000-"]
    assert not (tmp_path / "f.bin.part").exists()
    assert calls[-1][1] == calls[-1][2] == len(payload)


def test_download_restarts_when_server_ignores_range(tmp_path: Path) -> None:
    payload = b"abcdef" * 100
    dst = tmp_path / "f.bin"
    (tmp_path / "f.bin.part").write_bytes(b"garbage")
    installer.download_file(["https://x/f"], dst, client=_client(lambda r: httpx.Response(200, content=payload)))
    assert dst.read_bytes() == payload


def test_mirror_fallback_and_sha_mismatch(tmp_path: Path) -> None:
    good = b"good-content"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "primary":
            return httpx.Response(200, content=b"tampered")
        if req.url.host == "down":
            return httpx.Response(503)
        return httpx.Response(200, content=good)

    dst = tmp_path / "m.bin"
    installer.download_file(
        ["https://down/f", "https://primary/f", "https://mirror/f"], dst,
        sha256=hashlib.sha256(good).hexdigest(), client=_client(handler),
    )
    assert dst.read_bytes() == good


def test_all_sources_fail(tmp_path: Path) -> None:
    with pytest.raises(installer.DownloadError):
        installer.download_file(
            ["https://a/f"], tmp_path / "x", sha256="0" * 64,
            client=_client(lambda r: httpx.Response(200, content=b"nope")),
        )
    assert not (tmp_path / "x").exists()


def _mock_models(name: str, monkeypatch: pytest.MonkeyPatch) -> httpx.Client:
    from dataclasses import replace

    zipped = _vosk_zip(name)

    def payload(url: str) -> bytes:
        return zipped if url.endswith(".zip") else b"voice"

    files = [replace(f, sha256=hashlib.sha256(payload(f.url)).hexdigest()) for f in installer.load_manifest()]
    monkeypatch.setattr(installer, "load_manifest", lambda: files)
    return _client(lambda req: httpx.Response(200, content=payload(req.url.path)))


def test_ensure_models_for_lang_downloads_vosk_and_default_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    name = config.VOSK_MODELS["en"][0]
    ready: list[tuple[str, bool]] = []
    ok = installer.ensure_models_for_lang(
        "en", on_progress=lambda *a: None, on_ready=lambda lang, ok: ready.append((lang, ok)), client=_mock_models(name, monkeypatch)
    )
    assert ok and ready == [("en", True)]
    assert installer.vosk_ready("en")
    assert installer.piper_voice_ready("piper_ryan")
    assert not installer.piper_voice_ready("piper_lessac")
    assert not list(config.MODELS_DIR.glob("*.zip"))


def test_ensure_models_background_calls_on_ready() -> None:
    import threading

    done = threading.Event()
    result: list[bool] = []

    def on_ready(lang: str, ok: bool) -> None:
        result.append(ok)
        done.set()

    started = installer.ensure_models_for_lang(
        "ru", background=True, on_ready=on_ready, client=_client(lambda r: httpx.Response(404))
    )
    assert started and done.wait(5)
    assert result == [False]


def test_zip_slip_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(installer.DownloadError):
        installer._safe_extract(bad, tmp_path / "out")


def test_lua_install_backup_and_current(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _make_lua(tmp_path)
    scripts = tmp_path / "umb" / "scripts"
    scripts.mkdir(parents=True)
    monkeypatch.setenv("JARVIS_UMBRELLA_DIR", str(scripts))

    assert installer.install_lua_script("en", False).status == "installed"
    assert (scripts / "jarvis_voice.lua").read_text() == "-- lua v1"
    assert installer.install_lua_script("en", False).status == "current"

    src.write_text("-- lua v2", encoding="utf-8")
    assert installer.install_lua_script("ru", False).status == "updated"
    assert (scripts / "jarvis_voice.lua.backup").read_text() == "-- lua v1"
    assert (scripts / "jarvis_voice.lua").read_text() == "-- lua v2"


def test_umbrella_autodetect_is_remembered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    appdata = tmp_path / "Roaming"
    (appdata / "umbrella" / "scripts").mkdir(parents=True)
    (appdata / "umbrella" / "gui.json").write_text("{}")
    (appdata / "other" / "scripts").mkdir(parents=True)  # no markers
    monkeypatch.setenv("APPDATA", str(appdata))
    found = installer.resolve_umbrella_dir("en", False)
    assert found == appdata / "umbrella" / "scripts"
    assert json.loads(config.INSTALL_JSON.read_text())["umbrella_dir"] == str(found)
    monkeypatch.delenv("APPDATA")
    assert installer.resolve_umbrella_dir("en", False) == found


def test_umbrella_prompt_when_not_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "typed"
    target.mkdir()
    monkeypatch.setattr("builtins.input", lambda prompt="": str(target))
    assert installer.resolve_umbrella_dir("ru", True) == target
    assert installer.resolve_umbrella_dir("ru", False) == target  # remembered, no prompt needed


def test_install_json_keeps_install_id(tmp_path: Path) -> None:
    install_id = config.get_install_id()
    installer._update_install_json(umbrella_dir="x")
    assert config.get_install_id() == install_id


def test_run_first_time_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _make_lua(tmp_path)
    scripts = tmp_path / "umb"
    scripts.mkdir()
    monkeypatch.setenv("JARVIS_UMBRELLA_DIR", str(scripts))
    name = config.VOSK_MODELS["ru"][0]

    res = installer.run_first_time_setup("ru", client=_mock_models(name, monkeypatch), interactive=False, on_progress=lambda *a: None)
    assert res.first_run and res.models_ok and not res.errors
    assert res.lua.status == "installed"
    for d in (config.MODELS_DIR / "piper", config.META_DIR, config.LOGS_DIR):
        assert d.is_dir()
    assert not installer.run_first_time_setup("ru", client=_mock_models(name, monkeypatch), interactive=False).first_run


def test_install_id_created_after_lua_setup_preserves_settings():
    installer._update_install_json(umbrella_dir="remembered", setup_version=1)
    install_id = config.get_install_id()
    data = installer._read_install_json()
    assert data == {"install_id": install_id, "umbrella_dir": "remembered", "setup_version": 1}
