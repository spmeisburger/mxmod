"""The controller, the digest and the summary, for the toy front end (toy.py) and its fake runner."""

import io
import json

import pytest
from toy import TOY

from mxmod_control import controller, summary
from mxmod_control.protocol import Job, JobOptions
from mxmod_control.sidecar import read as sidecar_read


def job(reads=None, **options):
    return Job(
        command="fake", backend="fake", reads=reads or ["in.expt"], options=JobOptions(**options)
    )


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "in.expt").write_text("{}")
    return tmp_path


def run(cwd, j=None, **kwargs):
    err, out = io.StringIO(), io.StringIO()
    rc = controller.run(j or job(), cwd, TOY, err=err, out=out, **kwargs)
    return rc, out.getvalue(), err.getvalue()


def sidecar(path):
    return sidecar_read(path)


def summarize(*paths):
    """The summary tool's output for these records or directories (all of the current one's)."""
    out = io.StringIO()
    assert summary.run(list(paths), out, TOY) == 0
    return out.getvalue()


def test_ok_job_writes_outputs_and_sidecar(ws, fake_runner, tmp_path_factory):
    dump = tmp_path_factory.mktemp("dump") / "dump.json"
    fake_runner(dump=str(dump))
    rc, _, err = run(ws)
    assert rc == 0 and err.splitlines() == ["✓ fake.run  0 s"]  # the frozen status line only
    rec = sidecar(ws / "toy.fake.jsonl")
    assert (
        rec.header["format"] == "mxmod-job/1"
        and rec.header["front_end_format"] == "toy-results/1"
        and rec.status == "ok"
        and rec.footer["exit_code"] == 0
    )
    assert rec.header["command"] == "fake" and rec.header["backend"] == "fake.run"
    assert rec.header["argv"] == ["fake.run", "in.expt", "x=1"]
    assert [i["path"] for i in rec.header["inputs"]] == ["in.expt"]
    assert [o["path"] for o in rec.footer["outputs"]] == ["fake.out", "fake.log"]
    assert all(o["size"] > 0 for o in rec.footer["outputs"])
    assert rec.header["overwritten"] == []
    assert (
        rec.header["start"]
        and rec.footer["end"]
        and rec.header["pid"]
        and rec.header["machine"]["cores"] >= 1
    )
    # the start record was in place before the backend ran
    assert json.loads(dump.read_text())["sidecar_status_at_go"] == "running"


def test_dry_run_describes_and_writes_nothing(ws, fake_runner):
    rc, out, _ = run(ws, dry_run=True)
    assert rc == 0
    assert "backend command line:\n  fake.run in.expt x=1" in out
    assert "x = 1" in out and "[default]" in out
    assert out.endswith("outputs:\n  fake.out\n  fake.log\n  toy.fake.jsonl\n")
    assert sorted(p.name for p in ws.iterdir()) == ["in.expt"]


def test_overwrite_warning_and_record(ws, fake_runner):
    (ws / "fake.out").write_text("old")
    rc, _, err = run(ws)
    assert rc == 0
    assert "  toy    warning: overwriting fake.out\n" in err
    rec = sidecar(ws / "toy.fake.jsonl")
    assert (
        rec.header["overwritten"][0]["path"] == "fake.out"
        and rec.header["overwritten"][0]["size"] == 3
    )


def test_no_clobber(ws, fake_runner):
    (ws / "fake.log").write_text("old")
    with pytest.raises(controller.JobError, match="--no-clobber: fake.log already exists"):
        run(ws, no_clobber=True)
    assert (ws / "fake.log").read_text() == "old"
    assert not (ws / "toy.fake.jsonl").exists()


