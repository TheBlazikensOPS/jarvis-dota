from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sys
import threading
import zipfile
from pathlib import Path

import httpx

from jarvis import GITHUB_REPO, __version__
from jarvis.config import APP_DIR, BUNDLE_DIR, MODELS_DIR, VOSK_MODEL_DIR, VOSK_MODEL_URL

log = logging.getLogger("jarvis.installer")

PIPER_DIR = MODELS_DIR / "piper"
PIPER_DMITRI_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_bundled_lua() -> Path | None:
    candidates = [
        APP_DIR / "jarvis_voice.lua",
        APP_DIR / "lua" / "jarvis_voice.lua",
        BUNDLE_DIR / "lua" / "jarvis_voice.lua",
        BUNDLE_DIR / "jarvis_voice.lua",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def _find_umbrella_scripts_dirs() -> list[Path]:
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return []
    root = Path(appdata)
    if not root.is_dir():
        return []
    found: list[Path] = []
    try:
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            scripts_dir = entry / "scripts"
            if not scripts_dir.is_dir():
                continue
            if any((entry / marker).exists() for marker in ("gui.json", "db.json", "debug.log")):
                found.append(scripts_dir)
    except Exception:
        pass
    return found


def auto_install_lua_script() -> None:
    src = _find_bundled_lua()
    if src is None:
        return

    scripts_dirs = _find_umbrella_scripts_dirs()
    if not scripts_dirs:
        print(f"[J.A.R.V.I.S.] Папка Umbrella не найдена автоматически — скопируйте {src.name} в папку scripts чита вручную.")
        return

    src_hash = _sha256(src)
    for scripts_dir in scripts_dirs:
        dst = scripts_dir / "jarvis_voice.lua"
        if not dst.exists():
            if sys.stdin.isatty():
                try:
                    ans = input(
                        f"\n[J.A.R.V.I.S.] Найдена папка скриптов Umbrella:\n  {scripts_dir}\n"
                        "Установить jarvis_voice.lua автоматически? [Enter = Да / н = Нет]: "
                    ).strip().lower()
                except EOFError:
                    ans = "y"
                if ans in ("n", "н", "no", "нет"):
                    continue
            try:
                shutil.copy2(src, dst)
                print(f"[J.A.R.V.I.S.] Скрипт установлен в {dst}")
                print("[J.A.R.V.I.S.] Нажмите Reload Scripts в меню Umbrella, если Дота уже открыта.")
            except Exception as exc:
                print(f"[J.A.R.V.I.S.] Не удалось скопировать скрипт: {exc}")
        elif _sha256(dst) != src_hash:
            if sys.stdin.isatty():
                try:
                    ans = input(
                        f"\n[J.A.R.V.I.S.] В папке Umbrella устаревшая версия jarvis_voice.lua:\n  {dst}\n"
                        "Обновить скрипт автоматически? [Enter = Да / н = Нет]: "
                    ).strip().lower()
                except EOFError:
                    ans = "y"
                if ans in ("n", "н", "no", "нет"):
                    continue
            try:
                shutil.copy2(src, dst)
                print(f"[J.A.R.V.I.S.] Скрипт обновлён: {dst}")
                print("[J.A.R.V.I.S.] Нажмите Reload Scripts в меню Umbrella, если Дота уже открыта.")
            except Exception as exc:
                print(f"[J.A.R.V.I.S.] Не удалось обновить скрипт: {exc}")
        else:
            print("[J.A.R.V.I.S.] Скрипт jarvis_voice.lua в Umbrella установлен и актуален.")


def _download_with_progress(url: str, dst: Path, label: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    with httpx.Client(follow_redirects=True, timeout=180.0) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            with tmp.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        mb_done = downloaded / (1024 * 1024)
                        mb_all = total / (1024 * 1024)
                        print(f"\r  {label}: {pct:3d}% ({mb_done:.1f}/{mb_all:.1f} МБ)", end="", flush=True)
    print()
    tmp.replace(dst)


def ensure_first_run_models() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    if not VOSK_MODEL_DIR.exists():
        print("[J.A.R.V.I.S.] Первый запуск: скачиваю модель отклика на слово «Джарвис» (~45 МБ)...")
        zip_path = MODELS_DIR / "vosk-model-small-ru-0.22.zip"
        try:
            _download_with_progress(VOSK_MODEL_URL, zip_path, "Wake Word RU")
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(MODELS_DIR)
            zip_path.unlink(missing_ok=True)
        except Exception as exc:
            log.warning("Не удалось скачать модель Vosk (Push-to-Talk всё равно работает): %s", exc)
            zip_path.unlink(missing_ok=True)
            if VOSK_MODEL_DIR.exists():
                shutil.rmtree(VOSK_MODEL_DIR, ignore_errors=True)

    PIPER_DIR.mkdir(parents=True, exist_ok=True)
    onnx_dst = PIPER_DIR / "ru_RU-dmitri-medium.onnx"
    json_dst = PIPER_DIR / "ru_RU-dmitri-medium.onnx.json"
    if not onnx_dst.exists() or not json_dst.exists():
        print("[J.A.R.V.I.S.] Первый запуск: скачиваю быстрый голос «Дмитрий Турбо» (~60 МБ)...")
        try:
            if not json_dst.exists():
                _download_with_progress(f"{PIPER_DMITRI_BASE}/ru_RU-dmitri-medium.onnx.json", json_dst, "Конфиг голоса")
            if not onnx_dst.exists():
                _download_with_progress(f"{PIPER_DMITRI_BASE}/ru_RU-dmitri-medium.onnx", onnx_dst, "Голос Дмитрий")
        except Exception as exc:
            log.warning("Не удалось скачать голос Piper (будет использован облачный Neural): %s", exc)


def _version_tuple(tag: str) -> tuple[int, ...]:
    nums = []
    for part in tag.lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    return tuple(nums)


def check_github_updates_async() -> None:
    def _worker() -> None:
        try:
            resp = httpx.get(
                f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                headers={"User-Agent": "Jarvis-Dota-Updater"},
                timeout=4.0,
            )
            if resp.status_code != 200:
                return
            tag = str(resp.json().get("tag_name") or "").strip()
            if tag and _version_tuple(tag) > _version_tuple(__version__):
                print(
                    f"\n[J.A.R.V.I.S.] Доступна новая версия {tag} (текущая v{__version__}):\n"
                    f"  https://github.com/{GITHUB_REPO}/releases/latest\n"
                )
        except Exception:
            pass

    threading.Thread(target=_worker, name="jarvis-update-check", daemon=True).start()
