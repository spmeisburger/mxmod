"""The controller: one job.

It starts the job runner, sends it the job, and gets back a report: the backend command line, the
parameters with their sources and the planned outputs. Then it checks the outputs (overwrite
warning, --no-clobber, prefix mismatch), writes the record's HEADER, says go, and follows the job:
the runner's events (results, milestones, progress; folded into the record, a line per step's
start and end), its output (captured: the log's text, kept only as the failure tail; with --echo,
passed on as it is). At the end it syncs the outputs, writes the FOOTER (the summary, resources,
warnings and any error), and prints the digest on stdout. With --dry-run it describes the job and
says abort.
"""

from __future__ import annotations

import dataclasses
import os
import resource
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from mxmod_control import digest, machine, outputs, schema, sidecar
from mxmod_control.console import Console
from mxmod_control.frontend import FrontEnd
from mxmod_control.protocol import (
    Abort,
    Action,
    BackendWarning,
    Channel,
    ChannelClosed,
    Done,
    Event,
    Experiments,
    Go,
    Job,
    Milestone,
    ProgramEvent,
    Progress,
    ProtocolError,
    Report,
    Result,
    Shown,
    Status,
    pair,
)
from mxmod_control.style import plot_colour, styler


class JobError(Exception):
    """Refused before the backend ran: printed as `NAME: error: …`, exit status 2."""


def _say(console: Console, kind: str, text: str) -> None:
    """The front end's message: `NAME: kind: text`; later lines of a multi-line one carry their own
    indent."""
    console.write(f"{console.name}: {kind}: {text}\n")


def describe(job: Job, report: Report, sidecar_path: str, stale: Sequence[str] = ()) -> str:
    """The --dry-run description: command line, parameters with sources, inputs, outputs."""
    lines = ["backend command line:", "  " + shlex.join(report.programs[0].argv)]
    lines += ["  then: " + shlex.join(p.argv) for p in report.programs[1:]]
    lines.append("inputs:")
    lines += [f"  {f}" for f in job.reads] or ["  none"]
    lines.append("parameters:")
    width = max((len(p.key) + len(p.value) for p in report.params), default=0) + 3
    lines += [
        f"  {(p.key + ' = ' + p.value).ljust(width)}  [{p.source}]" for p in report.params
    ] or ["  none"]
    lines.append("outputs:")
    lines += [f"  {o}" for o in [*report.outputs, sidecar_path]]
    if stale:
        lines.append("removes (the same stem's, stale):")
        lines += [f"  {f}" for f in stale]
    return "\n".join(lines) + "\n"


TRACEBACK_LINES = 6


# record: the FOOTER
def _failure(console: Console, record: dict, backend: str, sidecar_path: str) -> None:
    """With the backend's output hidden: the reason (the error, the end of a traceback, a hint for
    a known failure); the last lines of its output only when no reason was found."""
    tb = record.get("traceback")
    if tb:
        _say(console, "traceback", f"its end below; all of it in {sidecar_path}")
        for text in tb.rstrip().splitlines()[-TRACEBACK_LINES:]:
            console.message(console.tag, text)
    elif record.get("error", "").startswith(f"{backend} exited") and console.tail:
        _say(console, "output", f"the last lines of {backend}'s")
        for text in console.tail:
            console.message(console.tag, text)
    if record.get("hint"):
        _say(console, "hint", record["hint"])


