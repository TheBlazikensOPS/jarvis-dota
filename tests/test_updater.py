from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from jarvis import updater
from jarvis.updater import ExeUpdater, parse_sha256sums, version_tuple, versions_compatible

NEW_EXE = b"MZ-new-exe-bytes" * 100
REPO = "owner/repo"


def _http(latest: str = "1.1.0", sums_ok: bool = True, hits: list[str] | None = None) -> httpx.Client:
    digest = hashlib.sha256(NEW_EXE).hexdigest() if sums_ok else "0" * 64

    def handler(req: httpx.Request) -> httpx.Response:
        if hits is not None:
            hits.append(str(req.url))
        url = str(req.url)
        if url.endswith("latest.txt"):
            return httpx.Response(200, text=latest + "\n")
        if url.endswith("SHA256SUMS.txt"):
            return httpx.Response(200, text=f"{digest}  JarvisVoice.exe\n{'1' * 64}  latest.txt\n")
        if url.endswith("JarvisVoice.exe"):
            assert "/releases/download/v1.1.0/" in url
            return httpx.Response(200, content=NEW_EXE)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def _make(tmp_path: Path, http: httpx.Client, in_game: bool = False, **kw: object) -> tuple[ExeUpdater, Path, list[Path]]:
    exe = tmp_path / "JarvisVoice.exe"
    exe.write_bytes(b"old-exe")
    spawned: list[Path] = []
    upd = ExeUpdater(
        SimpleNamespace(in_game=in_game), http, repo=REPO, current_version="1.0.0", frozen=True,
        exe_path=exe, enabled=True, spawn=spawned.append, **kw,  # type: ignore[arg-type]
    )
    return upd, exe, spawned


def test_version_tuple_ordering() -> None:
    assert version_tuple("v1.0.0") == (1, 0, 0)
    assert version_tuple("1.0.0") < version_tuple("1.0.1") < version_tuple("1.10.0") < version_tuple("2.0.0")
    assert version_tuple("garbage") == ()


def test_versions_compatible() -> None:
    assert versions_compatible("1.0.0", "1.4.2")
    assert versions_compatible("1.10.0", "1.2.0")
    assert not versions_compatible("2.0.0", "1.9.9")
    assert not versions_compatible("", "1.0.0")


def test_parse_sha256sums() -> None:
    text = f"{'a' * 64}  JarvisVoice.exe\n{'b' * 64} *jarvis_voice.lua\nbad line\n"
    assert parse_sha256sums(text) == {"JarvisVoice.exe": "a" * 64, "jarvis_voice.lua": "b" * 64}


def test_check_downloads_verifies_and_swaps(tmp_path: Path) -> None:
    upd, exe, spawned = _make(tmp_path, _http())
    res = upd.check()
    assert res.status == "staged" and res.version == "1.1.0"
    assert exe.read_bytes() == b"old-exe"  # nothing replaced before exit
    assert upd.apply_on_exit()
    assert exe.read_bytes() == NEW_EXE
    assert exe.with_name("JarvisVoice.exe.old").read_bytes() == b"old-exe"
    assert len(spawned) == 1 and "JarvisVoice.exe.old" in spawned[0].read_text()
    assert not upd.apply_on_exit()


def test_sha_mismatch_discards_download(tmp_path: Path) -> None:
    upd, exe, _ = _make(tmp_path, _http(sums_ok=False))
    res = upd.check()
    assert res.status == "error"
    assert not exe.with_name("JarvisVoice.exe.new").exists()
    assert not upd.apply_on_exit()
    assert exe.read_bytes() == b"old-exe"


def test_skip_in_match(tmp_path: Path) -> None:
    hits: list[str] = []
    upd, exe, _ = _make(tmp_path, _http(hits=hits), in_game=True)
    assert upd.check().status == "in_game"
    assert not any(h.endswith(".exe") for h in hits)
    assert not upd.apply_on_exit()


def test_no_swap_if_match_starts_after_staging(tmp_path: Path) -> None:
    upd, exe, _ = _make(tmp_path, _http())
    upd.check()
    upd._state.in_game = True
    assert not upd.apply_on_exit()
    assert exe.read_bytes() == b"old-exe"


