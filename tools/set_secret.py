#!/usr/bin/env python3
"""Save a secret into .env without showing it on screen (or to Claude).

Usage:  .venv/bin/python tools/set_secret.py EPIDEMIC_SOUND_MCP_API_KEY
Paste the value when asked (input is hidden). Replaces the line if it exists.
"""
import getpass
import re
import sys
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"


def set_secret(name: str, value: str, env: Path = ENV) -> None:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
        raise ValueError("name must look like MY_API_KEY")
    if not value or "\n" in value:
        raise ValueError("empty or multi-line value")
    lines = env.read_text().splitlines() if env.exists() else []
    lines = [l for l in lines if not l.startswith(name + "=")]
    lines.append(f"{name}={value}")
    env.write_text("\n".join(lines) + "\n")
    env.chmod(0o600)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    key = sys.argv[1]
    val = getpass.getpass(f"Paste {key} (hidden), then press Enter: ").strip()
    set_secret(key, val)
    print(f"Saved {key} to .env ({len(val)} characters).")