def _event(
    event: Event, summary, backend_warnings, console: Console, echo: bool, tracker=None
) -> None:
    """Fold a runner event into the record: results into the summary (an early one, sent before
    its step ends, kept like the rest: the record's lines are written as sections end), each
    result's keys credited to the program that produced it; milestones printed, progress to the
    status line, the backend's warnings kept; each program followed as it starts and ends."""
    if isinstance(event, Result):
        taken, artifacts = summary.fill(event.data, event.program, event.early)
        entry = tracker.entry(event.program) if tracker is not None else None  # the step's BODY
        if entry is not None:
            entry.setdefault("results", [])
            entry["results"] += [k for k in taken if k not in entry["results"]]
            for section, values in artifacts.items():  # the backend's own: the step's
                entry.setdefault("artifacts", {}).setdefault(section, {}).update(values)
    elif isinstance(event, Experiments):
        if tracker is not None:  # image paths from the job's directory to the record's
            tracker.record.footer["experiments"] = [
                {
                    **e,
                    "images": sidecar.relative(e["images"], tracker.cwd, tracker.sidecar_dir)
                    if e.get("images") and "://" not in e["images"]
                    else e.get("images"),
                }
                for e in event.items
            ]
    elif isinstance(event, Milestone):
        if not echo:
            console.milestone(event.text, event.header, event.table)
    elif isinstance(event, Progress):
        console.progress = event.text
    elif isinstance(event, Status):
        console.latest = event.text
    elif isinstance(event, BackendWarning):
        backend_warnings.append({"from": console.backend, "text": event.text})
        if tracker is not None:
            tracker.warnings += 1
    elif isinstance(event, Action) and tracker is not None:  # the front end's file actions
        rel = lambda f: sidecar.relative(f, tracker.cwd, tracker.sidecar_dir)
        action = {"action": event.action, "paths": [rel(f) for f in event.paths]}
        if event.into is not None:
            action["into"] = rel(event.into)
        if event.how is not None:
            action["how"] = event.how
        entry = tracker.entry(event.program) if event.program else None
        (
            entry.setdefault("actions", [])
            if entry is not None
            else tracker.record.footer["actions"]
        ).append(action)
    elif isinstance(event, ProgramEvent) and tracker is not None:
        if event.phase == "start":
            tracker.start(event.program)
        elif (
            tracker.current is not None
            and tracker.record.plan[tracker.current]["backend"] == event.program
        ):
            if event.patches:  # in effect during the step
                tracker.record.steps[tracker.current]["patches"] = [
                    dataclasses.asdict(u) for u in event.patches
                ]
            tracker.end(event.exit_code if event.exit_code is not None else 0, wall=event.wall)


def _resources(wall: float) -> dict:
    """Wall time; CPU time and peak memory of the runner and the processes it waited for."""
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    scale = 1 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, KiB on Linux
    return {
        "wall": round(wall, 2),
        "cpu_user": round(usage.ru_utime, 2),
        "cpu_system": round(usage.ru_stime, 2),
        "max_rss": usage.ru_maxrss * scale,
    }


def _error(rc, done: Done | None, tail, interrupted, missing, sync_errors, backend) -> str:
    """Why the job failed, for the record."""
    if interrupted:
        return "interrupted"
    if done and done.error:
        return done.error
    if rc < 0:
        try:
            name = signal.Signals(-rc).name
        except ValueError:
            name = f"signal {-rc}"
        hint = " (often the out-of-memory killer)" if -rc == signal.SIGKILL else ""
        return f"killed by {name}{hint}"
    if rc != 0:
        for text in reversed(tail):
            if text.startswith("Sorry") or text.split(":")[0].endswith(("Error", "Exception")):
                return text.strip()
        return f"{backend} exited {rc}"
    if missing:
        return f"didn't write {', '.join(missing)}"
    return "couldn't sync outputs: " + "; ".join(sync_errors)


