#!/usr/bin/env python3
"""Generate the deterministic synthetic OLTP extract (thin wrapper around the CLI).

Usage:
    python scripts/generate_data.py --days 14 --seed 42
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from retail_dw.cli import main

if __name__ == "__main__":
    sys.exit(main(["generate", *sys.argv[1:]]))