def test_stale_stem_files_are_removed(ws, fake_runner):
    """A stem is the front end's: the same stem's files (toy's: .a, .b) a job won't write
    go, said and recorded."""
    fake_runner(outputs=["refined.a", "fake.log"])
    (ws / "refined.b").write_text("stale")
    (ws / "refined.mtz").write_text("not the stem's: kept")
    _, out, err = run(ws, dry_run=True)
    assert "removes (the same stem's, stale):\n  refined.b\n" in out and (ws / "refined.b").exists()
    with pytest.raises(controller.JobError, match="--no-clobber: refined.b already exists"):
        run(ws, no_clobber=True)
    rc, _, err = run(ws)
    assert rc == 0 and not (ws / "refined.b").exists() and (ws / "refined.mtz").exists()
    assert "warning: removing stale refined.b (the outputs' stem)\n" in err
    assert [f["path"] for f in sidecar(ws / "toy.fake.jsonl").header["removed"]] == ["refined.b"]


def test_a_stale_input_is_refused(ws, fake_runner):
    """Never remove a job's own input: in.b would be stale for in.a's stem."""
    fake_runner(outputs=["in.a", "fake.log"])
    (ws / "in.a").write_text("")
    (ws / "in.b").write_text("")
    j = job(["in.a", "in.b"])
    with pytest.raises(controller.JobError, match="in.b: an input of this job"):
        run(ws, j)
    assert (ws / "in.b").exists()


def test_report_errors_refuse(ws, fake_runner):
    fake_runner(errors=["bad thing"])
    with pytest.raises(controller.JobError, match="bad thing"):
        run(ws)
    assert not (ws / "toy.fake.jsonl").exists()


def test_report_warnings_are_printed(ws, fake_runner):
    fake_runner(warnings=["careful"])
    _, _, err = run(ws)
    assert "  toy    warning: careful\n" in err


def test_runner_dies_before_report(ws, fake_runner):
    fake_runner(die=True)
    with pytest.raises(controller.JobError, match="stopped before reporting"):
        run(ws)


def test_backend_failure(ws, fake_runner):
    fake_runner(rc=1)
    rc, _, err = run(ws)
    assert rc == 1
    assert "✗ fake.run  0 s  failed\n  toy    error: fake.run failed (exit 1); see fake.log" in err
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rec.status == "failed" and rec.footer["exit_code"] == 1


def test_missing_output_fails(ws, fake_runner):
    fake_runner(write=["fake.log"])
    rc, _, err = run(ws)
    assert rc == 1
    assert "fake.run exited 0 but didn't write fake.out; see fake.log" in err
    assert sidecar(ws / "toy.fake.jsonl").status == "failed"


def test_stale_output_doesnt_count_as_written(ws, fake_runner):
    (ws / "fake.out").write_text("old")
    fake_runner(write=["fake.log"])
    rc, _, err = run(ws)
    assert rc == 1 and "didn't write fake.out" in err


def test_unplanned_files_are_not_checked(ws, fake_runner):
    """No before/after listing: the plan names every output, and a listing
    can't tell this job's files from another process's in the same directory."""
    (ws / "out").mkdir()
    fake_runner(extra=["surprise.txt"])
    rc, _, err = run(ws, job(outdir="out"))
    assert rc == 0 and "surprise" not in err
    assert "uncontrolled_outputs" not in sidecar(ws / "out" / "toy.fake.jsonl").footer


def test_outdir_and_prefix(ws, fake_runner):
    (ws / "out").mkdir()
    rc, _, _ = run(ws, job(outdir="out", prefix="p"))
    assert rc == 0
    assert sorted(p.name for p in (ws / "out").iterdir()) == [
        "p_fake.log",
        "p_fake.out",
        "p_toy.fake.jsonl",
    ]
    rec = sidecar(ws / "out" / "p_toy.fake.jsonl")
    assert [i["path"] for i in rec.header["inputs"]] == ["../in.expt"]  # relative to the sidecar
    assert [o["path"] for o in rec.footer["outputs"]] == ["p_fake.out", "p_fake.log"]


def test_outdir_must_exist(ws, fake_runner):
    with pytest.raises(controller.JobError, match="--outdir nope: no such directory"):
        run(ws, job(outdir="nope"))


def test_prefix_warning(ws, fake_runner):
    """Inputs named PREFIX_<a default output name> (the front end's) and no --prefix: a warning."""
    (ws / "trunc_made.a").write_text("{}")
    inputs = ["trunc_made.a"]
    _, _, err = run(ws, job(inputs))
    assert "inputs are prefixed 'trunc_' but outputs are not; use --prefix trunc?" in err
    _, _, err = run(ws, job(inputs, prefix="trunc"))
    assert "prefixed" not in err


