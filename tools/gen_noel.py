#!/usr/bin/env python3
"""Dev wrapper for the noel-clock art generator.

The real generator lives at apps/noel-clock/gen_noel.py (a flat file that the
k3s library installer fetches into the pod). This wrapper just delegates to it
so `python tools/gen_noel.py` keeps working from the repo root without
duplicating any art logic.
"""
import sys
from pathlib import Path

VENDORED = Path(__file__).resolve().parent.parent / "apps" / "noel-clock" / "gen_noel.py"

if not VENDORED.exists():
    sys.exit(f"vendored generator not found: {VENDORED}")

code = compile(VENDORED.read_text(encoding="utf-8"), str(VENDORED), "exec")
sys.argv[0] = str(VENDORED)
exec(code, {"__file__": str(VENDORED), "__name__": "__main__"})
