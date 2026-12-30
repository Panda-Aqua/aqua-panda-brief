"""Shared helpers for the tools in this folder."""
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


class ToolError(Exception):
    """An expected failure with a message the user can act on."""


def load_brand():
    return read_json(ROOT / "brand" / "brand.json")


def read_json(path):
    path = Path(path)
    if not path.exists():
        raise ToolError(f"Missing file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise ToolError(f"{path} is not valid JSON: {e}") from e


def write_json(path, data):
    """Write through a temp file so a crash never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def require_env(name):
    load_dotenv(ROOT / ".env", encoding="utf-8-sig")
    value = os.environ.get(name, "").strip()
    if not value:
        raise ToolError(f"{name} is not set. Add it to .env in the project root.")
    return value


def run_cli(main):
    """Run main(), turning expected failures into a clean message and exit code 1."""
    for stream in (sys.stdout, sys.stderr):
        # Line buffering shows progress (such as a sign-in link) straight away.
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    try:
        main()
    except ToolError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