def test_shadow_directory_refused(tmp_path, fake_runner):
    shadow = tmp_path / ".snakemake" / "shadow" / "tmpabc"
    shadow.mkdir(parents=True)
    with pytest.raises(controller.JobError, match="Snakemake shadow directory"):
        run(shadow)


# --- the digest ---------------------------------------------------------------------------------


def test_backend_output_is_captured_and_the_digest_printed(ws, fake_runner):
    fake_runner(stdout=["log line 1", "log line 2"], stderr=["a backend warning"])
    rc, out, err = run(ws)
    assert rc == 0
    assert "log line" not in out + err  # the log's text: captured, not shown
    assert "  fake   a backend warning\n" in err  # stderr passed on, tagged
    lines = out.splitlines()
    assert lines[0] == "─" * 41 + " fake " + "─" * 41  # the banner: full width, the command centred
    assert lines[1].endswith(" (toy.fake.jsonl)") and len(lines[1]) == 88  # when, where, the record
    assert lines[2] == "Command: toy fake"  # the command as typed
    assert lines[3] == "▸ fake.run in.expt  (+1 set by toy)"  # its program
    assert lines[-2:] == ["Wrote: fake.out fake.log", "Time: 0 s"]  # the front end's last lines
    assert "✓ fake.run  0 s\n" in err  # the program's fixed status line


def test_results_outside_the_schema_are_refused(ws, fake_runner, monkeypatch):
    """A key not in the command's schema, or one set twice, is refused and recorded
    (results_errors); the job carries on. Another section is the step's artifacts. An early value is provisional: its sender may send it
    again (once final, no more). A refined key takes any later value."""
    monkeypatch.delenv("MXMOD_STRICT_RESULTS")
    fake_runner(
        events=[
            {
                "type": "result",
                "program": "fake.run",
                "early": True,
                "data": {"results": {"sigma_m": [0.1]}},
            },
            {
                "type": "result",
                "program": "fake.run",
                "early": True,
                "data": {"results": {"sigma_m": [0.15]}},
            },
            {
                "type": "result",
                "program": "fake.run",
                "data": {
                    "results": {"cell": [1], "sigma_m": [0.2], "cell_refined": [1]},
                    "fake": {"x": 1},
                },
            },
            {
                "type": "result",
                "program": "fake.later",
                "data": {
                    "results": {"cell": [2], "sigma_m": [0.3], "cell_refined": [2], "nope": 1}
                },
            },
        ]
    )
    rc, out, err = run(ws)
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rc == 0 and rec.status == "ok"
    assert rec.footer["summary"] == {
        "results": {"cell": [1], "sigma_m": [0.2], "n_spots": None, "cell_refined": [2]}
    }
    assert rec.footer["results_errors"] == [
        "fake.later: results.cell was set already",
        "fake.later: results.sigma_m was set already",
        "fake.later: results.nope isn't in fake's results schema",
    ]
    assert rec.steps[0]["artifacts"] == {"fake": {"x": 1}}  # the backend's own: the step's


def test_events_milestones_results_and_warnings(ws, fake_runner, tmp_path_factory):
    peek = tmp_path_factory.mktemp("peek") / "sidecar.json"
    fake_runner(
        events=[
            {"type": "milestone", "text": "cycle 1  P 43  99.7% indexed"},
            {"type": "progress", "text": "image 5/10"},
            {"type": "result", "early": True, "data": {"results": {"sigma_m": [0.0193]}}},
            {"type": "result", "data": {"results": {"cell": [[88.4, 88.4, 39.9, 90, 90, 90]]}}},
            {"type": "warning", "text": "Reducing number of processes"},
        ],
        peek=str(peek),
    )
    rc, out, err = run(ws)
    assert rc == 0 and "cycle 1  P 43  99.7% indexed\n" in err and "image 5/10" not in err
    # while the job runs, its record has the HEADER and the step's start (an early result reaches
    # the file with the step's end or the FOOTER)
    early = sidecar_read(peek)
    assert early.status == "running" and "exit_code" not in early.steps[0]
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rec.footer["summary"] == {
        "results": {
            "cell": [[88.4, 88.4, 39.9, 90, 90, 90]],
            "sigma_m": [0.0193],
            "n_spots": None,
            "cell_refined": None,
        }
    }
    assert rec.footer["warnings"] == [{"from": "fake.run", "text": "Reducing number of processes"}]
    assert set(rec.footer["resources"]) == {"wall", "cpu_user", "cpu_system", "max_rss"}


