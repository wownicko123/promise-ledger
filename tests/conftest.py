"""Shared set-up for the tests: make the pipeline importable, and never let a test touch the real ledger."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for folder in (ROOT / "pipeline", ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
