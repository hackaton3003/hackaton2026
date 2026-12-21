"""host/ tests: make host/lib importable (patrol.py). Run from the repo root: python3 -m pytest host/tests -q"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
