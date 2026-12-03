"""The job record, `[<prefix>_]<front end>.<command>.jsonl` (docs/record.md).

JSON Lines, appended, never rewritten (Writer): the HEADER line at go (what the front end was
asked and planned); for each step a BODY line as it starts and one as it ends (what it ran and did); the
FOOTER line at the end (the outcome and the results), whatever the exit status. A record with no
FOOTER is a job still running, or one whose controller was killed. `read` assembles the lines into
one dictionary, the shape the digest renders. Files are recorded by path, size and mtime. Paths are
relative to the record's directory, except where the user gave an absolute path.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# The record's layout and fixed keys, control's: its three sections, the HEADER's, the step lines',
# the FOOTER's job-level keys. Bumped when they change. A front end versions what it puts in (its
# results, experiments, artifacts: FrontEnd.results_format, the HEADER's `front_end_format`)
# apart, so either changes without the other. Readers read this format only.
FORMAT = "mxmod-job/1"


def now() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


def relative(path: str, cwd: Path, sidecar_dir: Path) -> str:
    """A path given relative to `cwd`, made relative to the sidecar's directory."""
    if os.path.isabs(path):
        return path
    return os.path.relpath(os.path.abspath(cwd / path), os.path.abspath(sidecar_dir))


def file_info(path: str, cwd: Path, sidecar_dir: Path) -> dict[str, Any]:
    stat = (cwd / path).stat()
    mtime = datetime.fromtimestamp(stat.st_mtime, UTC).astimezone().isoformat()
    return {"path": relative(path, cwd, sidecar_dir), "size": stat.st_size, "mtime": mtime}


HEADER, STEP, FOOTER = "header", "step", "footer"


@dataclass
class Record:
    """A job record, as the controller builds it, the file holds it and the digest renders it: its
    three sections, each a dictionary.

    - `header`: what the front end was asked and planned, `plan` the steps (each its program, command
      line, arguments, inputs and outputs, ▸ line).
    - `steps`: per planned step, what its BODY lines say: `start` (its start time) once started;
      at its end, its results' keys, artifacts, patches, actions, exit code and time. {} until
      it starts.
    - `footer`: the outcome and the results; None until the job ends (in the controller, the
      keys gathered while the job runs, `status` set at the end).
    """

    header: dict[str, Any]
    steps: list[dict[str, Any]] = field(default_factory=list)
    footer: dict[str, Any] | None = None
    torn: bool = False  # read: a last line cut short, left out

    def __post_init__(self) -> None:
        while len(self.steps) < len(self.plan):
            self.steps.append({})

    @property
    def plan(self) -> list[dict[str, Any]]:
        return self.header.get("plan", [])

    @property
    def status(self) -> str:
        """`running` until the FOOTER says otherwise."""
        return (self.footer or {}).get("status", "running")

    @property
    def format(self) -> str:
        """The layout's version (control's: FORMAT)."""
        return str(self.header.get("format", ""))

    @property
    def front_end(self) -> str:
        return str(self.header.get("front_end", ""))

    @property
    def front_end_format(self) -> str:
        """The version of what the front end put in (its results, experiments, artifacts)."""
        return str(self.header.get("front_end_format", ""))


class Writer:
    """The record's lines, appended as each section is known, none written again;
    the controller the only writer, each line synced."""

    def __init__(self, path: Path):
        self.path = path

    def _append(self, line: dict[str, Any], mode: str = "a") -> None:
        with open(self.path, mode) as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def start(self, record: Record) -> None:
        """The HEADER (a new file)."""
        self._append({"kind": HEADER, **record.header}, "w")

    def step(self, record: Record, i: int, phase: str) -> None:
        """A step's BODY line: at its start, its time; at its end, everything it added."""
        body = record.steps[i]
        line: dict[str, Any] = {
            "kind": STEP,
            "phase": phase,
            "index": i,
            "program": record.plan[i]["backend"],
        }
        if phase == "start":
            line["time"] = body.get("start")
        else:
            line |= {k: v for k, v in body.items() if k != "start"}
        self._append(line)

    def end(self, record: Record) -> None:
        """The FOOTER, whatever the exit status."""
        self._append({"kind": FOOTER, **(record.footer or {})})


def read(path: Path) -> Record:
    """A record's lines as its sections. A torn last line (a write cut short) is left out, `torn`
    said. ValueError if the file isn't a record (no HEADER line first)."""
    lines = path.read_text().splitlines()
    parsed: list[dict[str, Any]] = []
    torn = False
    for n, text in enumerate(lines):
        try:
            parsed.append(json.loads(text))
        except ValueError:
            if n == len(lines) - 1 and parsed:
                torn = True
                continue
            raise
    if not parsed or not isinstance(parsed[0], dict) or parsed[0].get("kind") != HEADER:
        raise ValueError("no header line")
    record = Record({k: v for k, v in parsed[0].items() if k != "kind"}, torn=torn)
    for line in parsed[1:]:
        kind, i = line.get("kind"), line.get("index", -1)
        if kind == STEP and isinstance(i, int) and 0 <= i < len(record.steps):
            if line.get("phase") == "start":
                record.steps[i]["start"] = line.get("time")
            else:
                record.steps[i].update(
                    {
                        k: v
                        for k, v in line.items()
                        if k not in ("kind", "phase", "index", "program")
                    }
                )
        elif kind == FOOTER:
            record.footer = {k: v for k, v in line.items() if k != "kind"}
    return record
