"""The plan's invariants (knobs/plan.py), over every command on both backends: the jobs of the
dry-run snapshots (tests/knobs/test_snapshots.py), planned in this process as the runner plans them.

- every output belongs to a step, every step's output is the job's, and each lies under the
  prefix and outdir;
- every parameter has a source knobs gives;
- the command line is the steps' arguments, and the ▸ line's words come from them;
- the report survives the protocol.
"""

from __future__ import annotations

import json
import os

import pytest
from test_snapshots import DRY_RUNS, _available, workspace  # noqa: F401  (the fixture)

from mxmod_control.protocol import decode, encode

# sources a parameter may have: knobs's, a command parameter's flag, the user's --phil (on the
# command line or in a file), an input given as a parameter, and how import's range was found
KNOBS_SOURCES = {
    "knobs",
    "knobs default",
    "knobs detected",
    "cli",
    "inputs",
    "listed data files",
    "the template",
}


def _job(argv, monkeypatch):
    """The job message `knobs <argv>` sends its runner."""
    from knobs import cli
    from mxmod_control import controller

    sent = []
    monkeypatch.setattr(controller, "run", lambda job, cwd, front, **kw: sent.append(job) or 0)
    assert cli.main(argv) == 0
    return sent[0]


@pytest.mark.parametrize("backend", ["dials", "mxi"])
@pytest.mark.parametrize("name,argv", DRY_RUNS, ids=[n for n, _ in DRY_RUNS])
def test_plan_invariants(backend, name, argv, workspace, monkeypatch):  # noqa: F811
    if why := _available(backend):
        pytest.skip(why)
    if backend == "dials":
        from knobs.backends.dials.runner import prepare
    else:
        from knobs.backends.mxi.runner import prepare

    monkeypatch.chdir(workspace)
    job = _job(["--backend", backend, *argv], monkeypatch)
    report, _, plan = prepare(job)
    assert decode(json.loads(json.dumps(encode(report)))) == report
    if plan is None or report.errors:
        assert report.errors  # refused, with a reason
        pytest.skip(f"refused: {report.errors[0].splitlines()[0]}")

    assert plan.check() == []
    assert report.outputs == plan.outputs and len(set(report.outputs)) == len(report.outputs)
    assert [p.backend for p in report.programs] == [s.program for s in plan.steps]
    for o in report.outputs:
        name_ = os.path.basename(o)
        assert os.path.dirname(o) == (job.options.outdir or "")
        assert not job.options.prefix or name_.startswith(job.options.prefix + "_")

    for q in report.params:
        assert q.source in KNOBS_SOURCES or q.source.startswith(("--", "file:")), q

    for p, step in zip(report.programs, plan.steps):
        assert p.argv == [*step.program.split(), *(w for a in step.args for w in a.words)]
        assert all(a.role in ("input", "user", "front_end") for a in step.args)
        inputs = [w for a in step.args if a.role == "input" for w in [a.shown or " ".join(a.words)]]
        assert p.shown[: min(len(inputs), 2)] == inputs[:2]


# the commands each backend runs, with an input that plans (the dry-run workspace)
COMMANDS = {name.split("-")[0]: argv for name, argv in DRY_RUNS if "-" not in name}


@pytest.mark.parametrize("backend", ["dials", "mxi"])
@pytest.mark.parametrize("command", sorted(COMMANDS))
def test_honours_is_what_the_plan_does(backend, command, workspace, monkeypatch):  # noqa: F811
    """A program's HONOURS says what its plan does: --nproc reaches the program
    (a parameter with --nproc as its source) exactly when honoured; mxi's --verbose and --rflx too.
    Every advisory option given is honoured, noted or refused."""
    if why := _available(backend):
        pytest.skip(why)
    from knobs.backends.dials import HONOURS as DIALS_HONOURS
    from knobs.backends.mxi import HONOURS as MXI_HONOURS
    from knobs.options import GLOBAL_PARAMS
    from mxmod_control.plan import advisory_given

    if backend == "dials":
        from knobs.backends.dials.runner import prepare
    else:
        from knobs.backends.mxi.runner import prepare

    monkeypatch.chdir(workspace)
    job = _job(
        ["--backend", backend, "--nproc", "4", "--verbose", "--no-rflx", *COMMANDS[command]],
        monkeypatch,
    )
    report, module, plan = prepare(job)
    if module is None:
        pytest.skip("no program for this command")
    honours = (DIALS_HONOURS if backend == "dials" else MXI_HONOURS) | getattr(
        module, "HONOURS", set()
    )
    sources = {q.source for q in report.params}
    keys = {q.key for q in report.params}
    assert ("nproc" in honours) == ("--nproc" in sources)
    if backend == "mxi":
        assert ("verbose" in honours) == ("--verbose" in keys)
        assert ("rflx" in honours) == (plan.convert is not None)
    said = report.notes + report.errors
    for dest, flag in advisory_given(job.as_dict(), GLOBAL_PARAMS).items():
        assert dest in honours or any(m.startswith(flag) for m in said), (flag, said)


def test_max_memory_only_for_integrate(workspace, monkeypatch):  # noqa: F811
    """DIALS's memory limit shapes only integration: --max-memory elsewhere is a note, unpatched."""
    if why := _available("dials"):
        pytest.skip(why)
    from dials.util import system

    from knobs.backends.dials.runner import prepare

    # restored after: the patch sets it
    monkeypatch.setattr(system, "MEMORY_LIMIT", system.MEMORY_LIMIT)
    monkeypatch.chdir(workspace)
    report, _, _ = prepare(_job(["--max-memory", "4G", "refine", "indexed"], monkeypatch))
    assert (
        "--max-memory has no effect on dials.refine" in report.notes
        and "memory_limit" not in report.patches
    )
    report, _, _ = prepare(_job(["--max-memory", "4G", "integrate", "refined"], monkeypatch))
    assert not any("max-memory" in n for n in report.notes) and "memory_limit" in report.patches
