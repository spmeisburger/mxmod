"""Messages between the controller and the job runner.

Newline-delimited JSON over a dedicated channel, separate from stdout and stderr, which belong to
the backend. The channel is one end of a Unix socket pair, passed to the runner as an extra file
descriptor; a socket pair is bidirectional, so one descriptor carries both directions. A dead
peer shows up at once as end of file (`recv` returns None) or a failed send.

Messages, in order:
    controller → runner   Job          the job: control's envelope, the front end's request
    runner → controller   Report       the programs (steps), parameters with sources, planned outputs, versions, errors
    controller → runner   Go | Abort
    runner → controller   events       Result, Experiments, Milestone, Progress, Status, BackendWarning, ProgramEvent (each step's start and end)
    controller → runner   Shown        after each start event: the step runs once its start is shown
    runner → controller   Done         the patches that took effect, the front end's warnings, the outcome

Each message is a frozen dataclass. On the wire every field is present: decoding refuses a missing
or an unknown key (ProtocolError), so a runner and a controller that disagree fail at once instead
of falling back. Job and Report carry PROTOCOL, checked by the side that receives them.
"""

from __future__ import annotations

import dataclasses
import json
import socket
import types
import typing
from dataclasses import dataclass, field
from typing import Any, ClassVar, Union

PROTOCOL = 11


class ChannelClosed(Exception):
    pass


class ProtocolError(Exception):
    """A message that isn't what this side of the protocol expects."""


# --- strict encoding and decoding ----------------------------------------------------------------


def _encode(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    if isinstance(value, dict):
        return {k: _encode(v) for k, v in value.items()}
    return value


def _decode(hint: Any, value: Any, where: str) -> Any:
    """`value` (JSON) as `hint` says: dataclasses strictly, the rest as they are."""
    origin = typing.get_origin(hint)
    if origin in (Union, types.UnionType):
        if value is None:
            return None
        inner = [a for a in typing.get_args(hint) if a is not type(None)]
        return _decode(inner[0], value, where) if len(inner) == 1 else value
    if origin is list:
        if not isinstance(value, list):
            raise ProtocolError(f"{where}: expected a list, got {type(value).__name__}")
        (item,) = typing.get_args(hint) or (Any,)
        return [_decode(item, v, f"{where}[{i}]") for i, v in enumerate(value)]
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return _from_dict(hint, value, where)
    return value


def _from_dict(cls: type, data: Any, where: str) -> Any:
    if not isinstance(data, dict):
        raise ProtocolError(f"{where}: expected an object, got {type(data).__name__}")
    hints = typing.get_type_hints(cls)
    names = [f.name for f in dataclasses.fields(cls)]
    missing = [n for n in names if n not in data]
    unknown = [k for k in data if k not in names]
    if missing or unknown:
        parts = ([f"missing {', '.join(missing)}"] if missing else []) + (
            [f"unknown {', '.join(unknown)}"] if unknown else []
        )
        raise ProtocolError(f"{where}: {'; '.join(parts)}")
    return cls(**{n: _decode(hints[n], data[n], f"{where}.{n}") for n in names})


# --- the job: controller → runner ----------------------------------------------------------------


@dataclass(frozen=True)
class JobOptions:
    """The global options every front end has, as the runner uses them."""

    prefix: str | None = None
    outdir: str | None = None
    nproc: int | None = None
    max_memory: Any = None
    verbose: bool = False
    echo: bool = False


@dataclass(frozen=True)
class Job:
    """The job: an envelope, what control reads, around the front end's request, which control
    passes on unread (its own typed content, decoded by its runner: `content_as`)."""

    KIND: ClassVar[str] = "job"
    command: str
    backend: str
    command_line: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)  # the files it reads, in order
    # parameter files the user gave, recorded with their hashes
    param_files: list[str] = field(default_factory=list)
    options: JobOptions = field(default_factory=JobOptions)
    request: dict[str, Any] = field(default_factory=dict)  # the front end's
    protocol: int = PROTOCOL

    def as_dict(self) -> dict[str, Any]:
        return _encode(self)


def content(value: Any) -> dict[str, Any]:
    """A front end's dataclass as a request's JSON."""
    return _encode(value)


