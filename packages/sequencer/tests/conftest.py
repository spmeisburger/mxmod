"""A project of records, written as the controller writes them, on a clock of whole seconds so that
every file's stamp and every job's times are distinct."""

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mxmod_control import sidecar
from mxmod_control.sidecar import Record
from mxmod_sequencer.index import Index
from mxmod_sequencer.scan import scan

HOST = "testhost"
BASE = datetime(2026, 12, 8, 9, 0, tzinfo=UTC).timestamp()


class Project:
    def __init__(self, root: Path):
        self.root = root
        self.tick = 0

    def clock(self) -> float:
        self.tick += 1
        return BASE + self.tick

    def iso(self, t: float) -> str:
        return datetime.fromtimestamp(t, UTC).isoformat()

    def write(self, path: str, text: str | None = None) -> Path:
        """A file, as a program or a person writes it."""
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if text is not None else f"{path} at {self.tick}\n")
        t = self.clock()
        os.utime(p, (t, t))
        return p

    def job(
        self,
        command: str,
        reads=(),
        writes=(),
        removes=(),
        status="ok",
        where=".",
        record=None,
        footer=True,
        pid=None,
        host=HOST,
    ) -> Path:
        """A job run in `where` (paths relative to it): its record, its outputs written."""
        d = self.root / where
        d.mkdir(parents=True, exist_ok=True)
        start = self.clock()
        header = {
            "format": sidecar.FORMAT,
            "front_end": "toy",
            "command": command,
            "command_line": ["toy", command, *reads],
            "inputs": [sidecar.file_info(r, d, d) for r in reads],
            "outputs": list(writes),
            "removed": [sidecar.file_info(r, d, d) for r in removes],
            "cwd": ".",
            "machine": {"host": host},
            "pid": pid if pid is not None else 999999,
            "start": self.iso(start),
        }
        for r in removes:
            (d / r).unlink()
        path = d / (record or f"toy.{command}.jsonl")
        writer = sidecar.Writer(path)
        writer.start(Record(header))
        if not footer:
            return path
        for w in writes:
            self.write(os.path.join(where, w))
        end = {
            "status": status,
            "outputs": [sidecar.file_info(w, d, d) for w in writes],
            "end": self.iso(self.clock()),
            "exit_code": 0 if status == "ok" else 1,
        }
        if status != "ok":
            end["error"] = f"{command} went wrong\nmore"
        writer.end(Record(header, footer=end))
        return path

    def index(self, root=None) -> Index:
        records, _ = scan(root or self.root)
        return Index(records, root or self.root, here=HOST)


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)