def test_front_end_warnings_are_recorded(ws, fake_runner):
    (ws / "fake.out").write_text("old")
    fake_runner()
    run(ws)
    assert sidecar(ws / "toy.fake.jsonl").footer["warnings"] == [
        {"from": "toy", "text": "overwriting fake.out"}
    ]


def test_failure_with_a_reason(ws, fake_runner):
    fake_runner(
        rc=1, write=[], stdout=[f"line {i}" for i in range(30)], stderr=["Sorry: no lattice found"]
    )
    rc, out, err = run(ws)
    lines = out.splitlines()
    assert rc == 1 and len(lines) == 4 and lines[3] == "▸ fake.run in.expt  (+1 set by toy)"
    assert "the last lines" not in err  # the reason is known: no tail
    assert "  toy    error: fake.run failed (exit 1): Sorry: no lattice found" in err
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rec.status == "failed" and rec.footer["error"] == "Sorry: no lattice found"


def test_failure_without_a_reason_shows_the_tail(ws, fake_runner):
    fake_runner(rc=1, write=[], stdout=[f"line {i}" for i in range(30)])
    rc, out, err = run(ws)
    assert "  toy    output: the last lines of fake.run's\n  fake   line 10\n" in err
    assert "line 29" in err and "line 9\n" not in err  # the last 20 lines
    assert sidecar(ws / "toy.fake.jsonl").footer["error"] == "fake.run exited 1"


def test_failure_traceback_and_hint(ws, fake_runner):
    tb = (
        "Traceback (most recent call last):\n"
        + "".join(f"  frame {i}\n" for i in range(20))
        + "AssertionError: x\n"
    )
    fake_runner(
        rc=1,
        write=[],
        error="AssertionError: x",
        traceback=tb,
        hint="the format class may be missing",
    )
    rc, out, err = run(ws)
    assert "  toy    traceback: its end below; all of it in toy.fake.jsonl\n" in err
    assert "frame 19" in err and "frame 10\n" not in err
    assert "  toy    hint: the format class may be missing" in err
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rec.footer["traceback"] == tb and rec.footer["hint"] == "the format class may be missing"


def test_error_reported_by_the_runner(ws, fake_runner):
    fake_runner(rc=1, write=[], error="RuntimeError: boom")
    run(ws)
    assert sidecar(ws / "toy.fake.jsonl").footer["error"] == "RuntimeError: boom"


def test_killed_runner(ws, fake_runner):
    import signal

    fake_runner(kill=int(signal.SIGKILL), write=[])
    rc, _, _ = run(ws)
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rc == -9 and rec.status == "failed"
    assert rec.footer["error"] == "killed by SIGKILL (often the out-of-memory killer)"


def test_echo(ws, fake_runner, capfd):
    """--echo: the backend's output passed on as it is, through the controller (stdout to stdout, stderr to
    stderr, untagged), after its ▸ line."""
    fake_runner(
        stdout=["backend log line"],
        stderr=["Traceback (most recent call last):"],
        events=[{"type": "milestone", "text": "a milestone"}],
    )
    rc = controller.run(job(echo=True), ws, TOY)
    out, err = capfd.readouterr()
    assert rc == 0 and "backend log line\n" in out and "a milestone" not in out + err
    assert "\nTraceback (most recent call last):\n" in "\n" + err  # untagged, a line of its own
    assert out.splitlines()[3].startswith("▸ fake.run in.expt") and "Wrote: fake.out" in out
    assert out.index("▸ fake.run") < out.index("backend log line") < out.index("Wrote: fake.out")


