"""Make ``advanced/`` importable (``case_review``, ``agui``) when running ``pytest advanced``."""

import sys
from pathlib import Path

HERE = str(Path(__file__).resolve().parent)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