def content_as(cls: type, data: Any, where: str = "request") -> Any:
    """A request's JSON as the front end's dataclass, as strictly as a message (ProtocolError)."""
    return _from_dict(cls, data, where)


@dataclass(frozen=True)
class Go:
    KIND: ClassVar[str] = "go"


@dataclass(frozen=True)
class Abort:
    KIND: ClassVar[str] = "abort"


@dataclass(frozen=True)
class Shown:
    """A program's start is shown (its ▸ line): the runner starts it, so its output comes after."""

    KIND: ClassVar[str] = "shown"


# --- the report: runner → controller -------------------------------------------------------------


@dataclass(frozen=True)
class StepArg:
    """Words on a step's command line and whose they are: `input`, `user` or `front_end` (plan.Arg)."""

    words: list[str]
    role: str


@dataclass(frozen=True)
class ProgramPlan:
    """One program the job runs (a step): the main one, then a fused command's later ones. `shown`
    and `set_by_front_end` make its ▸ line (plan.Step.line)."""

    backend: str
    argv: list[str]
    inputs: list[str]
    outputs: list[str]
    shown: list[str] = field(default_factory=list)
    set_by_front_end: int = 0
    args: list[StepArg] = field(default_factory=list)  # every argument, structured


@dataclass(frozen=True)
class Setting:
    """A parameter with its source: the front end's default, a flag, `cli`, `file:NAME`."""

    key: str
    value: str
    source: str


@dataclass(frozen=True)
class Report:
    """What the job will do, or why it can't (errors). A refusal may come before anything is
    planned (an unchecked version): then only errors and versions are filled."""

    KIND: ClassVar[str] = "report"
    programs: list[ProgramPlan] = field(default_factory=list)  # in the order they run
    main: int = 0  # the command's own program among them (one may run before it)
    params: list[Setting] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)  # every planned output, in order
    inputs: list[str] = field(default_factory=list)  # the files read, for the record
    # written under fixed names, moved or removed
    transient: list[str] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    patches: list[str] = field(default_factory=list)  # planned
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    protocol: int = PROTOCOL


# --- events: runner → controller, while the backend runs ------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Event:
    """Every event carries its sequence number and the time it was sent (set by the sender)."""

    KIND: ClassVar[str] = "event"
    TYPE: ClassVar[str] = ""
    seq: int = 0
    time: float = 0.0


@dataclass(frozen=True, kw_only=True)
class Result(Event):
    """Data for the summary, from the program that produced it; an `early` one is sent before
    the step ends, and may be sent again."""

    TYPE: ClassVar[str] = "result"
    program: str
    data: dict[str, Any]
    early: bool = False


@dataclass(frozen=True, kw_only=True)
class Experiments(Event):
    """The experiments of the output a program's results are computed from (a file it wrote),
    sent before them: the record's `experiments` (sidecar.experiment_entries),
    image paths relative to the job's directory."""

    TYPE: ClassVar[str] = "experiments"
    items: list[dict[str, Any]]


@dataclass(frozen=True, kw_only=True)
class Milestone(Event):
    """A live line; a table's rows name their table and carry its header (printed once)."""

    TYPE: ClassVar[str] = "milestone"
    text: str
    header: str | None = None
    table: str | None = None


@dataclass(frozen=True, kw_only=True)
class Progress(Event):
    TYPE: ClassVar[str] = "progress"
    text: str


@dataclass(frozen=True, kw_only=True)
class Status(Event):
    """A line of the backend's log worth showing on the status line (dim, when there's no progress):
    the backend chooses them."""

    TYPE: ClassVar[str] = "status"
    text: str


@dataclass(frozen=True, kw_only=True)
class BackendWarning(Event):
    TYPE: ClassVar[str] = "warning"
    text: str


@dataclass(frozen=True)
class PatchUse:
    """A runtime patch in effect during a step: whether it can make the outputs
    differ from the program's alone, and whether it took effect in the step (None: not tracked,
    in effect throughout)."""

    name: str
    changes_outputs: bool
    took_effect: bool | None = None


