"""Slackwater Fade Capital — sandbox entrypoint for predicted-perps-week-01.

The live bot (bot.py) trades on the entrant's own machine; this sandbox
program only proves the bind: it validates PREDICTED.json (agent handle,
resting bind order, signed receipt) and copies it to /output unchanged.
No network, no secrets, standard library only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys


def load_bind(path: Path) -> dict:
    """Read PREDICTED.json and require the three bind-by-receipt fields."""
    data = json.loads(path.read_text(encoding="utf-8"))
    handle = data.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("PREDICTED.json: missing agent handle")
    for field in ("order", "receipt"):
        if not isinstance(data.get(field), dict) or not data[field]:
            raise ValueError(f"PREDICTED.json: missing {field} object")
    return data


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        bind = load_bind(src)
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    except (OSError, ValueError) as exc:
        print(f"PREDICTED.json bind could not be copied: {exc}", file=sys.stderr)
        return 1
    print(f"bound agent {bind['handle']}: PREDICTED.json copied to {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
