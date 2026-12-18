"""`status` and `graph` as text. Numbered files (image series) are shown as one template."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from . import lanes
from .index import (
    DEAD,
    EXTERNAL,
    FAILED,
    MISSING,
    MODIFIED,
    OK,
    RUNNING,
    UNKNOWN,
    File,
    Index,
    Job,
)

Style = Callable[[str, str], str]

_NUMBER = re.compile(r"(\d+)(?!.*\d)")  # the last run of digits in a name
_SHOWN = 3  # series named in a summary line, the rest counted


def plain(text: str, role: str) -> str:
    return text


def series(paths: Iterable[str]) -> list[tuple[str, int]]:
    """(name, count): numbered files in one directory as a template (`x_#####.cbf`), in order."""
    groups: dict[str, list[str]] = {}
    for path in paths:
        directory, base = os.path.split(path)
        stem, extension = os.path.splitext(base)
        key = _NUMBER.sub(lambda m: "#" * len(m.group(1)), stem) + extension
        groups.setdefault(os.path.join(directory, key), []).append(path)
    return [(key if len(group) > 1 else group[0], len(group)) for key, group in groups.items()]


def _series_text(paths: list[str]) -> str:
    named = [f"{n} ({c} files)" if c > 1 else n for n, c in series(sorted(paths))]
    more = f", and {len(named) - _SHOWN} more" if len(named) > _SHOWN else ""
    return ", ".join(named[:_SHOWN]) + more


def when(t: datetime | None, now: datetime) -> str:
    if t is None:
        return "?"
    local, today = t.astimezone(), now.astimezone()
    return local.strftime("%H:%M" if local.date() == today.date() else "%Y-%m-%d %H:%M")


def ago(t: datetime | None, now: datetime) -> str:
    if t is None:
        return "?"
    s = max(0, int((now - t).total_seconds()))
    if s < 60:
        return f"{s} s ago"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return f"{s // 86400} d ago"


def state(job: Job) -> tuple[str, str]:
    """(word, style role) for a job."""
    if job.status == OK:
        return ("stale", "warning") if job.stale else ("ok", "ok")
    if job.status == FAILED:
        return "failed", "error"
    if job.status == RUNNING:
        return "running", "live"
    if job.status == UNKNOWN:
        return "no end", "warning"
    return "dead", "warning"


def _counts(index: Index) -> str:
    words: dict[str, int] = {}
    for job in index.jobs:
        word = {OK: "ok", FAILED: "failed", RUNNING: "running", DEAD: "dead"}.get(
            job.status, "no end"
        )
        words[word] = words.get(word, 0) + 1
    n = len(index.jobs)
    body = ", ".join(f"{c} {w}" for w, c in words.items())
    return f"{n} job{'s' if n != 1 else ''}" + (f": {body}" if body else "")


def status(
    index: Index, style: Style = plain, now: datetime | None = None, every: bool = False
) -> list[str]:
    """What needs attention; of each kind, the first `LISTED` rows unless `every`."""
    now = now or datetime.now(UTC)
    rows: list[tuple[str, str, str, str]] = []  # (label, role, subject, detail)
    for job in index.jobs:
        if job.status == RUNNING:
            rows.append(
                (
                    "running",
                    "live",
                    job.name,
                    f"pid {job.pid}, started {ago(job.start, now)},"
                    f" last activity {ago(job.last_activity(), now)}",
                )
            )
        elif job.status == DEAD:
            rows.append(
                (
                    "dead",
                    "warning",
                    job.name,
                    f"started {when(job.start, now)}, no end (pid {job.pid} gone)",
                )
            )
        elif job.status == UNKNOWN:
            on = f" on {job.host}" if job.host else ""
            rows.append(
                (
                    "no end",
                    "warning",
                    job.name,
                    f"started {when(job.start, now)}{on}, not checked from here",
                )
            )
    for job in index.jobs:
        if job.status == FAILED:
            rows.append(
                (
                    "failed",
                    "error",
                    job.name,
                    f"{_clip(job.error or 'failed')} ({when(job.end, now)})",
                )
            )
    for job in index.jobs:
        if job.status == OK and job.stale:
            rows.append(("stale", "warning", job.name, job.stale))
    files = sorted(index.files.values(), key=lambda f: f.path)
    modified = [f for f in files if f.state == MODIFIED and f.producer]
    missing = [f for f in files if f.state == MISSING and f.producer and f.producer.kept]
    for label, group in [("modified", modified), ("missing", missing)]:
        for directory, members in _by_directory(index, group):
            names = [os.path.basename(f.path) for f in members]
            jobs = list(dict.fromkeys(f.producer for f in members if f.producer))
            detail = f"{len(names)} file{'s' if len(names) != 1 else ''}: {_series_text(names)}"
            detail += f" (written by {_jobs_text(jobs)}"
            if label == "modified":
                detail += ", changed since"
            removers = {f.removed_by for f in members}
            if label == "missing" and len(removers) == 1 and (remover := removers.pop()):
                detail += f", removed by {remover.name}"
            rows.append((label, "warning", directory, detail + ")"))
    lines = [f"{index.root.absolute()}: {_counts(index)}"]
    if not every:
        rows = _capped(rows)
    width = min(max((len(r[2]) for r in rows), default=0), 48)
    for label, role, subject, detail in rows:
        lines.append(f"{style(f'{label:<9}', role)} {subject:<{width}}  {detail}".rstrip())
    not_kept = [f for f in files if f.state == MISSING and f.producer and not f.producer.kept]
    if not_kept:
        n = len({f.producer for f in not_kept})
        lines.append(
            style(
                f"{'not kept':<9} {len(not_kept)} outputs of {n} job{'s' if n != 1 else ''}"
                " (only the records are here)",
                "dim",
            )
        )
    external = [f for f in files if f.producer is None and f.state in (EXTERNAL, MISSING)]
    if external:
        absent = [f for f in external if f.state == MISSING]
        counts = f"{len(external)} file{'s' if len(external) != 1 else ''}"
        if absent:
            counts += f", {len(absent)} missing"
        shown = _series_text([index.show(f.path) for f in external])
        lines.append(style(f"{'external':<9} {counts}: {shown}", "dim"))
    for cycle in index.cycles:
        lines.append(style(f"{'cycle':<9} {' → '.join(j.name for j in cycle)}", "warning"))
    return lines


LISTED = 10


def _capped(rows: list[tuple[str, str, str, str]]) -> list[tuple[str, str, str, str]]:
    kept: list[tuple[str, str, str, str]] = []
    for label in dict.fromkeys(r[0] for r in rows):
        same = [r for r in rows if r[0] == label]
        kept += same[:LISTED]
        if len(same) > LISTED:
            kept.append(("", "dim", f"… {len(same) - LISTED} more {label} (--all)", ""))
    return kept


def _by_directory(index: Index, files: list[File]) -> list[tuple[str, list[File]]]:
    groups: dict[str, list[File]] = {}
    for f in files:
        directory = os.path.dirname(index.show(f.path))
        groups.setdefault(directory + os.sep if directory else "./", []).append(f)
    return list(groups.items())


def _jobs_text(jobs: list[Job]) -> str:
    if len(jobs) == 1:
        return jobs[0].name
    return f"{len(jobs)} jobs"


def _clip(text: str, n: int = 100) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def chains(jobs: list[Job], keep: set[Job]) -> list[list[Job]]:
    """The kept jobs in runs, each job after its parent when it is the parent's only kept reader,
    the parent its only kept input's writer, and both in one directory; in depth-first order, a
    run by its first job."""

    def parents(j: Job) -> list[Job]:
        return [p for p in j.parents if p in keep]

    runs: dict[Job, list[Job]] = {}
    head: dict[Job, Job] = {}
    for job in lanes.order([j for j in jobs if j in keep], parents):
        above = parents(job)
        parent = above[0] if len(above) == 1 else None
        readers = [c for c in parent.children if c in keep] if parent else []
        joins = (
            parent is not None
            and readers == [job]
            and os.path.dirname(parent.name) == os.path.dirname(job.name)
        )
        h = head[parent] if joins else job  # type: ignore[index]
        runs.setdefault(h, []).append(job)
        head[job] = h
    return list(runs.values())


def _closure(seeds: set[Job], step) -> set[Job]:
    found, todo = set(seeds), list(seeds)
    while todo:
        for j in step(todo.pop()):
            if j not in found:
                found.add(j)
                todo.append(j)
    return found


def select(index: Index, to: str | None = None, start: str | None = None) -> set[Job]:
    """The jobs drawn: those `to` depends on (a file's writer or a record's job, and upstream),
    those depending on `start` (a file's readers or a record's job, and downstream), both, or
    all. Paths from the current directory."""
    keep = set(index.jobs)
    if to is not None:
        job = index.job(to)
        if job is None:
            f = index.files.get(os.path.abspath(to))
            if f is None or f.producer is None:
                raise LookupError(f"{to}: no job here wrote it")
            job = f.producer
        keep &= _closure({job}, lambda j: j.parents)
    if start is not None:
        job = index.job(start)
        if job is not None:
            seeds = {job}
        else:
            f = index.files.get(os.path.abspath(start))
            if f is None or not f.readers:
                raise LookupError(f"{start}: no job here read it")
            seeds = set(f.readers)
        keep &= _closure(seeds, lambda j: j.children)
    return keep


def _run_state(run: list[Job]) -> tuple[str, str]:
    """The run's state: ok, or its first job needing attention."""
    for job in run:
        word, role = state(job)
        if word == "ok":
            continue
        if word == "stale":
            return f"stale at {job.step}: {job.stale}", role
        return f"{word} at {job.step}", role
    return "ok", "ok"


