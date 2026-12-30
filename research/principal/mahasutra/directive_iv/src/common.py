from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
PARENT=ROOT.parent
II=PARENT/"directive_ii"
III=PARENT/"directive_iii"
sys.path[:0]=[str(III/"src"),str(II/"src"),str(PARENT/"src"),str(II/"experiments"),str(PARENT/"experiments")]


def read(path):
    return json.loads(path.read_bytes())


def encode(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+"\n",encoding="utf-8",newline="\n")
