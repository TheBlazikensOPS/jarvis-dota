"""Check that lua, python and latest.txt carry the same version (optionally equal to a tag)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LUA_RE = re.compile(r'^local JV_VERSION = "([^"]+)"', re.M)
PY_RE = re.compile(r'^__version__ = "([^"]+)"', re.M)


def read_versions(root: Path = ROOT) -> dict[str, str]:
    found: dict[str, str] = {}
    for key, path, regex in (
        ("lua", root / "lua" / "jarvis_voice.lua", LUA_RE),
        ("python", root / "jarvis" / "__init__.py", PY_RE),
    ):
        match = regex.search(path.read_text(encoding="utf-8"))
        found[key] = match.group(1) if match else ""
    found["latest.txt"] = (root / "latest.txt").read_text(encoding="utf-8").strip()
    return found


def check(root: Path = ROOT, tag: str = "") -> list[str]:
    versions = read_versions(root)
    if tag:
        versions["tag"] = tag[1:] if tag.startswith("v") else tag
    errors = [f"{k}: missing version" for k, v in versions.items() if not v]
    if len({v for v in versions.values() if v}) > 1:
        errors.append("version mismatch: " + ", ".join(f"{k}={v}" for k, v in versions.items()))
    return errors


def main(argv: list[str]) -> int:
    errors = check(ROOT, argv[1] if len(argv) > 1 else "")
    for e in errors:
        print(e, file=sys.stderr)
    if not errors:
        print("versions ok: " + read_versions()["python"])
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
