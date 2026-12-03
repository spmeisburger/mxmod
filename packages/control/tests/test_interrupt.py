"""Ctrl-C while a job runs (controller._Interrupts), against the fake runner: the
job ends `failed`, `interrupted`, exit 130, its end record written, and no process of it left
(the runner, or a worker that ignores SIGINT, as DIALS's pools may). The Ctrl-C is a SIGINT to
this process, as the terminal sends it to the foreground process group (which the runner isn't in).
"""

from __future__ import annotations

import io
import os
import signal
import threading
import time

import pytest
from toy import TOY

from mxmod_control import controller
from mxmod_control.protocol import Job
from mxmod_control.sidecar import read as sidecar_read


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "in.expt").write_text("{}")
    return tmp_path


def _ctrl_c(*after: float) -> None:
    """Ctrl-C, at each of these times from now."""
    for seconds in after:
        t = threading.Timer(seconds, os.kill, (os.getpid(), signal.SIGINT))
        t.daemon = True
        t.start()


def _run(ws):
    err, out = io.StringIO(), io.StringIO()
    began = time.monotonic()
    rc = controller.run(
        Job(command="fake", backend="fake", reads=["in.expt"]), ws, TOY, err=err, out=out
    )
    return rc, time.monotonic() - began, err.getvalue(), sidecar_read(ws / "toy.fake.jsonl")


def _gone(pid: int, within: float = 3.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def _interrupted(rc, record, err) -> None:
    assert rc == 130
    assert record.status == "failed" and record.footer["error"] == "interrupted"
    assert record.steps[0]["exit_code"] != 0
    assert "knobs: error: interrupted" in err or "error: interrupted" in err


def test_once_the_job_stops(ws, fake_runner, tmp_path_factory):
    """One Ctrl-C: the runner ends the job (as DIALS's KeyboardInterrupt does); a worker left behind
    is killed."""
    child = tmp_path_factory.mktemp("child") / "pid"
    fake_runner(sleep=30, child=str(child))
    _ctrl_c(1.0)
    rc, took, err, record = _run(ws)
    _interrupted(rc, record, err)
    assert took < 10
    assert _gone(int(child.read_text()))


def test_twice_a_hung_job_is_ended(ws, fake_runner, tmp_path_factory):
    """A program that ignores Ctrl-C (a hung pool): the second ends it, and its workers."""
    child = tmp_path_factory.mktemp("child") / "pid"
    fake_runner(sleep=30, on_sigint="ignore", child=str(child))
    _ctrl_c(1.0, 1.5)
    rc, took, err, record = _run(ws)
    _interrupted(rc, record, err)
    assert took < controller.GRACE
    assert _gone(int(child.read_text()))


def test_once_a_hung_job_is_ended_after_the_grace(ws, fake_runner, monkeypatch):
    monkeypatch.setattr(controller, "GRACE", 1.0)
    fake_runner(sleep=30, on_sigint="ignore")
    _ctrl_c(1.0)
    rc, took, err, record = _run(ws)
    _interrupted(rc, record, err)
    assert 2.0 <= took < 10