def _run_label(run: list[Job], beside: dict[Job, list[str]]) -> tuple[str, str]:
    """(directory, steps): each step named by its command, with the files beside it that it alone
    read and no job drawn wrote."""
    directory = os.path.dirname(run[0].name)
    steps = []
    for j in run:
        step = j.step
        if beside.get(j):
            step += f" [{_series_text(sorted(set(beside[j])))}]"
        steps.append(step)
    return directory or ".", " → ".join(steps)


FILES = "○"  # a node for files no job drawn wrote: images, or another directory's outputs


def graph(
    index: Index, style: Style = plain, to: str | None = None, start: str | None = None
) -> list[str]:
    """The project at a glance, or the part of it `select` keeps: each run of jobs a row, joined
    by lanes to the runs whose outputs it read, and to a row for each other directory of files
    no job drawn wrote (images, or outputs of jobs elsewhere); such files in a job's own
    directory are named after its step. Parts that share no file follow one another, each
    whole."""
    keep = select(index, to, start)
    runs = {run[0]: run for run in chains(index.jobs, keep)}
    head = {job: h for h, run in runs.items() for job in run}
    # each input no job drawn wrote, and the runs reading it
    unwritten: dict[str, list[Job]] = {}
    for h, run in runs.items():
        for job in run:
            for path, _ in job.inputs:
                if job.read_from.get(path) not in keep and h not in unwritten.setdefault(path, []):
                    unwritten[path].append(h)
    files: dict[str, list[str]] = {}  # a directory → the names read from it
    beside: dict[Job, list[str]] = {}  # a job → those beside it, read by its run alone
    nodes: list[Job | str] = []
    parents: dict[Job | str, list[Job | str]] = {}
    for h, run in runs.items():
        found: list[Job | str] = []
        for job in run:
            for path, _ in job.inputs:
                writer = job.read_from.get(path)
                if writer is not None and writer in keep:
                    if head[writer] is not h:
                        found.append(head[writer])
                    continue
                directory = os.path.dirname(index.show(path)) or "."
                alone = unwritten[path] == [h]
                if alone and directory == (os.path.dirname(job.name) or "."):
                    beside.setdefault(job, []).append(os.path.basename(path))
                    continue
                if directory not in files:
                    files[directory] = []
                    nodes.append(directory)
                    parents[directory] = []
                files[directory].append(os.path.basename(path))
                found.append(directory)
        parents[h] = list(dict.fromkeys(found))
        nodes.append(h)
    # one drawing, part after part: a part's first row never seems to hang from the last one's
    ordered = [n for part in lanes.parts(nodes, parents.__getitem__) for n in part]
    rows = lanes.draw(
        ordered, parents.__getitem__, lambda n: FILES if isinstance(n, str) else lanes.NODE
    )
    labels = {
        n: (n, _series_text(sorted(set(files[n]))))
        if isinstance(n, str)
        else _run_label(runs[n], beside)
        for _, n in rows
    }
    width = max((len(text) for text, _ in rows), default=0)
    where = max((len(labels[n][0]) for _, n in rows), default=0)
    lines: list[str] = []
    for text, n in rows:
        directory, what = labels[n]
        if isinstance(n, str):
            lines.append(style(f"{text.ljust(width)}  {directory.ljust(where)}  {what}", "dim"))
            continue
        word, role = _run_state(runs[n])
        lines.append(
            f"{style(text.ljust(width), 'dim')}  {style(directory.ljust(where), 'command')}"
            f"  {what}  {style(word, role)}"
        )
    return lines
