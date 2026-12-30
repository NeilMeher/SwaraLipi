"""Locate the pinned research predecessor modules without changing them."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
IV = ROOT.parent / "directive_iv"
sys.path.insert(0, str(IV / "src"))
from common import digest, read, write

CONFIG = read(ROOT / "configs/engine.json")
