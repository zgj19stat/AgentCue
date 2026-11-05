import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    # Serialize once with the C encoder rather than holding callers' locks
    # across thousands of incremental pretty-print writes. Durability is unchanged.
    payload=json.dumps(value, separators=(',', ':'), ensure_ascii=False)+'\n'
    with tmp.open('w') as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def config():
    return json.loads((ROOT / 'config.json').read_text())
