"""The index: the jobs of a set of records, the files they name and what has become of them, and
the graph between them (a job → the jobs that wrote the versions of its inputs it read).

From the records alone. A file is the version a record wrote while its stamp is the same; a job
whose input was rewritten, or modified, since it read it is stale, and so is everything
downstream. Rerunning a job identically still makes its readers stale (records carry no
fingerprints yet). A missing file is reported, not counted as staleness: results don't change when
a file they came from is deleted.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from mxmod_control.sidecar import Record

from . import process
from .stamps import Stamp, current, parse

OK, FAILED = "ok", "failed"
RUNNING, DEAD, UNKNOWN = process.RUNNING, process.DEAD, process.UNKNOWN
PRODUCED, MODIFIED, MISSING, EXTERNAL, CLAIMED = (
    "produced",
    "modified",
    "missing",
    "external",
    "claimed",
)

_EARLIEST = datetime.min.replace(tzinfo=UTC)


def _time(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


@dataclass(eq=False)
class Job:
    name: str  # the record's path from the root, without .jsonl
    record: Path
    command_line: list[str]
    step: str  # the command, with the record's prefix if it has one (p43_reindex)
    status: str  # OK, FAILED, RUNNING, DEAD, UNKNOWN
    start: datetime | None
    end: datetime | None
    host: str
    pid: object
    error: str
    inputs: list[tuple[str, Stamp | None]]
    # written (FOOTER, stamped), or for a job with no FOOTER, planned (unstamped)
    outputs: dict[str, Stamp | None]
    removed: list[str]
    parents: list[Job] = field(default_factory=list)
    children: list[Job] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # its inputs changed since it read them
    unwritten: list[str] = field(default_factory=list)  # inputs no job here wrote, as it read them
    read_from: dict[str, Job] = field(default_factory=dict)  # the others: an input → its writer
    stale: str | None = None  # why, if stale
    kept: bool = True  # any of its outputs present

    @property
    def finished(self) -> bool:
        return self.status in (OK, FAILED)

    @property
    def order(self) -> datetime:
        return self.start or _EARLIEST

    def last_activity(self) -> datetime | None:
        """The later of the record's mtime and its logs'."""
        times = []
        for path in [str(self.record), *(p for p in self.outputs if p.endswith(".log"))]:
            try:
                times.append(datetime.fromtimestamp(os.stat(path).st_mtime, UTC))
            except OSError:
                pass
        return max(times, default=None)


@dataclass(eq=False)
class File:
    path: str
    state: str  # PRODUCED, MODIFIED, MISSING, EXTERNAL, CLAIMED
    producer: Job | None = None  # the job whose version it is (or, modified or missing, was)
    readers: list[Job] = field(default_factory=list)
    removed_by: Job | None = None


def _step(name: str, header: dict) -> str:
    """`[<prefix>_]<command>` from `[<prefix>_]<front end>.<command>`, else the record's name."""
    tail = f"{header.get('front_end')}.{header.get('command')}"
    return name[: -len(tail)] + str(header.get("command")) if name.endswith(tail) else name


def _job(path: Path, record: Record, root: Path, here: str) -> Job:
    h, f = record.header, record.footer
    directory = str(path.parent.absolute())
    start = _time(h.get("start"))
    machine = h.get("machine")
    host = str(machine.get("host") or "") if isinstance(machine, dict) else ""
    if f is not None:
        status = OK if f.get("status") == OK else FAILED
        outputs = dict(p for o in f.get("outputs") or [] if (p := parse(o, directory)))
    else:
        status = process.state(h.get("pid"), host, start, here)
        outputs = dict(p for o in h.get("outputs") or [] if (p := parse(o, directory)))
        outputs = {k: None for k in outputs}
    name = os.path.relpath(path.absolute(), root.absolute())
    command_line = h.get("command_line")
    return Job(
        name=name.removesuffix(".jsonl"),
        record=path,
        command_line=[str(w) for w in command_line] if isinstance(command_line, list) else [],
        step=_step(path.name.removesuffix(".jsonl"), h),
        status=status,
        start=start,
        end=_time((f or {}).get("end")),
        host=host,
        pid=h.get("pid"),
        error=str((f or {}).get("error") or "").splitlines()[0] if (f or {}).get("error") else "",
        inputs=[p for i in h.get("inputs") or [] if (p := parse(i, directory))],
        outputs=outputs,
        removed=[p[0] for r in h.get("removed") or [] if (p := parse(r, directory))],
    )