def run(
    job: Job,
    cwd: Path,
    front: FrontEnd,
    *,
    dry_run: bool = False,
    no_clobber: bool = False,
    err: TextIO | None = None,
    out: TextIO | None = None,
) -> int:
    err = err or sys.stderr
    out = out or sys.stdout
    outdir = job.options.outdir

    if outputs.shadow_directory(cwd):
        raise JobError(
            f"{front.name} can't run in a Snakemake shadow directory (relative image paths would break); drop shadow: from the rule"
        )
    if outdir and not (cwd / outdir).is_dir():
        raise JobError(
            f"--outdir {outdir}: no such directory ({front.name} doesn't create directories)"
        )
    sidecar_dir = cwd / outdir if outdir else cwd

    echo = job.options.echo
    ours, theirs = pair()
    channel = Channel(ours)
    try:
        # in its own process group, with the backend's workers and subprocesses: the terminal's
        # Ctrl-C reaches the controller only, which passes it on (_Interrupts), and can end the group
        process = subprocess.Popen(
            [*front.runner, "--fd", str(theirs.fileno())],
            cwd=cwd,
            pass_fds=(theirs.fileno(),),
            stdout=subprocess.PIPE,  # with --echo too: passed on as it is (Console)
            stderr=subprocess.PIPE,
            process_group=0,
        )
    finally:
        theirs.close()
    console = Console(
        err,
        job.command,
        status=False if echo else None,
        echo=out if echo else None,
        name=front.name,
    )
    console.capture(process.stdout, process.stderr)
    try:
        return _supervise(
            job, cwd, front, channel, process, sidecar_dir, dry_run, no_clobber, out, console, echo
        )
    finally:
        channel.close()
        if process.poll() is None:
            process.wait()
        console.join()
        console.stop()


