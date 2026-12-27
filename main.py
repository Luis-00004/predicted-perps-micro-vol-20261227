"""Sandbox entrypoint for predicted-perps-week-01 (Python 3.13, stdlib only).

The make.fun sandbox runs with no network and env_secrets=false; its only job
is to copy the bind receipt PREDICTED.json from the repository root to
/output/PREDICTED.json. Live paper trading runs separately via bot.py on
Luis's own infrastructure.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = []
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "").strip()
    if bot_dir:
        candidates.append(Path(bot_dir) / "PREDICTED.json")
    candidates.append(Path("/bot/PREDICTED.json"))
    candidates.append(Path(__file__).resolve().parent / "PREDICTED.json")
    candidates.append(Path.cwd() / "PREDICTED.json")
    for src in candidates:
        if src.is_file():
            shutil.copyfile(src, output_dir / "PREDICTED.json")
            print(f"copied {src} -> {output_dir / 'PREDICTED.json'}")
            return 0
    print("PREDICTED.json not found in any candidate location", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
