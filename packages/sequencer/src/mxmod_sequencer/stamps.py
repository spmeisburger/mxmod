"""Files as records name them: a path, resolved against the record's directory, and a stamp (size
and mtime). No hashing: a file is the one a record wrote while its stamp is the same."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

# mtimes round-trip through ISO text at microseconds
_TOLERANCE = timedelta(microseconds=1)


@dataclass(frozen=True)
class Stamp:
    size: int
    mtime: datetime

    def same(self, other: Stamp | None) -> bool:
        return (
            other is not None
            and self.size == other.size
            and abs(self.mtime - other.mtime) <= _TOLERANCE
        )


def resolve(path: str, directory: str) -> str:
    """A recorded path as an absolute one, lexically: symlinks are kept as recorded."""
    return os.path.normpath(os.path.join(directory, path))


def parse(entry: Any, directory: str) -> tuple[str, Stamp | None] | None:
    """A record's file entry, `{path, size, mtime}` or a bare path (planned), resolved."""
    if isinstance(entry, str):
        return resolve(entry, directory), None
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
        return None
    try:
        stamp = Stamp(int(entry["size"]), datetime.fromisoformat(entry["mtime"]))
    except (KeyError, TypeError, ValueError):
        stamp = None
    return resolve(entry["path"], directory), stamp


def current(path: str) -> Stamp | None:
    """The file's stamp now (through symlinks, as the controller stamps it), or None if absent."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not os.path.isfile(path):
        return None
    return Stamp(st.st_size, datetime.fromtimestamp(st.st_mtime, UTC))