def test_status_events_set_the_status_line():
    """The backend chooses the lines of its log worth showing; the console shows the latest."""
    import io as _io

    from mxmod_control.console import Console
    from mxmod_control.protocol import Status

    c = Console(_io.StringIO(), "fake.run", status=False, name="toy")
    c.capture(_io.BytesIO(b"Configuring refiner\nSaving refined experiments\n"), None)
    c.join()
    assert c.latest == ""  # its output alone sets nothing
    controller._event(Status(text="Saving refined experiments"), None, [], c, echo=False)
    assert c.latest == "Saving refined experiments"


def test_summary_renders_a_record_as_the_job_printed_it(ws, fake_runner, monkeypatch):
    fake_runner(events=[{"type": "result", "data": {"results": {"n_spots": 5}}}])
    rc, out, _ = run(ws)
    assert rc == 0
    monkeypatch.chdir(ws)
    shown = summarize("toy.fake.jsonl")
    # the same output, from the record, with each program's fixed status line (on stderr in the job)
    live = out.splitlines()  # the summary adds the machine under the job line, and the status lines
    assert shown.splitlines()[2].endswith(" cores, " + shown.splitlines()[2].rsplit(", ", 1)[1])
    assert shown.splitlines() == [
        *live[:2],
        shown.splitlines()[2],
        *live[2:4],
        "✓ fake.run  0 s",
        *live[4:],
    ]
    assert summarize() == shown  # the current directory's records


def test_summary_reads_the_current_format_only(ws, fake_runner, monkeypatch):
    """No support for other formats, older or newer."""
    run(ws)
    monkeypatch.chdir(ws)
    record = sidecar_read(ws / "toy.fake.jsonl")

    def header(**changed):
        return json.dumps({"kind": "header", **record.header, **changed}) + "\n"

    (ws / "toy.old.jsonl").write_text(header(format="toy-job/4"))  # before the layout was control's
    # control's layout, another version
    (ws / "toy.layout.jsonl").write_text(header(format="mxmod-job/0"))
    # the front end's content, another
    (ws / "toy.results.jsonl").write_text(header(front_end_format="toy-results/0"))
    (ws / "toy.other.jsonl").write_text(header(front_end="jacks"))
    out = summarize(
        "toy.fake.jsonl",
        "toy.old.jsonl",
        "toy.layout.jsonl",
        "toy.results.jsonl",
        "toy.other.jsonl",
    )
    assert "▸ fake.run" in out
    assert (
        "toy.old.jsonl: made by an older version of toy (format 'toy-job/4'; this one reads mxmod-job/1)"
        in out
    )
    assert (
        "toy.layout.jsonl: made by another version of toy (format 'mxmod-job/0'; this one reads mxmod-job/1)"
        in out
    )
    assert (
        "toy.results.jsonl: made by another version of toy ('toy-results/0'; this one reads toy-results/1)"
        in out
    )
    assert "toy.other.jsonl: a jacks job record, not toy's" in out


def test_summary_of_a_failed_job(ws, fake_runner, monkeypatch):
    fake_runner(rc=1, write=[], error="Sorry: no lattice found")
    run(ws)
    monkeypatch.chdir(ws)
    lines = summarize(".").splitlines()
    # after the machine line
    assert lines[5:] == ["✗ fake.run  0 s  failed", "  error: Sorry: no lattice found"]


def test_summary_wraps_a_long_error(ws, fake_runner, monkeypatch):
    """A failed job's error, as long as mxi's can be, wraps at the standard width under its text."""
    reason = "no profile model. Give a .refl of strong spots with shoeboxes to estimate it from, or --sigma-b and --sigma-m"
    fake_runner(rc=1, write=[], error=reason)
    run(ws)
    monkeypatch.chdir(ws)
    lines = summarize("toy.fake.jsonl").splitlines()
    error = lines[lines.index(next(l for l in lines if l.startswith("  error:"))) :]
    assert (
        len(error) == 2
        and all(len(l) <= 88 for l in error)
        and error[1].startswith(" " * 9 + "from,")
    )
    assert " ".join(l.strip() for l in error) == f"error: {reason}"


