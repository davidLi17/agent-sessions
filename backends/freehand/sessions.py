#!/usr/bin/env python3
"""Read-only freehand session backend."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_json_sessions import main

if __name__ == '__main__':
    raise SystemExit(main('freehand'))
