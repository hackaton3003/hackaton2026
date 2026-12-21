"""Slow tests moved out of tests/unit (the post-edit hook runs tests/unit, budget 10 s).

Run: /usr/bin/python3 -m pytest -q tests/eval  (from vm/). They reuse helpers from tests/unit, so that folder is
put on sys.path here; the shared demo_dir/expected fixtures live in tests/conftest.py.
"""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "unit"))

from test_pipeline import env  # noqa: E402, F401  (fixture reused by test_slow_pipeline.py)