@dataclass(frozen=True, kw_only=True)
class ProgramEvent(Event):
    """A program (a step of the plan) starts, or ends: its exit code and its own time (without the
    results computed after it; None if it was cut short)."""

    TYPE: ClassVar[str] = "program"
    phase: str  # start | end
    program: str
    exit_code: int | None = None
    wall: float | None = None
    # at its end: the patches in effect during it
    patches: list[PatchUse] = field(default_factory=list)


@dataclass(frozen=True, kw_only=True)
class Action(Event):
    """What the front end did to files around the backend, for a step (`program`) or, with
    no program, after the steps: `move` paths[0] into `into`; `remove` paths; `output`, the step's
    printed output written into `into` (`how`: append or prepend); `join`, paths concatenated into
    `into`; `rewrite`, paths changed in place (`how`: why)."""

    TYPE: ClassVar[str] = "action"
    program: str = ""
    action: str
    paths: list[str] = field(default_factory=list)
    into: str | None = None
    how: str | None = None


# --- done: runner → controller ------------------------------------------------------------------


@dataclass(frozen=True)
class Done:
    KIND: ClassVar[str] = "done"
    patches: list[str] = field(default_factory=list)  # the patches that took effect
    warnings: list[str] = field(default_factory=list)  # the front end's, from the runner
    results_wall: float | None = None  # resources.results
    error: str | None = None
    traceback: str | None = None
    hint: str | None = None
    summary_error: str | None = None


Message = Job | Go | Abort | Shown | Report | Event | Done

_KINDS: dict[str, type] = {cls.KIND: cls for cls in (Job, Go, Abort, Shown, Report, Done)}
_EVENT_CLASSES: tuple[type[Event], ...] = (
    Result,
    Experiments,
    Milestone,
    Progress,
    Status,
    BackendWarning,
    ProgramEvent,
    Action,
)
EVENT_TYPES: dict[str, type[Event]] = {cls.TYPE: cls for cls in _EVENT_CLASSES}


def encode(message: Message) -> dict[str, Any]:
    data = {"kind": message.KIND}
    if isinstance(message, Event):
        data["type"] = message.TYPE
    return data | _encode(message)


def decode(data: Any) -> Message:
    if not isinstance(data, dict):
        raise ProtocolError(f"a message is an object, got {type(data).__name__}")
    data = dict(data)
    kind = data.pop("kind", None)
    if kind == Event.KIND:
        cls = EVENT_TYPES.get(data.pop("type", None))
        if cls is None:
            raise ProtocolError(f"unknown event type {data.get('type')!r}")
        return _from_dict(cls, data, f"event {cls.TYPE}")
    cls = _KINDS.get(kind)
    if cls is None:
        raise ProtocolError(f"unknown message kind {kind!r}")
    message = _from_dict(cls, data, kind)
    if isinstance(message, (Job, Report)) and message.protocol != PROTOCOL:
        raise ProtocolError(f"{kind}: protocol {message.protocol}, expected {PROTOCOL}")
    return message


# --- the channel ---------------------------------------------------------------------------------


class Channel:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._file = sock.makefile("rwb")

    @classmethod
    def from_fd(cls, fd: int) -> Channel:
        return cls(socket.socket(fileno=fd))

    def send(self, message: Message) -> None:
        line = json.dumps(encode(message)) + "\n"
        try:
            self._file.write(line.encode())
            self._file.flush()
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            raise ChannelClosed(str(e)) from None

    def recv(self) -> Message | None:
        """The next message, or None if the peer has gone. ProtocolError if it isn't one."""
        try:
            line = self._file.readline()
        except (ConnectionResetError, OSError):
            return None
        if not line:
            return None
        try:
            data = json.loads(line)
        except ValueError as e:
            raise ProtocolError(f"not JSON: {e}") from None
        return decode(data)

    def close(self) -> None:
        for close in (self._file.close, self.sock.close):
            try:
                close()
            except OSError:
                pass


def pair() -> tuple[socket.socket, socket.socket]:
    """A connected pair: (controller's end, runner's end). The runner's end is inheritable."""
    ours, theirs = socket.socketpair()
    theirs.set_inheritable(True)
    return ours, theirs