class Index:
    def __init__(
        self,
        records: Iterable[tuple[Path, Record]],
        root: str | Path = ".",
        stat: Callable[[str], Stamp | None] = current,
        here: str | None = None,
    ):
        self.root = Path(root)
        self.stat = stat
        here = process.this_host() if here is None else here
        self.jobs = sorted(
            (_job(p, r, self.root, here) for p, r in records), key=lambda j: (j.order, j.name)
        )
        self.cycles: list[list[Job]] = []
        self._settled: set[Job] = set()
        self._now: dict[str, Stamp | None] = {}
        self._writers: dict[str, list[Job]] = {}
        for job in self.jobs:
            for path in job.outputs:
                self._writers.setdefault(path, []).append(job)
        self.files: dict[str, File] = {}
        for job in self.jobs:
            for path in [*(p for p, _ in job.inputs), *job.outputs, *job.removed]:
                if path not in self.files:
                    self.files[path] = self._file(path)
            for path, _ in job.inputs:
                self.files[path].readers.append(job)
        for job in self.jobs:
            if job.finished and job.outputs:
                job.kept = any(self.now(p) is not None for p in job.outputs)
            self._link(job)
        for job in self.jobs:
            self._stale(job, [])

    def now(self, path: str) -> Stamp | None:
        if path not in self._now:
            self._now[path] = self.stat(path)
        return self._now[path]

    def _file(self, path: str) -> File:
        now = self.now(path)
        writers = self._writers.get(path, [])
        claims = [w for w in writers if w.status in (RUNNING, UNKNOWN) and w.outputs[path] is None]
        stamped = [w for w in writers if w.outputs[path] is not None]
        removers = [j for j in self.jobs if path in j.removed]
        if claims:
            return File(path, CLAIMED, claims[-1])
        if now is not None:
            matches = [w for w in stamped if w.outputs[path].same(now)]  # type: ignore[union-attr]
            if matches:
                return File(path, PRODUCED, matches[-1])
            return File(path, MODIFIED if stamped else EXTERNAL, stamped[-1] if stamped else None)
        return File(
            path, MISSING, stamped[-1] if stamped else None, [], removers[-1] if removers else None
        )

    def _link(self, job: Job) -> None:
        """Its parents (the writers of the versions it read), and its inputs changed since."""
        for path, read in job.inputs:
            writers = [w for w in self._writers.get(path, []) if w is not job]
            parent = next(
                (w for w in reversed(writers) if read and read.same(w.outputs[path])), None
            )
            if parent is None and job.start:
                parent = next((w for w in reversed(writers) if w.end and w.end <= job.start), None)
            if parent is None:
                job.unwritten.append(path)
            else:
                job.read_from[path] = parent
                if parent not in job.parents:
                    job.parents.append(parent)
                    parent.children.append(job)
            now, file = self.now(path), self.files[path]
            if read is None or now is None or read.same(now):
                continue
            if file.state == PRODUCED and file.producer is not None:
                job.problems.append(
                    f"{self.show(path)} rewritten since read ({file.producer.name})"
                )
            elif file.state == CLAIMED and file.producer is not None:
                job.problems.append(f"{self.show(path)} being rewritten ({file.producer.name})")
            else:
                job.problems.append(f"{self.show(path)} modified since read")

    def _stale(self, job: Job, visiting: list[Job]) -> str | None:
        """Why the job is stale, or None: its own inputs first, then its parents'."""
        if job in self._settled:
            return job.stale
        if job in visiting:
            self.cycles.append(visiting[visiting.index(job) :])
            return None
        if job.problems:
            job.stale = job.problems[0]
        for parent in job.parents:
            if job.stale:
                break
            if parent.status == FAILED:
                job.stale = f"upstream failed: {parent.name}"
            elif parent.status in (DEAD, RUNNING, UNKNOWN):
                job.stale = f"upstream {parent.status}: {parent.name}"
            elif self._stale(parent, [*visiting, job]):
                job.stale = f"upstream stale: {parent.name}"
        self._settled.add(job)
        return job.stale

    def show(self, path: str) -> str:
        """A path for display: from the root, unless that climbs more than two levels: absolute."""
        relative = os.path.relpath(path, self.root.absolute())
        climbs = relative.split(os.sep).count(os.pardir)
        return path if climbs > 2 else relative

    def job(self, target: str) -> Job | None:
        """The job of a record path, given from the current directory."""
        record = os.path.abspath(target)
        return next((j for j in self.jobs if str(j.record.absolute()) == record), None)