def test_summary_completion_offers_records_and_directories(ws, fake_runner, monkeypatch):
    from mxmod_control.summary import complete

    run(ws)
    (ws / "sub").mkdir()
    (ws / "notes.json").write_text("{}")
    monkeypatch.chdir(ws)
    # sorted, records and directories alike
    assert [i.value for i in complete("", TOY)] == ["sub", "toy.fake.jsonl"]


def test_digest_lines_fit_the_standard_width():
    from mxmod_control import digest
    from mxmod_control.sidecar import Record

    shown = [f"input_{i}.expt" for i in range(3)] + [f"parameter_{i}={'v' * 8}" for i in range(12)]
    argv = ["dials.x", *(f"input_{i}.expt" for i in range(3))]
    record = Record(
        {"front_end": "toy", "backend": "dials.x", "command": "x", "argv": argv, "command_line": ["toy", "x", "input_0"],
         "plan": [{"backend": "dials.x", "argv": argv, "shown": shown, "set_by_front_end": 1}]},
        steps=[{"exit_code": 0, "wall": 5}],
        footer={"outputs": [{"path": f"output_number_{i}.refl"} for i in range(12)], "resources": {"wall": 5}, "status": "ok", "exit_code": 0},
    )  # fmt: skip
    lines = "\n".join(digest.render(record, "toy.x.jsonl", TOY)).splitlines()
    assert max(len(line) for line in lines) <= 88
    assert lines[0] == "─" * 42 + " x " + "─" * 43
    # wrapped, indented
    assert lines[3].startswith("▸ dials.x input_0.expt") and lines[4].startswith("    ")
    assert any(line.startswith("    (+") for line in lines)  # the count, whole, on its own line
    # wrote's continuation, under its paths
    assert lines[-2].startswith("       output_number_") and lines[-1] == "Time: 5 s"


def test_long_lines_backend_cut_front_end_wrapped():
    import io as _io

    from mxmod_control.console import Console

    err = _io.StringIO()
    c = Console(err, "fake.x", status=False, name="toy")
    c.message("fake", "w" * 150)
    c.message("toy", " ".join(f"file_{i}.expt" for i in range(20)), "warning")
    lines = err.getvalue().splitlines()
    assert lines[0] == "  fake   " + "w" * 78 + "…" and len(lines[0]) == 88  # cut, with …
    assert lines[1].startswith("  toy    warning: file_0.expt") and len(lines) > 2
    # wrapped, under the text
    assert all(len(line) <= 88 for line in lines) and lines[2].startswith(" " * 9 + "file_")


def test_fused_command_record_and_lines(ws, fake_runner):
    """A fused command (scale, then two_theta_refine): each program its own entry in the record
    (its planned outputs, results, exit code, time), its own ▸ line, status line and summary; what
    was written is the job's."""
    later = ["fake.later", "fake.out", "output.log=later.log"]
    fake_runner(
        outputs=["fake.out", "fake.log", "later.log"],
        write=[],
        programs=[
            {
                "backend": "fake.run",
                "argv": ["fake.run", "in.expt"],
                "inputs": ["in.expt"],
                "outputs": ["fake.out", "fake.log"],
                "shown": ["in.expt"],
                "set_by_front_end": 1,
            },
            {
                "backend": "fake.later",
                "argv": later,
                "inputs": ["fake.out"],
                "outputs": ["fake.out", "later.log"],
                "shown": ["fake.out"],
                "set_by_front_end": 1,
            },
        ],
        events=[
            {"type": "result", "program": "fake.run", "data": {"results": {"n_spots": 5}}},
            {
                "type": "program",
                "phase": "start",
                "program": "fake.later",
                "write_first": ["fake.out", "fake.log"],
            },
            {
                "type": "result",
                "program": "fake.later",
                "data": {"results": {"cell_refined": [1, 2, 3, 90, 90, 90]}},
            },
            {
                "type": "program",
                "phase": "end",
                "program": "fake.later",
                "exit_code": 0,
                "wall": 1.5,
                "write_first": ["fake.out", "later.log"],
            },
        ],
    )
    rc, out, err = run(ws)
    assert rc == 0, err
    rec = sidecar(ws / "toy.fake.jsonl")
    # each step: as planned, and its BODY
    first, second = ({**p, **b} for p, b in zip(rec.plan, rec.steps))
    assert first["backend"] == "fake.run" and first["exit_code"] == 0
    assert first["outputs"] == ["fake.out", "fake.log"] and first["results"] == ["results.n_spots"]
    assert second == {
        **second,
        "backend": "fake.later",
        "argv": later,
        "inputs": ["fake.out"],
        "exit_code": 0,
        "wall": 1.5,
    }
    assert second["outputs"] == ["fake.out", "later.log"] and second["results"] == [
        "results.cell_refined"
    ]
    assert [o["path"] for o in rec.footer["outputs"]] == ["fake.out", "fake.log", "later.log"]
    lines = out.splitlines()
    assert (
        lines[3] == "▸ fake.run in.expt  (+1 set by toy)"
        and "▸ fake.later fake.out  (+1 set by toy)" in lines
    )
    # a fixed status line each (1.5 s, as reported)
    assert "✓ fake.run  " in err and "✓ fake.later  2 s" in err
    assert lines[-2:] == ["Wrote: fake.out fake.log later.log", "Time: 0 s"]


