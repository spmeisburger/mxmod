"""The controller ↔ runner protocol: typed messages, strict on the wire."""

import json
import socket

import pytest

from mxmod_control.protocol import (
    PROTOCOL,
    Abort,
    BackendWarning,
    Channel,
    Done,
    Experiments,
    Go,
    Job,
    JobOptions,
    Milestone,
    ProgramEvent,
    ProgramPlan,
    Progress,
    ProtocolError,
    Report,
    Result,
    Setting,
    Shown,
    decode,
    encode,
)

MESSAGES = [
    Job(
        command="index",
        backend="fake",
        command_line=["toy", "index", "strong"],
        reads=["strong.a", "strong.b"],
        param_files=["index.params"],
        options=JobOptions(prefix="p", nproc=4),
        # the front end's: not read
        request={"cell": [88.0, 88.0, 39.0, 90, 90, 90], "nested": {"any": ["json"]}},
    ),
    Go(),
    Abort(),
    Shown(),
    Report(
        programs=[
            ProgramPlan(
                "dials.scale", ["dials.scale", "a.expt"], ["a.expt"], ["scaled.expt"], ["a.expt"], 3
            )
        ],
        params=[Setting("d_min", "1.5", "--d-min")],
        outputs=["scaled.expt"],
        inputs=["a.expt"],
        versions={"dials": "3.30.1"},
        notes=["a note"],
    ),
    Report(errors=["refused"], versions={"python": "3.14"}),
    Result(
        program="dials.index",
        data={"results": {"cell": [[1, 2, 3, 90, 90, 90]]}},
        early=True,
        seq=3,
        time=1.5,
    ),
    Milestone(text="row", header="head", table="index.cycles", seq=4),
    Experiments(
        items=[{"identifier": "a", "images": "x_master.h5", "range": [1, 100], "crystal": 0}]
    ),
    Progress(text="image 5/10"),
    BackendWarning(text="careful"),
    ProgramEvent(phase="start", program="mxi convert"),
    ProgramEvent(phase="end", program="mxi convert", exit_code=0, wall=0.5),
    Done(patches=["print_help"], warnings=["w"], results_wall=0.1, error="x", hint="h"),
    Done(),
]


@pytest.mark.parametrize("message", MESSAGES, ids=lambda m: type(m).__name__)
def test_round_trip(message):
    wire = json.loads(json.dumps(encode(message)))
    assert decode(wire) == message


def test_every_field_is_on_the_wire():
    wire = encode(Done())
    assert set(wire) == {
        "kind",
        "patches",
        "warnings",
        "results_wall",
        "error",
        "traceback",
        "hint",
        "summary_error",
    }
    assert encode(Progress(text="x")) == {
        "kind": "event",
        "type": "progress",
        "seq": 0,
        "time": 0.0,
        "text": "x",
    }


def test_missing_and_unknown_keys_refused():
    wire = encode(Report(errors=["x"]))
    del wire["transient"]
    with pytest.raises(ProtocolError, match="report: missing transient"):
        decode(wire)
    wire = encode(Report()) | {"surprise": 1}
    with pytest.raises(ProtocolError, match="report: unknown surprise"):
        decode(wire)


def test_nested_messages_are_strict():
    wire = encode(MESSAGES[0])
    del wire["options"]["echo"]
    with pytest.raises(ProtocolError, match=r"job\.options: missing echo"):
        decode(wire)
    wire = encode(next(m for m in MESSAGES if isinstance(m, Report) and m.programs))
    wire["programs"][0]["extra"] = True
    with pytest.raises(ProtocolError, match=r"report\.programs\[0\]: unknown extra"):
        decode(wire)


def test_protocol_version_checked():
    with pytest.raises(ProtocolError, match=f"protocol 99, expected {PROTOCOL}"):
        decode(encode(Job(command="x", backend="fake")) | {"protocol": 99})


def test_unknown_kinds_refused():
    with pytest.raises(ProtocolError, match="unknown message kind"):
        decode({"kind": "hello"})
    with pytest.raises(ProtocolError, match="unknown event type"):
        decode({"kind": "event", "type": "hello"})


def test_request_content_is_the_front_ends_and_strict():
    """A front end's request: its own dataclass, as JSON in the job, decoded as strictly as a message."""
    from dataclasses import dataclass, field

    from mxmod_control.protocol import content, content_as

    @dataclass(frozen=True)
    class Part:
        name: str

    @dataclass(frozen=True)
    class Request:
        files: list[str] = field(default_factory=list)
        part: Part | None = None

    r = Request(["x.a"], Part("p"))
    job = Job(command="fake", backend="fake", request=content(r))
    assert content_as(Request, decode(json.loads(json.dumps(encode(job)))).request) == r
    with pytest.raises(ProtocolError, match="request: unknown extra"):
        content_as(Request, {"files": [], "part": None, "extra": 1})
    with pytest.raises(ProtocolError, match="request.part: missing name"):
        content_as(Request, {"files": [], "part": {}})


def test_channel():
    a, b = socket.socketpair()
    ours, theirs = Channel(a), Channel(b)
    for message in MESSAGES:
        ours.send(message)
        assert theirs.recv() == message
    b.sendall(b"not json\n")
    with pytest.raises(ProtocolError, match="not JSON"):
        ours.recv()
    theirs.close()
    assert ours.recv() is None
    ours.close()
