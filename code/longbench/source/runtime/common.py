"""Atomic JSON and file-digest utilities."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def jsonl_lines(path):
    """Yield physical LF-delimited UTF-8 records, including a final unterminated one.

    U+2028/U+2029 and other Unicode separators inside JSON strings are data.
    A CR in CRLF remains JSON whitespace; a bare CR never creates a record.
    Callers retain their existing JSON validation and blank-line policy.
    """
    with Path(path).open(encoding='utf-8', newline='\n') as handle:
        yield from handle


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Callers synchronize mutable input. A unique sibling temp file also makes
    # independent writers safe from collisions at the atomic replace boundary.
    payload = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.new', dir=str(path.parent))
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(payload)
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()
