"""Content digests.  Everything the engine compares is one of these strings."""

import hashlib
import json
import os
from pathlib import Path

ABSENT = "absent"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_digest(obj) -> str:
    """Digest of a JSON-able object, independent of key order."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return sha(text.encode())


def path_digest(path: str | os.PathLike) -> str:
    """Digest of a file's or directory tree's content; symlinks are followed.

    Metadata (mtime, owner) is deliberately ignored: only content counts.
    """
    p = Path(path)
    if p.is_file():
        return "file:" + sha(p.read_bytes())
    if p.is_dir():
        entries = {}
        for root, dirs, files in os.walk(p):
            dirs.sort()
            for name in sorted(files):
                fp = Path(root) / name
                entries[str(fp.relative_to(p))] = path_digest(fp)
        return "dir:" + json_digest(entries)
    return ABSENT
