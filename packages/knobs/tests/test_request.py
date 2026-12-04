"""knobs's request (request.py): the content of its job messages, and the view its program modules read."""

import pytest

from knobs.request import BackendArg, Inputs, Request, job, of, view
from mxmod_control.protocol import JobOptions, ProtocolError, decode, encode


def test_reads_and_param_files():
    r = Request(
        inputs=Inputs(experiments=["b.expt", "a.expt"], reflections=["b.refl", "a.refl"]),
        reference=["m.pdb"],
    )
    assert r.reads() == ["a.expt", "a.refl", "b.expt", "b.refl", "m.pdb"]
    assert Request(inputs=Inputs(rflx=["a.rflx"])).reads() == ["a.rflx"]
    mixed = Inputs(rflx=["a.rflx"], experiments=["b.expt"], reflections=["b.refl"])
    assert Request(inputs=mixed).reads() == ["a.rflx", "b.expt", "b.refl"]
    r = Request(backend_args=[BackendArg("phil", "d_min=2"), BackendArg("file", "index.phil")])
    assert r.param_files() == ["index.phil"]


def test_the_envelope_and_the_view():
    r = Request(
        params={"d_min": 2.0},
        given=["d_min"],
        inputs=Inputs(experiments=["a.expt"]),
        backend_args=[BackendArg("file", "x.phil")],
        rflx=False,
    )
    j = decode(
        encode(
            job(
                "index", "mxi", r, command_line=["knobs", "index", "a"], options=JobOptions(nproc=4)
            )
        )
    )
    assert (j.reads, j.param_files, j.backend) == (["a.expt"], ["x.phil"], "mxi")
    assert of(j) == r
    v = view(j)
    assert (
        v["params"] == {"d_min": 2.0}
        and v["inputs"]["experiments"] == ["a.expt"]
        and v["given"] == ["d_min"]
    )
    assert v["options"]["nproc"] == 4 and v["options"]["rflx"] is False and "request" not in v


def test_a_request_not_knobss_is_refused():
    j = decode(encode(job("index", "dials", Request())))
    bad = type(j)(**{**vars(j), "request": {"cell": [1]}})
    with pytest.raises(ProtocolError, match="request: missing"):
        view(bad)
