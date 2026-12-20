from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sys
import threading
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from jarvis.i18n import tr
from jarvis import config

log = logging.getLogger("jarvis.installer")

MANIFEST_PATH = Path(__file__).resolve().parent / "data" / "models_manifest.json"
LUA_NAME = "jarvis_voice.lua"
UMBRELLA_MARKERS = ("gui.json", "db.json", "debug.log")

ProgressCb = Callable[[str, int, int], None]
ReadyCb = Callable[[str, bool], None]


def _tr(lang: str, key: str, **kw: str) -> str:
    return tr("installer_" + key, lang, **kw)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_interactive() -> bool:
    stream = sys.stdin
    return bool(stream is not None and stream.isatty())


# ---------------------------------------------------------------- install.json

def _read_install_json() -> dict[str, Any]:
    try:
        data = json.loads(config.INSTALL_JSON.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _update_install_json(**values: Any) -> None:
    data = _read_install_json()
    data.update(values)
    try:
        config.INSTALL_JSON.parent.mkdir(parents=True, exist_ok=True)
        config.INSTALL_JSON.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("install.json not saved: %s", exc)


# ---------------------------------------------------------------- manifest

@dataclass(frozen=True)
class ManifestFile:
    id: str
    kind: str
    lang: str
    dest: str
    url: str
    mirrors: tuple[str, ...]
    sha256: str | None
    size_hint: int
    voice_id: str = ""
    default: bool = False
    extract_dir: str = ""

    @property
    def urls(self) -> list[str]:
        return [self.url, *self.mirrors]

    @property
    def path(self) -> Path:
        return config.MODELS_DIR / self.dest


def load_manifest(path: Path = MANIFEST_PATH) -> list[ManifestFile]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        ManifestFile(
            id=str(e["id"]),
            kind=str(e["kind"]),
            lang=str(e["lang"]),
            dest=str(e["dest"]),
            url=str(e["url"]),
            mirrors=tuple(str(m) for m in e.get("mirrors", [])),
            sha256=(str(e["sha256"]).lower() if e.get("sha256") else None),
            size_hint=int(e.get("size_hint", 0)),
            voice_id=str(e.get("voice_id", "")),
            default=bool(e.get("default", False)),
            extract_dir=str(e.get("extract_dir", "")),
        )
        for e in raw["files"]
    ]


def default_voice_id(lang: str) -> str:
    wanted = config.normalize_lang(lang)
    for f in load_manifest():
        if f.kind == "piper" and f.lang == wanted and f.default:
            return f.voice_id
    raise LookupError(f"no default voice for {wanted}")


def piper_voice_files(voice_id: str) -> list[ManifestFile]:
    return [f for f in load_manifest() if f.kind == "piper" and f.voice_id == voice_id]


def piper_voice_paths(voice_id: str) -> tuple[Path, Path]:
    files = piper_voice_files(voice_id)
    onnx = next(f.path for f in files if f.dest.endswith(".onnx"))
    cfg = next(f.path for f in files if f.dest.endswith(".onnx.json"))
    return onnx, cfg


def piper_voice_ready(voice_id: str) -> bool:
    files = piper_voice_files(voice_id)
    return bool(files) and all(f.path.is_file() for f in files)


def vosk_ready(lang: str) -> bool:
    model_dir = config.vosk_model_dir(lang)
    return model_dir.is_dir() and any(model_dir.iterdir())


# ---------------------------------------------------------------- downloading

class DownloadError(Exception):
    pass


class ConsoleProgress:
    """Single-line text progress bar, redraws only when the percent changes."""

    def __init__(self, width: int = 24) -> None:
        self._width = width
        self._last: tuple[str, int] = ("", -1)

    def __call__(self, label: str, done: int, total: int) -> None:
        pct = int(done * 100 / total) if total > 0 else 0
        if (label, pct) == self._last and done < total:
            return
        self._last = (label, pct)
        filled = self._width * pct // 100
        bar = "#" * filled + "." * (self._width - filled)
        mb = 1024 * 1024
        print(f"\r  {label}: [{bar}] {pct:3d}% {done / mb:.1f}/{total / mb:.1f} MB", end="", flush=True)
        if total > 0 and done >= total:
            print()


@contextmanager
def _http(client: httpx.Client | None) -> Iterator[httpx.Client]:
    if client is not None:
        yield client
        return
    own = httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0, read=60.0))
    try:
        yield own
    finally:
        own.close()