def _supervise(
    job: Job,
    cwd,
    front: FrontEnd,
    channel: Channel,
    process,
    sidecar_dir,
    dry_run,
    no_clobber,
    out,
    err: Console,
    echo,
) -> int:
    options = job.options
    warnings: list[dict] = []  # {"from": the front end or the backend, "text": …}

    def warn(text: str) -> None:
        warnings.append({"from": front.name, "text": text})
        _say(err, "warning", text)

    try:
        channel.send(job)
    except ChannelClosed:
        pass
    try:
        report = channel.recv()
    except ProtocolError as e:
        channel.close()
        process.wait()
        raise JobError(f"the job runner's report is malformed: {e}") from None
    if not isinstance(report, Report):
        process.wait()
        raise JobError(f"the job runner stopped before reporting (exit {process.returncode})")
    if report.errors:
        process.wait()
        raise JobError("\n".join(report.errors))
    if not report.programs:
        channel.send(Abort())
        process.wait()
        raise JobError("the job runner's report names no program to run")
    plans = report.programs  # every program the job runs, in order (a fused command's several)
    backend = plans[report.main].backend  # the command's own program
    err.backend = backend
    sidecar_path = outputs.place(front.record_name(job.command), options.prefix, options.outdir)
    planned = [*report.outputs, sidecar_path]
    # the front end owns a stem: the same stem's files this job won't write are stale
    stale = outputs.stale_siblings(report.outputs, cwd, front.stem_files)
    own = {os.path.normpath(f) for f in job.reads} & {os.path.normpath(f) for f in stale}
    if own:
        channel.send(Abort())
        process.wait()
        raise JobError(
            f"{', '.join(sorted(own))}: an input of this job, and stale for the stem it writes; give the outputs another --prefix"
        )

    if dry_run:
        for warning in report.warnings:
            _say(err, "warning", warning)
        for note in report.notes:
            _say(err, "note", note)
        out.write(describe(job, report, sidecar_path, stale))
        channel.send(Abort())
        process.wait()
        return 0

    # and files the backend writes under a fixed name and the front end moves: overwritten too
    present = outputs.existing([*planned, *report.transient], cwd)
    if (present or stale) and no_clobber:
        channel.send(Abort())
        process.wait()
        found = [*present, *stale]
        raise JobError(
            f"--no-clobber: {', '.join(found)} already exist{'s' if len(found) == 1 else ''}"
        )

    # the HEADER: what the front end was asked and planned
    header = {
        "format": sidecar.FORMAT,  # the layout, control's
        "front_end": front.name,
        "front_end_format": front.results_format,  # what the front end puts in
        "command": job.command,
        "command_line": job.command_line or [front.name, job.command],
        "backend": backend,
        "argv": plans[report.main].argv,
        # each step as planned: its program, command line, arguments, files; its ▸ line
        "plan": [
            {
                "backend": p.backend,
                "argv": p.argv,
                "shown": p.shown,
                "set_by_front_end": p.set_by_front_end,
                "inputs": [sidecar.relative(f, cwd, sidecar_dir) for f in p.inputs],
                "outputs": [sidecar.relative(f, cwd, sidecar_dir) for f in p.outputs],
                "args": [dataclasses.asdict(a) for a in p.args],  # every argument, whose
            }
            for p in plans
        ],
        "params": [dataclasses.asdict(p) for p in report.params],
        "param_files": [sidecar.file_info(f, cwd, sidecar_dir) for f in job.param_files],
        "inputs": [
            sidecar.file_info(f, cwd, sidecar_dir) for f in report.inputs if (cwd / f).is_file()
        ],
        "outputs": [sidecar.relative(o, cwd, sidecar_dir) for o in report.outputs],  # planned
        "overwritten": [sidecar.file_info(f, cwd, sidecar_dir) for f in present],
        "removed": [sidecar.file_info(f, cwd, sidecar_dir) for f in stale],
        "patches": report.patches,
        "environment": {k: os.environ[k] for k in front.environment if k in os.environ},
        # where the backend ran, from the record's directory
        "cwd": sidecar.relative(".", cwd, sidecar_dir),
        "versions": report.versions,
        "machine": machine.detect(),
        "pid": process.pid,
        "start": sidecar.now(),
    }
    # the FOOTER, gathered while the job runs, written at its end: the data sets the results are
    # listed by (from the backend, with each program's results; else at the end), the results, the
    # front end's file actions after the steps
    record = sidecar.Record(header, footer={"experiments": [], "summary": {}, "actions": []})
    # the job's first lines, then what the front end has to say about it
    style = styler(out)
    out.write(
        "\n".join([digest.banner(record, style), *digest.job_lines(record, sidecar_path, style)])
        + "\n"
    )
    out.flush()
    for warning in report.warnings:
        warn(warning)
    for note in report.notes:
        _say(err, "note", note)
    if prefix_warning := outputs.prefix_warning(job.reads, options.prefix, front.data_outputs):
        warn(prefix_warning)
    if present:
        warn(f"overwriting {', '.join(present)}")
    if stale:
        warn(f"removing stale {', '.join(stale)} (the outputs' stem)")

    writer = sidecar.Writer(cwd / sidecar_path)  # the record's lines, appended
    before = outputs.stamps(report.outputs, cwd)  # what this job writes, it changes
    writer.start(record)  # the HEADER
    for f in stale:  # recorded (removed) first, then gone before the backend starts
        (cwd / f).unlink(missing_ok=True)

    started = time.monotonic()
    summary = schema.Results(job.command, front.schema)  # the command's results, filled strictly
    footer = record.footer
    assert footer is not None
    footer["summary"] = summary.summary
    backend_warnings: list[dict] = []
    tracker = _Programs(record, err, out, style, cwd, sidecar_dir, writer)
    done: Done | None = None
    interrupts = _Interrupts(process)  # until the end record is written
    try:
        channel.send(Go())
        while True:
            try:
                message = channel.recv()
            # the runner and the controller disagree: the job fails, said
            except ProtocolError as e:
                done = Done(error=f"the job runner sent a malformed message: {e}")
                channel.close()
                break
            if message is None:
                break
            if isinstance(message, Done):
                done = message
                break
            if isinstance(message, Event):
                _event(message, summary, backend_warnings, err, echo, tracker)
            if isinstance(message, ProgramEvent) and message.phase == "start":
                try:
                    channel.send(Shown())  # the runner starts the program once its ▸ line is out
                except ChannelClosed:
                    pass
        rc = interrupts.wait()
        interrupted = interrupts.count > 0
        wall = time.monotonic() - started
        err.join()
        # a program the runner didn't end (killed, or stopped): ended here, timed here
        if tracker.current is not None:
            tracker.end(rc, interrupted)
        err.stop()
        if interrupted:
            _say(err, "error", "interrupted")
        for text in done.warnings if done else []:
            warn(text)

        # an output left from an earlier run, unchanged, wasn't written by this job
        missing = outputs.unwritten(before, cwd)

        done_outputs = [o for o in report.outputs if o not in missing]
        sync_errors = outputs.sync(done_outputs, cwd)
        written = [sidecar.file_info(o, cwd, sidecar_dir) for o in done_outputs]

        fired = done.patches if done else []
        ok = rc == 0 and not missing and not sync_errors
        if not footer["experiments"] and front.experiments_at_end:  # no program sent them
            footer["experiments"] = front.experiments_at_end(done_outputs, job, cwd, sidecar_dir)
        footer.update(
            status="ok" if ok else "failed",
            outputs=written,
            end=sidecar.now(),
            exit_code=rc,
            resources=_resources(wall)
            | ({"results": done.results_wall} if done and done.results_wall is not None else {}),
            warnings=warnings + backend_warnings,
        )
        failed_program = tracker.failed or backend
        if not ok:
            footer["error"] = _error(
                rc,
                done,
                [*err.tail, *err.err_tail],
                interrupted,
                missing,
                sync_errors,
                failed_program,
            )
            if done and done.traceback:
                footer["traceback"] = done.traceback
            if done and done.hint:
                footer["hint"] = done.hint
        if done and done.summary_error:
            footer["summary_error"] = done.summary_error
        if summary.errors:  # a backend sent a result outside the command's schema: a bug
            footer["results_errors"] = summary.errors
            if os.environ.get("MXMOD_STRICT_RESULTS"):  # the tests
                raise AssertionError("; ".join(summary.errors))
        writer.end(record)  # the FOOTER, whatever the exit status
        # the job's, after its last program
        box = digest.job_summary(record, front, style, plot_colour(out))
        if box:
            out.write("\n".join(box) + "\n")
            out.flush()

        # the log of the program that failed (a fused command's later one has its own), else the job's first
        failed_plan = next((p for p in plans if p.backend == tracker.failed), None)
        logs = [o for o in (failed_plan.outputs if failed_plan else []) if o.endswith(".log")]
        log = logs[0] if logs else next((o for o in report.outputs if o.endswith(".log")), None)
        see = f"; see {log}" if log and (cwd / log).exists() else ""
        if ok:
            out.write("\n".join(digest.end_lines(record, sidecar_path, style)) + "\n")
            out.flush()
            return 0
        if not echo and rc != 0 and "print_help" not in fired:
            _failure(err, footer, failed_program, sidecar_path)
        if rc != 0:
            if "print_help" not in fired:
                reason = footer.get("error", "")
                reason = (
                    ""
                    if reason.startswith(f"{failed_program} exited") or reason == "interrupted"
                    else f": {reason.rstrip('.')}"
                )
                _say(err, "error", f"{failed_program} failed (exit {rc}){reason}{see}")
            # 130: as a shell reports Ctrl-C, however the runner ended
            return 130 if interrupted else rc
        if missing:
            _say(
                err,
                "error",
                f"{failed_program} exited 0 but didn't write {', '.join(missing)}{see}",
            )
        if sync_errors:
            _say(err, "error", "couldn't sync outputs to storage: " + "; ".join(sync_errors))
        return 1
    finally:
        interrupts.close()


