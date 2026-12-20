from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from jarvis.i18n import tr
from jarvis import GITHUB_REPO, __version__, config
from jarvis.installer import sha256_file

log = logging.getLogger("jarvis.updater")

CHECK_INTERVAL_SEC = 3600.0
EXE_NAME = "JarvisVoice.exe"
LATEST_URLS = (
    "https://raw.githubusercontent.com/{repo}/main/latest.txt",
    "https://cdn.jsdelivr.net/gh/{repo}@main/latest.txt",
)
RELEASE_BASE = "https://github.com/{repo}/releases/download/v{ver}/"


def version_tuple(text: str) -> tuple[int, ...]:
    """'v1.10.0' -> (1, 10, 0). Non-numeric garbage gives an empty tuple."""
    match = re.match(r"\s*[vV]?(\d+(?:\.\d+)*)", str(text))
    return tuple(int(p) for p in match.group(1).split(".")) if match else ()


def versions_compatible(lua_version: str, py_version: str) -> bool:
    a, b = version_tuple(lua_version), version_tuple(py_version)
    return bool(a) and bool(b) and a[0] == b[0]


def parse_sha256sums(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            out[parts[1].lstrip("*").strip()] = parts[0].lower()
    return out


@dataclass(frozen=True)
class UpdateResult:
    status: str  # disabled | source | current | in_game | staged | error
    version: str = ""
    message: str = ""


def swap_executable(exe: Path, new: Path) -> None:
    """Rename exe -> exe.old, move new into place. Restores exe.old if anything fails."""
    old = exe.with_name(exe.name + ".old")
    old.unlink(missing_ok=True)
    exe.rename(old)
    try:
        new.replace(exe)
    except OSError:
        old.replace(exe)
        raise


def render_cleanup_script(exe: Path) -> str:
    old = "%~dp0" + exe.name.replace("%", "%%") + ".old"
    return (
        "@echo off\r\n"
        f'for /l %%i in (1,1,30) do (\r\n  del /f /q "{old}" >nul 2>&1\r\n'
        f'  if not exist "{old}" goto done\r\n  timeout /t 1 /nobreak >nul\r\n)\r\n'
        ":done\r\n"
        '(goto) 2>nul & del "%~f0"\r\n'
    )


def render_deferred_swap(expected: str) -> str:
    """Only fixed filenames relative to the helper's working directory."""
    if not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise ValueError("invalid digest")
    lines = [
        "@echo off",
        "setlocal DisableDelayedExpansion",
        'if exist "JarvisVoice.exe.old" goto done',
        # Wait for the running image to be released, then verify before renaming.
        '"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" '
        '-NoProfile -NonInteractive -Command "'
        "$ErrorActionPreference='Stop'; "
        "for($n=0; $n -lt 30; $n++){ "
        "Start-Sleep -Seconds 1; "
        "try { $f=[IO.File]::Open('JarvisVoice.exe','Open','ReadWrite','None'); $f.Dispose() } "
        "catch { continue }; "
        "$h=[Security.Cryptography.SHA256]::Create(); "
        "$src=[IO.File]::OpenRead('JarvisVoice.exe.new'); "
        "try { $hash=[BitConverter]::ToString($h.ComputeHash($src)).Replace('-','') } "
        "finally { $src.Dispose(); $h.Dispose() }; "
        "if($hash "
        f"-eq '{expected}') {{ exit 0 }}; exit 1 "
        '} ; exit 1"',
        "if errorlevel 1 goto done",
        'ren "JarvisVoice.exe" "JarvisVoice.exe.old" || goto done',
        'ren "JarvisVoice.exe.new" "JarvisVoice.exe" || goto rollback',
        'del /q "JarvisVoice.exe.old" 2>nul',
        "goto done",
        ":rollback",
        'ren "JarvisVoice.exe.old" "JarvisVoice.exe"',
        ":done",
        'del /q "%~f0"',
    ]
    return "\r\n".join(lines) + "\r\n"


def _spawn_detached(script: Path) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    shell = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
    subprocess.Popen([str(shell), "/d", "/c", script.name], cwd=script.parent,
                     creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class ExeUpdater:
    def __init__(
        self,
        state: Any,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.time,
        *,
        repo: str = GITHUB_REPO,
        current_version: str = __version__,
        frozen: bool | None = None,
        exe_path: Path | None = None,
        enabled: bool | None = None,
        spawn: Callable[[Path], None] = _spawn_detached,
    ) -> None:
        self._state = state
        self._http = http
        self._clock = clock
        self._repo = repo
        self._current = current_version
        self._frozen = config.IS_FROZEN if frozen is None else frozen
        self._exe = exe_path or Path(sys.executable)
        self._enabled = enabled
        self._spawn = spawn
        self._staged: tuple[Path, str, str] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_check = 0.0

    # -- helpers
    def _say(self, key: str, **kw: str) -> None:
        get_lang = getattr(self._state, "get_lang", None)
        lang = config.normalize_lang(get_lang() if callable(get_lang) else config.settings.language)
        print(tr("updater_" + key, lang, **kw))

    def _in_game(self) -> bool:
        return bool(getattr(self._state, "in_game", False))

    def _enabled_now(self) -> bool:
        return config.settings.auto_update_exe if self._enabled is None else self._enabled

    def _get(self, client: httpx.Client, url: str) -> httpx.Response:
        resp = client.get(url, timeout=15.0, follow_redirects=True)
        resp.raise_for_status()
        return resp

    def _fetch_latest(self, client: httpx.Client) -> str | None:
        for template in LATEST_URLS:
            try:
                ver = self._get(client, template.format(repo=self._repo)).text.strip()
            except httpx.HTTPError:
                continue
            if version_tuple(ver):
                return ver
        return None

    def _download_verified(self, client: httpx.Client, ver: str) -> tuple[Path, str]:
        base = RELEASE_BASE.format(repo=self._repo, ver=ver)
        sums = parse_sha256sums(self._get(client, base + "SHA256SUMS.txt").text)
        expected = sums.get(EXE_NAME)
        if expected is None:
            raise ValueError("SHA256SUMS.txt has no entry for " + EXE_NAME)
        dst = self._exe.with_name(self._exe.name + ".new")
        with client.stream("GET", base + EXE_NAME, timeout=120.0, follow_redirects=True) as resp:
            resp.raise_for_status()
            with dst.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
        if sha256_file(dst) != expected:
            dst.unlink(missing_ok=True)
            raise ValueError("SHA256 mismatch, download discarded")
        return dst, expected

    # -- public API
    def check(self) -> UpdateResult:
        self._last_check = self._clock()
        if not self._enabled_now():
            return UpdateResult("disabled")
        client = self._http or httpx.Client(follow_redirects=True)
        try:
            latest = self._fetch_latest(client)
            if latest is None or version_tuple(latest) <= version_tuple(self._current):
                return UpdateResult("current", latest or "")
            if not self._frozen:
                self._say("source", ver=latest)
                return UpdateResult("source", latest)
            if self._staged is not None and self._staged[1] == latest:
                return UpdateResult("staged", latest)
            if self._in_game():
                self._say("in_game", ver=latest)
                return UpdateResult("in_game", latest)
            try:
                path, expected = self._download_verified(client, latest)
            except (httpx.HTTPError, OSError, ValueError) as exc:
                self._say("failed", err=str(exc))
                return UpdateResult("error", latest, str(exc))
            self._staged = (path, latest, expected)
            self._say("staged", ver=latest)
            return UpdateResult("staged", latest)
        finally:
            if self._http is None:
                client.close()

    def apply_on_exit(self) -> bool:
        """Swap in the staged exe (with .old backup and rollback). Never during a match."""
        if self._staged is None or self._in_game():
            return False
        new, ver, expected = self._staged
        try:
            if sha256_file(new) != expected:
                self._staged = None
                self._say("failed", err=tr("checksum_error", config.settings.language))
                return False
            try:
                swap_executable(self._exe, new)
            except OSError as busy:
                if (getattr(busy, "winerror", None) not in (5, 32) or self._exe.name != EXE_NAME
                        or not self._exe.is_file() or not new.is_file()):
                    raise
                helper = self._exe.with_name("jarvis_update_deferred.cmd")
                helper.write_bytes(render_deferred_swap(expected).encode("ascii"))
                self._spawn(helper)
                self._staged = None
                self._say("deferred", ver=ver)
                return True
        except OSError as exc:
            self._say("failed", err=str(exc))
            return False
        self._staged = None
        script = self._exe.with_name("jarvis_update_cleanup.cmd")
        try:
            script.write_bytes(render_cleanup_script(self._exe).encode("utf-8"))
            self._spawn(script)
        except OSError as exc:
            log.warning("cleanup helper not started: %s", exc)
        self._say("swapped", ver=ver)
        return True

    def start_background(self) -> None:
        if self._thread is not None:
            return

        def _loop() -> None:
            while not self._stop.is_set():
                try:
                    self.check()
                except Exception:  # background thread must never die
                    log.exception("update check crashed")
                self._stop.wait(max(60.0, CHECK_INTERVAL_SEC - (self._clock() - self._last_check)))

        self._thread = threading.Thread(target=_loop, name="jarvis-updater", daemon=True)
        self._thread.start()

    def stop_background(self) -> None:
        self._stop.set()