def _download_one(
    client: httpx.Client, url: str, dst: Path, sha256: str | None, label: str, on_progress: ProgressCb | None
) -> None:
    part = dst.with_name(dst.name + ".part")
    offset = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    with client.stream("GET", url, headers=headers) as resp:
        if resp.status_code == 416 and offset:
            pass  # the .part file already holds the whole file
        else:
            resp.raise_for_status()
            if offset and resp.status_code != 206:
                offset = 0  # server ignored Range: restart from zero
            total = offset + int(resp.headers.get("Content-Length") or 0)
            done = offset
            with part.open("ab" if offset else "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress is not None:
                        on_progress(label, done, max(total, done))
    if sha256 is not None and sha256_file(part) != sha256.lower():
        part.unlink(missing_ok=True)
        raise DownloadError(f"sha256 mismatch for {url}")
    part.replace(dst)


def download_file(
    urls: list[str],
    dst: Path,
    *,
    sha256: str | None = None,
    client: httpx.Client | None = None,
    on_progress: ProgressCb | None = None,
    label: str = "",
) -> None:
    """Download to dst via the first working url (primary, then mirrors). Resumes dst.part."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with _http(client) as http:
        for url in urls:
            try:
                _download_one(http, url, dst, sha256, label or dst.name, on_progress)
                return
            except (httpx.HTTPError, OSError, DownloadError) as exc:
                errors.append(f"{url}: {exc}")
                log.warning("download failed: %s: %s", url, exc)
    raise DownloadError("; ".join(errors) or "no urls")


def _safe_extract(zip_path: Path, target_dir: Path) -> None:
    root = target_dir.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.namelist():
            if not (root / member).resolve().is_relative_to(root):
                raise DownloadError(f"unsafe path in zip: {member}")
        zf.extractall(target_dir)


def ensure_vosk_model(
    lang: str, *, client: httpx.Client | None = None, on_progress: ProgressCb | None = None
) -> bool:
    lang = config.normalize_lang(lang)
    if vosk_ready(lang):
        return True
    entry = next(f for f in load_manifest() if f.kind == "vosk" and f.lang == lang)
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        download_file(entry.urls, entry.path, sha256=entry.sha256, client=client, on_progress=on_progress, label=entry.id)
        staging = config.MODELS_DIR / f".extract-{entry.extract_dir}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        _safe_extract(entry.path, staging)
        shutil.rmtree(config.vosk_model_dir(lang), ignore_errors=True)
        (staging / entry.extract_dir).replace(config.vosk_model_dir(lang))
        shutil.rmtree(staging, ignore_errors=True)
        entry.path.unlink(missing_ok=True)
    except (DownloadError, OSError, zipfile.BadZipFile) as exc:
        log.warning("vosk model %s failed: %s", lang, exc)
        entry.path.unlink(missing_ok=True)
        return False
    return vosk_ready(lang)


def ensure_piper_voice(
    voice_id: str, *, client: httpx.Client | None = None, on_progress: ProgressCb | None = None
) -> bool:
    files = piper_voice_files(voice_id)
    if not files:
        return False
    try:
        for f in files:
            if not f.path.is_file():
                download_file(f.urls, f.path, sha256=f.sha256, client=client, on_progress=on_progress, label=f.id)
    except (DownloadError, OSError) as exc:
        log.warning("piper voice %s failed: %s", voice_id, exc)
        return False
    return True


_inflight_lock = threading.Lock()
_inflight: set[str] = set()


def _ensure_lang_models(
    lang: str, client: httpx.Client | None, on_progress: ProgressCb | None, say: bool
) -> bool:
    ok = True
    steps: list[tuple[str, Callable[[], bool], bool]] = [
        ("vosk", lambda: ensure_vosk_model(lang, client=client, on_progress=on_progress), vosk_ready(lang)),
        (
            "voice",
            lambda: ensure_piper_voice(default_voice_id(lang), client=client, on_progress=on_progress),
            piper_voice_ready(default_voice_id(lang)),
        ),
    ]
    for key, run, present in steps:
        if present:
            continue
        if say:
            print(_tr(lang, "model_dl", what=_tr(lang, key)))
        if not run():
            ok = False
            if say:
                print(_tr(lang, "model_fail", what=_tr(lang, key), err=tr("see_logs", lang)))
    return ok


def ensure_models_for_lang(
    lang: str,
    background: bool = False,
    on_progress: ProgressCb | None = None,
    on_ready: ReadyCb | None = None,
    client: httpx.Client | None = None,
) -> bool:
    """Make sure the Vosk model and default voice of lang exist.

    Foreground: returns True on success. Background: returns True if a job was started
    (False if one for this language is already running); on_ready(lang, ok) fires when done.
    """
    lang = config.normalize_lang(lang)

    def _job() -> bool:
        try:
            ok = _ensure_lang_models(lang, client, on_progress, say=not background)
        finally:
            with _inflight_lock:
                _inflight.discard(lang)
        if on_ready is not None:
            on_ready(lang, ok)
        return ok

    with _inflight_lock:
        if background and lang in _inflight:
            return False
        _inflight.add(lang)
    if not background:
        if on_progress is None:
            on_progress = ConsoleProgress()
        return _job()
    threading.Thread(target=_job, name=f"jarvis-models-{lang}", daemon=True).start()
    return True


# ---------------------------------------------------------------- Umbrella + lua

def find_bundled_lua() -> Path | None:
    for p in (
        config.APP_DIR / LUA_NAME,
        config.APP_DIR / "lua" / LUA_NAME,
        config.BUNDLE_DIR / "lua" / LUA_NAME,
        config.BUNDLE_DIR / LUA_NAME,
    ):
        if p.is_file():
            return p
    return None


def find_umbrella_scripts_dirs() -> list[Path]:
    appdata = os.environ.get("APPDATA", "")
    root = Path(appdata) if appdata else None
    if root is None or not root.is_dir():
        return []
    found: list[Path] = []
    try:
        for entry in sorted(root.iterdir()):
            scripts = entry / "scripts"
            if entry.is_dir() and scripts.is_dir() and any((entry / m).exists() for m in UMBRELLA_MARKERS):
                found.append(scripts)
    except OSError:
        pass
    return found


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def resolve_umbrella_dir(lang: str, interactive: bool) -> Path | None:
    env = config.settings.umbrella_dir
    if env and Path(env).is_dir():
        return Path(env)
    saved = str(_read_install_json().get("umbrella_dir", ""))
    if saved and Path(saved).is_dir():
        return Path(saved)

    candidates = find_umbrella_scripts_dirs()
    chosen: Path | None = None
    if len(candidates) == 1 or (candidates and not interactive):
        chosen = candidates[0]
    elif candidates:
        for i, c in enumerate(candidates, 1):
            print(f"  {i}. {c}")
        answer = _ask(_tr(lang, "pick_dir"))
        chosen = candidates[int(answer) - 1] if answer.isdigit() and 0 < int(answer) <= len(candidates) else candidates[0]
    elif interactive:
        answer = _ask(_tr(lang, "ask_dir"))
        if answer and Path(answer).is_dir():
            chosen = Path(answer)
    if chosen is not None:
        _update_install_json(umbrella_dir=str(chosen))
    return chosen


@dataclass(frozen=True)
class LuaInstallResult:
    status: str  # installed | updated | current | no_source | no_umbrella | failed
    path: Path | None = None


def install_lua_script(lang: str, interactive: bool) -> LuaInstallResult:
    src = find_bundled_lua()
    if src is None:
        print(_tr(lang, "lua_no_src"))
        return LuaInstallResult("no_source")
    scripts_dir = resolve_umbrella_dir(lang, interactive)
    if scripts_dir is None:
        print(_tr(lang, "lua_no_dir", name=LUA_NAME))
        return LuaInstallResult("no_umbrella")

    dst = scripts_dir / LUA_NAME
    try:
        if dst.is_file() and sha256_file(dst) == sha256_file(src):
            print(_tr(lang, "lua_current"))
            return LuaInstallResult("current", dst)
        existed = dst.is_file()
        if existed:
            shutil.copy2(dst, dst.with_name(dst.name + ".backup"))
        shutil.copy2(src, dst)
    except OSError as exc:
        print(_tr(lang, "lua_fail", err=str(exc)))
        return LuaInstallResult("failed", dst)
    print(_tr(lang, "lua_update" if existed else "lua_install", path=str(dst)))
    print(_tr(lang, "enable"))
    return LuaInstallResult("updated" if existed else "installed", dst)


# ---------------------------------------------------------------- entry point

@dataclass
class SetupResult:
    lang: str
    first_run: bool
    lua: LuaInstallResult
    models_ok: bool
    errors: list[str] = field(default_factory=list)


def create_data_dirs() -> None:
    for d in (config.DATA_DIR, config.MODELS_DIR, config.MODELS_DIR / "piper", config.META_DIR, config.LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def run_first_time_setup(
    lang: str | None = None,
    *,
    client: httpx.Client | None = None,
    interactive: bool | None = None,
    on_progress: ProgressCb | None = None,
    download_models: bool = True,
) -> SetupResult:
    """Create data dirs, install the Lua script into Umbrella, fetch models of the language."""
    lang = config.normalize_lang(lang or config.settings.language)
    ask = _is_interactive() if interactive is None else interactive
    first_run = not config.INSTALL_JSON.exists()
    errors: list[str] = []
    try:
        create_data_dirs()
        (config.DATA_DIR / ".env").touch(exist_ok=True)
    except OSError as exc:
        errors.append(f"data dir: {exc}")
    lua = install_lua_script(lang, ask)
    models_ok = True
    if download_models:
        models_ok = ensure_models_for_lang(lang, background=False, on_progress=on_progress, client=client)
        if not models_ok:
            errors.append("models")
    _update_install_json(setup_version=1)
    return SetupResult(lang=lang, first_run=first_run, lua=lua, models_ok=models_ok, errors=errors)
