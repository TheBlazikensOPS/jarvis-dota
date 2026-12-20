from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_version  # noqa: E402


def _load(name: str) -> dict:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # YAML 1.1 parses the key "on" as True
    return data


def _steps_text(job: dict) -> str:
    return "\n".join(str(s.get("run", "")) + str(s.get("uses", "")) for s in job["steps"])


def test_ci_triggers_and_jobs() -> None:
    ci = _load("ci.yml")
    assert {"push", "pull_request"} <= set(ci["on"])
    assert set(ci["jobs"]) == {"python", "lua", "worker", "version", "windows"}
    assert "pytest -q" in _steps_text(ci["jobs"]["python"])
    assert ci["jobs"]["python"]["runs-on"] == "ubuntu-latest"
    assert "lupa" in _steps_text(ci["jobs"]["lua"]) and "test_lua_" in _steps_text(ci["jobs"]["lua"])
    worker = _steps_text(ci["jobs"]["worker"])
    assert "npm ci" in worker and "npm test" in worker and "npm run typecheck" in worker
    windows = ci["jobs"]["windows"]
    assert windows["runs-on"] == "windows-latest"
    assert all(step in _steps_text(windows) for step in ("pytest -q", "pyinstaller", "--self-test"))
    assert any(step.get("with", {}).get("node-version") == "24" for step in ci["jobs"]["worker"]["steps"])
    assert "check_version.py" in _steps_text(ci["jobs"]["version"])


def test_release_pipeline() -> None:
    rel = _load("release.yml")
    assert rel["on"]["push"]["tags"] == ["v*"]
    jobs = rel["jobs"]
    assert jobs["build"]["runs-on"] == "windows-latest"
    assert "check_version.py" in _steps_text(jobs["verify"])
    build = _steps_text(jobs["build"])
    assert all(step in build for step in ("pytest -q", "pyinstaller", "--self-test", "SHA256SUMS.txt"))
    for asset in ("JarvisVoice.exe", "jarvis_voice.lua", "latest.txt", "SHA256SUMS.txt"):
        assert asset in _steps_text(jobs["publish"])
    # latest.txt on main is written only after the release is published
    assert jobs["update-latest"]["needs"] == "publish"
    assert "latest.txt" in _steps_text(jobs["update-latest"])
    assert jobs["update-latest"]["permissions"]["contents"] == "write"


def test_no_upx_anywhere() -> None:
    spec = (ROOT / "JarvisVoice.spec").read_text(encoding="utf-8")
    assert not re.search(r"upx\s*=\s*True", spec)
    assert len(re.findall(r"upx\s*=\s*False", spec)) >= 1
    assert "console=True" in spec and "COLLECT(" not in spec
    for text in (_load("release.yml"), _load("ci.yml")):
        assert "upx" not in str(text).lower()


def test_spec_bundles_required_data() -> None:
    spec = (ROOT / "JarvisVoice.spec").read_text(encoding="utf-8")
    for needle in ("lua/jarvis_voice.lua", "jarvis/data/*.json", "jarvis/meta/hero_ids.json", "run_jarvis.py"):
        assert needle in spec
    for pkg in ("vosk", "piper_tts", "pyaudiowpatch", "onnxruntime", "certifi"):
        assert f"'{pkg}'" in spec


def test_requirements_and_env_example() -> None:
    dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    for pkg in ("pytest", "lupa", "pyinstaller", "pyyaml"):
        assert pkg in dev
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    keys = {l.split("=")[0] for l in env.splitlines() if "=" in l and not l.startswith("#")}
    assert keys >= {
        "JARVIS_PORT", "JARVIS_LANG", "JARVIS_PROXY_URL", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
        "LLM_PROVIDER", "GEMINI_MODELS", "WAKE_WORD", "LOOPBACK_SECONDS", "AUTO_UPDATE_EXE",
        "JARVIS_EXPERIMENTAL_QUEUE", "JARVIS_UMBRELLA_DIR", "META_DAYS", "META_BRACKET", "META_TTL_HOURS",
    }


def test_check_version_script(tmp_path: Path) -> None:
    (tmp_path / "lua").mkdir()
    (tmp_path / "jarvis").mkdir()
    (tmp_path / "lua" / "jarvis_voice.lua").write_text('local JV_VERSION = "1.2.3"\n', encoding="utf-8")
    (tmp_path / "jarvis" / "__init__.py").write_text('__version__ = "1.2.3"\n', encoding="utf-8")
    (tmp_path / "latest.txt").write_text("1.2.3\n", encoding="utf-8")
    assert check_version.check(tmp_path) == []
    assert check_version.check(tmp_path, "v1.2.3") == []
    assert check_version.check(tmp_path, "v1.2.4")
    (tmp_path / "latest.txt").write_text("1.2.2\n", encoding="utf-8")
    assert check_version.check(tmp_path)


def test_repo_versions_in_sync() -> None:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_version.py")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
