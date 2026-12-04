"""knobs's request: the content of a job message, which control carries unread (protocol.Job's
`request`), from knobs's command line to its runner."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mxmod_control import protocol


@dataclass(frozen=True)
class Inputs:
    images: list[str] = field(default_factory=list)  # import only
    experiments: list[str] = field(default_factory=list)
    reflections: list[str] = field(default_factory=list)
    rflx: list[str] = field(default_factory=list)  # mxi: the .rflx read in place of the pair
    # several data sets, some given as .rflx: each, its .rflx or its .expt, in the order given
    sets: list[str] = field(default_factory=list)

    def files(self) -> list[str]:
        """As passed to the backend: images; the .rflx, then the .expt/.refl sorted."""
        return [*self.images, *self.rflx, *sorted([*self.experiments, *self.reflections])]


@dataclass(frozen=True)
class BackendArg:
    """A --phil value in command-line order: `phil` (KEY=VALUE) or `file` (a parameter file)."""

    kind: str
    value: str


@dataclass(frozen=True)
class Request:
    params: dict[str, Any] = field(default_factory=dict)  # command parameters, by dest
    given: list[str] = field(default_factory=list)  # the dests the user gave
    inputs: Inputs = field(default_factory=Inputs)
    reference: list[str] = field(default_factory=list)  # reindex --reference: a file, or a pair
    backend_args: list[BackendArg] = field(default_factory=list)
    rflx: bool | None = None  # --rflx / --no-rflx; None: not given

    def reads(self) -> list[str]:
        """The files the job reads, in order: its inputs, then the reference."""
        return [*self.inputs.files(), *self.reference]

    def param_files(self) -> list[str]:
        return [a.value for a in self.backend_args if a.kind == "file"]


def job(
    command: str,
    backend: str,
    request: Request,
    *,
    command_line: list[str] | None = None,
    options: protocol.JobOptions | None = None,
) -> protocol.Job:
    """A job message carrying knobs's request."""
    return protocol.Job(
        command=command,
        backend=backend,
        command_line=command_line or [],
        reads=request.reads(),
        param_files=request.param_files(),
        options=options or protocol.JobOptions(),
        request=protocol.content(request),
    )


def of(job: protocol.Job) -> Request:
    return protocol.content_as(Request, job.request)


def view(job: protocol.Job) -> dict[str, Any]:
    """The job as the program modules read it: the envelope and the request in one dict
    (job["params"], job["inputs"], job["options"]["rflx"], …)."""
    data = job.as_dict()
    request = data.pop("request")
    of(job)  # strictly: a request that isn't knobs's fails here
    rflx = request.pop("rflx")
    return {**data, **request, "options": {**data["options"], "rflx": rflx}}
