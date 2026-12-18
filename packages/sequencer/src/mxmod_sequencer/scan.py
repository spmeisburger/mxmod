"""The job records under a directory: `*.jsonl` files whose first line is an `mxmod-job/1` HEADER.
Other JSON Lines files are passed over silently; a record in another layout, or unreadable, gets a
note."""

from __future__ import annotations

import json
import os
from pathlib import Path

from mxmod_control import sidecar
from mxmod_control.sidecar import Record


def _first_line(path: Path) -> dict | None:
    try:
        with open(path) as f:
            line = json.loads(f.readline())
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return line if isinstance(line, dict) and line.get("kind") == sidecar.HEADER else None


def scan(root: str | Path) -> tuple[list[tuple[Path, Record]], list[str]]:
    """(record path, record) for each record under `root`, sorted by path, and the notes. Dot
    directories are skipped, symlinked directories not followed."""
    records: list[tuple[Path, Record]] = []
    notes: list[str] = []
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = sorted(d for d in subdirectories if not d.startswith("."))
        for name in sorted(files):
            if not name.endswith(".jsonl"):
                continue
            path = Path(directory) / name
            header = _first_line(path)
            if header is None:
                continue
            if header.get("format") != sidecar.FORMAT:
                notes.append(
                    f"{path}: a record in another layout ({header.get('format')}), skipped"
                )
                continue
            try:
                records.append((path, sidecar.read(path)))
            except (OSError, ValueError) as e:
                notes.append(f"{path}: unreadable ({e}), skipped")
    return records, notes