class _Programs:
    """Follows a job's programs as they start and end: each starts with its ▸ line and a fresh
    status line; ends with a fixed status line (✓, !, ✗), its exit code and time recorded (the
    job's one summary box follows its last program). The runner starts and ends each; one it
    didn't end (killed) is ended at the end of the job."""

    def __init__(
        self,
        record,
        console: Console,
        out,
        style,
        cwd: Path,
        sidecar_dir: Path,
        writer: sidecar.Writer | None = None,
    ):
        self.record, self.console, self.out, self.style = record, console, out, style
        self.cwd, self.sidecar_dir = cwd, sidecar_dir
        self.current: int | None = None
        self.next = 0  # the next program to start
        self.began = 0.0
        self.failed: str | None = None
        self.warnings = 0
        self.writer = writer  # each step's BODY lines, at its start and end

    def entry(self, program: str) -> dict | None:
        """The BODY of the step running (or, else, of the first step of that program)."""
        plan, steps = self.record.plan, self.record.steps
        if self.current is not None and plan[self.current]["backend"] == program:
            return steps[self.current]
        return next((steps[i] for i, p in enumerate(plan) if p["backend"] == program), None)

    def start(self, program: str) -> None:
        """The next program of that name starts."""
        names = [p["backend"] for p in self.record.plan]
        i = next((k for k in range(self.next, len(names)) if names[k] == program), None)
        if i is None:
            return
        if self.current is not None:
            self.end(0)
        self.current, self.next, self.began, self.warnings = i, i + 1, time.monotonic(), 0
        self.record.steps[i]["start"] = sidecar.now()
        if self.writer is not None:
            self.writer.step(self.record, i, "start")
        c = self.console
        c.backend, c.latest, c.progress = program, "", ""
        self.out.write(digest.program_line(self.record, i, self.style) + "\n")
        self.out.flush()
        c.start_status()

    def end(self, exit_code: int, interrupted: bool = False, wall: float | None = None) -> None:
        if self.current is None:
            return
        i, self.current = self.current, None
        body = self.record.steps[i]
        wall = round(time.monotonic() - self.began, 2) if wall is None else wall
        body.update(exit_code=exit_code, wall=wall)
        if self.writer is not None:  # everything the step added, folded into its end line
            self.writer.step(self.record, i, "end")
        ok = exit_code == 0 and not interrupted
        if not ok:
            self.failed = self.record.plan[i]["backend"]
        n = self.warnings
        note = (f"{n} warning{'s' if n > 1 else ''}" if n else "") if ok else "failed"
        self.console.finish(("warnings" if n else "ok") if ok else "failed", wall, note)


