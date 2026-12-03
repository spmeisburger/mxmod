"""The job runner's executor: what every backend's job does, written once.

In order: the report (the backend checks its version and plans the job), then go or abort. On go,
the backend's preparation (e.g. runtime patches), then each step of the plan in turn, each between its
own `program` start and end events: the step runs, then its results are computed and sent (before
its end, so its summary prints with it). A step that fails ends the job. Then the backend's last
word (patches that took effect, the front end's warnings), and done.

A backend is a small interface (Backend): it plans, runs a step, computes a step's results.
Ctrl-C reaches the runner's whole process group (the controller forwards it): a
program run in-process gets KeyboardInterrupt, a subprocess SIGINT; either way the step ends 130,
`interrupted`, and the job ends as any failure does.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from mxmod_control.events import Events
from mxmod_control.plan import Plan, Step
from mxmod_control.protocol import (
    Channel,
    ChannelClosed,
    Done,
    Go,
    Job,
    PatchUse,
    ProgramEvent,
    ProtocolError,
    Report,
)


@dataclass
class Outcome:
    """How a step ended: its exit code, the reason for a failure where there's one to give, and an
    uncaught exception's traceback (in no log: kept in the record)."""

    rc: int
    error: str | None = None
    traceback: str | None = None
    patches: list[PatchUse] = field(default_factory=list)  # the patches in effect during the step


@dataclass
class Ending:
    """What the backend has to say once the steps are done."""

    patches: list[str] = field(default_factory=list)  # the patches that took effect
    warnings: list[str] = field(default_factory=list)  # the front end's


E = TypeVar("E", bound=Events)  # the backend's events object: Events, or its extension


class Backend(Protocol[E]):
    plan: Plan | None

    def prepare(self, job: Job) -> Report:
        """Check the version, plan the job (self.plan) and report; a report with errors refuses it."""
        ...

    def events(self, channel: Channel) -> E:
        """The object its steps send their events through (Events, or its own extension of it)."""
        ...

    def start(self, c: E) -> None:
        """After go, before the first step (e.g. applying runtime patches)."""
        ...

    def run_step(self, step: Step, c: E) -> Outcome: ...

    def results(self, step: Step, c: E, outcome: Outcome) -> None:
        """The step's results, sent as result events (c.result); never fails the job (c.guard)."""
        ...

    def finish(self, c: E, rc: int) -> Ending: ...

    def hint(self, text: str) -> str | None:
        """What a known failure usually means, from its error and traceback."""
        ...


def _shown(channel: Channel) -> None:
    """Wait for the controller to show the step's start (its ▸ line), so the step's output comes
    after it. A controller that has gone (or says anything else) doesn't hold the job up."""
    try:
        channel.recv()
    except (ProtocolError, OSError):
        pass


def execute(backend: Backend[Any], job: Job, channel: Channel) -> int:
    report = backend.prepare(job)
    try:
        channel.send(report)
    except ChannelClosed:
        return 1
    if report.errors:
        return 2
    reply = channel.recv()
    if reply is None:
        return 1  # the controller has gone
    if not isinstance(reply, Go):
        return 0
    plan = backend.plan
    assert plan is not None

    c = backend.events(channel)
    outcome = Outcome(0)
    results_wall = 0.0
    try:
        backend.start(c)
        for step in plan.steps:
            c.program = step.program
            c.send(ProgramEvent(phase="start", program=step.program))
            _shown(channel)
            began = time.monotonic()
            outcome = backend.run_step(step, c)
            wall = round(time.monotonic() - began, 2)  # its own time, without its results
            began = time.monotonic()
            backend.results(step, c, outcome)
            results_wall += time.monotonic() - began
            c.send(
                ProgramEvent(
                    phase="end",
                    program=step.program,
                    exit_code=outcome.rc,
                    wall=wall,
                    patches=outcome.patches,
                )
            )
            if outcome.rc != 0:
                break
    except KeyboardInterrupt:  # between steps, or in a backend's own code: as a step interrupted
        outcome = Outcome(130, "interrupted")
        c.send(ProgramEvent(phase="end", program=c.program, exit_code=130))
    c.program = ""  # what the backend does now is the job's, after its steps
    ending = backend.finish(c, outcome.rc)
    failed = outcome.rc != 0
    detail = f"{outcome.error or ''}\n{outcome.traceback or ''}"
    done = Done(
        patches=ending.patches,
        warnings=ending.warnings,
        results_wall=round(results_wall, 2),
        error=outcome.error if failed else None,
        traceback=outcome.traceback if failed else None,
        hint=backend.hint(detail) if failed and outcome.error else None,
        summary_error="; ".join(c.errors) or None,
    )
    try:
        channel.send(done)
    except ChannelClosed:
        pass
    return outcome.rc


def serve(channel: Channel, backends: dict[str, Callable[[], Backend[Any]]]) -> int:
    """A runner's whole life: receive the job, run it with the backend it names (each backend a
    factory, so only the one used is imported), refuse a malformed job or an unknown backend in a
    report. The exit status is the job's."""
    try:
        job = channel.recv()
    except ProtocolError as e:
        channel.send(Report(errors=[f"the job runner couldn't read the job: {e}"]))
        return 2
    if not isinstance(job, Job):
        return 2
    make = backends.get(job.backend)
    if make is None:
        channel.send(Report(errors=[f"no runner for backend {job.backend!r}"]))
        return 2
    return execute(make(), job, channel)