def test_an_output_left_as_it_was_fails_the_job(ws, fake_runner):
    """An output there before the job, unchanged by it, wasn't written by it: the job fails."""
    (ws / "fake.out").write_text("from before\n")
    fake_runner(write=["fake.log"])
    rc, _, err = run(ws)
    rec = sidecar(ws / "toy.fake.jsonl")
    assert rc == 1 and rec.status == "failed" and "didn't write fake.out" in err
    assert [o["path"] for o in rec.footer["outputs"]] == ["fake.log"]


def test_a_later_program_failing_names_its_own_log(ws, fake_runner):
    """A fused command's later program fails: the last line names its log, not the first's."""
    fake_runner(
        outputs=["fake.out", "fake.log", "later.log"],
        write=["fake.out", "fake.log", "later.log"],
        rc=1,
        error="it broke",
        programs=[
            {"backend": "fake.run", "argv": ["fake.run"], "outputs": ["fake.out", "fake.log"]},
            {"backend": "fake.later", "argv": ["fake.later"], "outputs": ["fake.out", "later.log"]},
        ],
        events=[{"type": "program", "phase": "start", "program": "fake.later"}],
    )
    rc, _, err = run(ws)
    assert rc == 1 and "fake.later failed (exit 1): it broke; see later.log" in err


def test_a_malformed_report_is_refused(ws, fake_runner):
    """A runner and a controller that disagree fail at once, saying so (protocol.py)."""
    fake_runner(raw='{"kind": "report", "programs": []}')
    with pytest.raises(
        controller.JobError, match="report is malformed: report: missing main, params"
    ):
        run(ws)


def test_images_key_for_the_front_ends_commands():
    """A box about particular images (the front end's images_key) starts with the Images key, a
    row per data set; one data set: no index."""
    from mxmod_control import digest
    from mxmod_control.sidecar import Record

    experiments = [
        {"identifier": "a", "images": "data/one_master.h5", "range": [1, 100], "crystal": 0},
        {"identifier": "b", "images": "data/two_master.h5", "range": [1, 50], "crystal": 1},
    ]
    footer = {"experiments": experiments, "summary": {"results": {"n_spots": 5}}}
    record = Record({"command": "fake", "plan": [{"backend": "fake.run"}]}, footer=footer)
    lines = digest.job_summary(record, TOY)
    assert lines[1].startswith("  │ Images:  0  data/one_master.h5  1–100")
    assert lines[2].startswith("  │          1  data/two_master.h5  1–50")
    assert lines[3].startswith("  │  Spots:  5")
    footer["experiments"] = experiments[:1]
    assert digest.job_summary(record, TOY)[1].startswith("  │ Images:  data/one_master.h5  1–100")
    other = Record({"command": "other", "plan": [{"backend": "fake.run"}]}, footer=footer)
    assert digest.job_summary(other, TOY) == []  # no renderer: no box