GRACE = 10.0  # seconds an interrupted job has to stop before its processes are terminated
KILL_AFTER = 2.0  # then seconds before they're killed


class _Interrupts:
    """Ctrl-C while a job runs. The runner has its own process group (with the backend's workers
    and subprocesses), so the terminal's Ctrl-C reaches only the controller, which passes it on: the
    program stops as it would at a Ctrl-C (in-process: KeyboardInterrupt; a subprocess: SIGINT), the
    runner ends the job and the controller writes the end record (`failed`, `interrupted`). If the group hasn't gone within
    GRACE seconds, or at a second Ctrl-C, it's terminated (SIGTERM), then killed (SIGKILL). Either
    way the end record is written, and no process of the job is left (`wait`)."""

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.count = 0
        self.timers: list[threading.Timer] = []
        self.terminating = False

        self.previous = signal.signal(signal.SIGINT, self._interrupt)

    def close(self) -> None:
        for t in self.timers:
            t.cancel()
        signal.signal(signal.SIGINT, self.previous)

    def _interrupt(self, signum, frame) -> None:
        self.count += 1
        if self.count == 1:
            self._send(signal.SIGINT)
            self._after(GRACE, self.terminate)
        else:
            self.terminate()

    def terminate(self) -> None:
        if not self.terminating:
            self.terminating = True
            self._send(signal.SIGTERM)
            self._after(KILL_AFTER, self._send, signal.SIGKILL)

    def _after(self, seconds: float, fn, *args) -> None:
        t = threading.Timer(seconds, fn, args)
        t.daemon = True
        t.start()
        self.timers.append(t)

    def _send(self, sig: int) -> None:
        """To the runner's group, while the runner is unreaped (so its id is still the group's)."""
        if self.process.returncode is None:
            try:
                os.killpg(self.process.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass

    def wait(self) -> int:
        """The runner's exit status. When interrupted, any process left in its group (a worker that
        outlived it) is killed before the runner is reaped."""
        if self.count:
            try:
                os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOWAIT)
            except ChildProcessError:
                pass
            self._send(signal.SIGKILL)
        return self.process.wait()
