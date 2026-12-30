"""Resolve the pinned scientific modules without moving or editing their files."""
from pathlib import Path
import sys

WORKSTATION = Path(__file__).resolve().parents[1]
REPOSITORY = WORKSTATION.parent
RESEARCH = REPOSITORY / "research/principal/mahasutra"
V = RESEARCH / "directive_v"
IV = RESEARCH / "directive_iv"
sys.path.insert(0,str(V/"src"))
from setup_v import digest