def test_swap_rollback_on_failure(tmp_path: Path) -> None:
    exe = tmp_path / "JarvisVoice.exe"
    exe.write_bytes(b"old-exe")
    with pytest.raises(OSError):
        updater.swap_executable(exe, tmp_path / "missing.new")
    assert exe.read_bytes() == b"old-exe"
    assert not exe.with_name("JarvisVoice.exe.old").exists()


def test_apply_reports_failure_and_keeps_old(tmp_path: Path) -> None:
    upd, exe, spawned = _make(tmp_path, _http())
    upd.check()
    exe.with_name("JarvisVoice.exe.new").unlink()
    assert not upd.apply_on_exit()
    assert exe.read_bytes() == b"old-exe" and not spawned


def test_disabled_source_and_current(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "JarvisVoice.exe"
    state = SimpleNamespace(in_game=False)
    off = ExeUpdater(state, _http(), repo=REPO, frozen=True, exe_path=exe, enabled=False)
    assert off.check().status == "disabled"
    src = ExeUpdater(state, _http(), repo=REPO, current_version="1.0.0", frozen=False, exe_path=exe, enabled=True)
    assert src.check().status == "source"
    cur = ExeUpdater(state, _http(latest="1.0.0"), repo=REPO, current_version="1.0.0", frozen=True, exe_path=exe, enabled=True)
    assert cur.check().status == "current"
    monkeypatch.setenv("AUTO_UPDATE_EXE", "0")
    env_off = ExeUpdater(state, _http(), repo=REPO, frozen=True, exe_path=exe)
    assert env_off.check().status == "disabled"


def test_latest_falls_back_to_jsdelivr(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="1.0.0") if "jsdelivr" in req.url.host else httpx.Response(500)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    upd, _, _ = _make(tmp_path, http)
    assert upd.check().status == "current"


def test_changed_staged_file_is_never_installed(tmp_path):
    upd, exe, spawned = _make(tmp_path, _http())
    assert upd.check().status == "staged"
    exe.with_name("JarvisVoice.exe.new").write_bytes(b"partial")
    assert not upd.apply_on_exit()
    assert exe.read_bytes() == b"old-exe" and not spawned


def test_release_redirects_with_shared_client(tmp_path):
    def handler(req):
        if req.url.path.endswith("latest.txt"):
            return httpx.Response(200, text="1.1.0")
        if req.url.host != "assets.example":
            return httpx.Response(302, headers={"location": "https://assets.example" + req.url.path})
        if req.url.path.endswith("SHA256SUMS.txt"):
            return httpx.Response(200, text=hashlib.sha256(NEW_EXE).hexdigest() + "  JarvisVoice.exe")
        return httpx.Response(200, content=NEW_EXE)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        upd, exe, scripts = _make(tmp_path, client)
        assert upd.check().status == "staged" and upd.apply_on_exit()
        assert exe.read_bytes() == NEW_EXE
        assert "%~dp0JarvisVoice.exe.old" in scripts[0].read_text()
        assert b"\\r\\r\\n" not in scripts[0].read_bytes()


def test_deferred_self_swap(tmp_path, monkeypatch):
    upd, exe, scripts = _make(tmp_path, _http())
    assert upd.check().status == "staged"

    def busy(*args):
        exc = PermissionError()
        exc.winerror = 32
        raise exc

    monkeypatch.setattr(updater, "swap_executable", busy)
    assert upd.apply_on_exit()
    assert exe.read_bytes() == b"old-exe"
    script = scripts[0].read_text()
    assert hashlib.sha256(NEW_EXE).hexdigest() in script and ":rollback" in script
    assert not upd.apply_on_exit()


@pytest.mark.skipif(updater.os.name != "nt", reason="Windows helper")
@pytest.mark.parametrize("valid", [True, False])
def test_windows_helper_checks_digest_before_rename(tmp_path, valid):
    import time

    exe = tmp_path / "JarvisVoice.exe"
    exe.write_bytes(b"old")
    new = tmp_path / "JarvisVoice.exe.new"
    new.write_bytes(NEW_EXE if valid else b"incomplete")
    script = tmp_path / "jarvis_update_deferred.cmd"
    script.write_bytes(updater.render_deferred_swap(hashlib.sha256(NEW_EXE).hexdigest()).encode("ascii"))
    updater._spawn_detached(script)
    deadline = time.monotonic() + 40
    while script.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not script.exists()
    assert exe.read_bytes() == (NEW_EXE if valid else b"old")
    assert not (tmp_path / "JarvisVoice.exe.old").exists()
