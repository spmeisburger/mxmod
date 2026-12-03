"""The DIALS runner and real jobs. Needs DIALS; data tests need mac1."""

import subprocess
import sys

import pytest

from knobs.backends.dials import CHECKED_VERSIONS
from knobs.backends.dials.programs import find_spots, phil_value
from knobs.backends.dials.runner import version_error
from knobs.cli import main
from mxmod_control.sidecar import read as sidecar_read

pytestmark = pytest.mark.dials


def test_version_check():
    assert version_error({"knobs": "0.1", "dials": CHECKED_VERSIONS[0]}) is None
    assert version_error({"knobs": "0.1", "dials": CHECKED_VERSIONS[0] + ".1"}) is None
    msg = version_error({"knobs": "0.1", "dials": "3.28"})
    assert msg.startswith(f"knobs 0.1 is checked with DIALS {CHECKED_VERSIONS[0]}; found 3.28.")
    assert msg.endswith(f"Install DIALS {CHECKED_VERSIONS[0]}.")
    assert "isn't installed" in version_error({"knobs": "0.1"})


def test_unchecked_version_is_refused(tmp_path, monkeypatch, capsys):
    """Tests patch the runner's list of checked versions; there is no switch."""
    (tmp_path / "imported.expt").write_text("{}")
    monkeypatch.chdir(tmp_path)
    code = (
        "import sys, knobs.backends.dials as d; d.CHECKED_VERSIONS = ('9.9',); "
        "from knobs.runner import main; sys.exit(main())"
    )
    import dataclasses

    import knobs.frontend

    monkeypatch.setattr(
        knobs.frontend,
        "KNOBS",
        dataclasses.replace(knobs.frontend.KNOBS, runner=(sys.executable, "-c", code)),
    )
    assert main(["find_spots", "imported"]) == 2
    from importlib.metadata import version

    assert f"is checked with DIALS 9.9; found {version('dials')}" in capsys.readouterr().err


def test_phil_values():
    assert [phil_value(v) for v in (None, True, False, 3, 2.5, [1, 2.0], "P43")] == [
        "None", "True", "False", "3", "2.5", "1,2", "P43",
    ]  # fmt: skip


def plan(**params):
    defaults = {
        "min_spot_size": 3,
        "max_spot_size": None,
        "max_separation": None,
        "no_shoeboxes": False,
    }
    job = {
        "params": defaults | params,
        "given": sorted(params),
        "inputs": {"experiments": ["imported.expt"], "reflections": [], "images": []},
        "options": {"prefix": "p", "outdir": "out", "nproc": 8},
    }
    return find_spots.plan(job)


def test_find_spots_plan():
    p = plan(max_separation=0, no_shoeboxes=True)
    assert p.args == [
        "imported.expt",
        "output.experiments=out/p_strong.expt",
        "output.reflections=out/p_strong.refl",
        "output.log=out/p_dials.find_spots.log",
        "spotfinder.filter.min_spot_size=3",
        "spotfinder.filter.max_separation=None",
        "output.shoeboxes=False",
        "spotfinder.mp.nproc=8",
    ]
    assert p.outputs == ["out/p_strong.expt", "out/p_strong.refl", "out/p_dials.find_spots.log"]
    sources = {x["key"]: x["source"] for x in p.params}
    assert sources["spotfinder.filter.min_spot_size"] == "knobs default"
    assert sources["spotfinder.filter.max_separation"] == "--max-separation"
    assert sources["spotfinder.mp.nproc"] == "--nproc"


def test_unsupported_backend_parameter_refused(tmp_path, monkeypatch, capsys):
    (tmp_path / "imported.expt").write_text("{}")
    monkeypatch.chdir(tmp_path)
    assert (
        main(
            ["find_spots", "imported", "--phil", "region_of_interest=1,2,3,4", "--phil", "nproc=2"]
        )
        == 2
    )
    err = capsys.readouterr().err.splitlines()
    assert err == [
        "knobs: error: region_of_interest is not a knobs parameter for find_spots; "
        "see knobs find_spots --help, or run dials.find_spots directly",
        "knobs: error: spotfinder.mp.nproc is set by knobs; use --nproc",
    ]
    assert not (tmp_path / "knobs.find_spots.jsonl").exists()


def test_help_patch_in_a_runner_process(tmp_path):
    """A DIALS program printing its help fails with exit 2."""
    code = (
        "import sys; from knobs.backends.dials import patches; patches.patch_print_help('dials.x'); "
        "import dials.util.options as o; o.ArgumentParser(phil=None).print_help()"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 2 and "knobs: error: dials.x found no usable input" in r.stderr


# --- real jobs on mac1 images ---------------------------------------------------------------


def test_find_spots_job(mac1, monkeypatch, capsys):
    monkeypatch.chdir(mac1)
    assert main(["--nproc", "2", "find_spots", "imported", "--no-shoeboxes"]) == 0
    rec = sidecar_read(mac1 / "knobs.find_spots.jsonl")
    assert rec.status == "ok" and rec.footer["exit_code"] == 0
    assert [o["path"] for o in rec.footer["outputs"]] == [
        "strong.expt",
        "strong.refl",
        "dials.find_spots.log",
    ]
    assert rec.header["versions"]["dials"].startswith(CHECKED_VERSIONS[0])
    assert (
        "spotfinder.mp.nproc=2" in rec.header["argv"]
        and "output.shoeboxes=False" in rec.header["argv"]
    )
    assert rec.header["patches"] == ["print_help", "expt_untrusted", "expt_relative_paths"]


def test_find_spots_outdir_prefix(mac1, monkeypatch):
    monkeypatch.chdir(mac1)
    (mac1 / "out").mkdir()
    assert main(["--outdir", "out", "--prefix", "a", "find_spots", "imported"]) == 0
    assert sorted(p.name for p in (mac1 / "out").iterdir()) == [
        "a_dials.find_spots.log", "a_knobs.find_spots.jsonl", "a_strong.expt", "a_strong.refl",
    ]  # fmt: skip


def test_no_usable_input_fails(mac1, monkeypatch, capfd):
    monkeypatch.chdir(mac1)
    (mac1 / "empty.expt").write_text('{"__id__": "ExperimentList", "experiment": []}')
    assert main(["find_spots", "empty"]) == 2
    err = capfd.readouterr().err  # printed by the runner process
    assert "  knobs  error: dials.find_spots found no usable input" in err
    assert "failed (exit 2)" not in err  # said once
    assert sidecar_read(mac1 / "knobs.find_spots.jsonl").status == "failed"


def test_verbose(mac1, monkeypatch, capsys):
    monkeypatch.chdir(mac1)
    assert main(["--verbose", "--dry-run", "find_spots", "imported"]) == 0
    line = next(
        x
        for x in capsys.readouterr().out.split("parameters:")[1].splitlines()
        if "spotfinder.mp.nproc" in x
    )
    # not given: the cores detected
    assert line.split() == ["spotfinder.mp.nproc", "=", "8", "[knobs", "detected]"]
    assert main(["--verbose", "--dry-run", "find_spots", "imported"]) == 0
    assert capsys.readouterr().out.split("\n")[1].endswith(" -v")


def test_nproc_note_only_when_given_and_unused(mac1, monkeypatch, capsys):
    monkeypatch.chdir(mac1)
    mask = ["generate_mask", "imported", "--untrusted-circle", "1,1,1"]
    assert main(["--nproc", "2", "--dry-run", *mask]) == 0
    assert "--nproc has no effect on dials.generate_mask" in capsys.readouterr().err
    assert main(["--dry-run", *mask]) == 0  # omitted: the backend's default, nothing said
    assert main(["--nproc", "2", "--dry-run", "find_spots", "imported"]) == 0  # used
    assert "no effect" not in capsys.readouterr().err


def test_memory_limit_patch(monkeypatch):
    from dials.util import system

    from knobs.backends.dials import patches

    available = 8 * 2**30  # fixed: the memory the system reports moves between two reads
    monkeypatch.setattr(system, "memory_limit", lambda: available)
    monkeypatch.setattr(system, "MEMORY_LIMIT", system.MEMORY_LIMIT)
    assert patches.patch_memory_limit(2**30) == (2**30, None)
    assert system.MEMORY_LIMIT == 2**30
    limit, warning = patches.patch_memory_limit(available * 2)
    assert limit == available and "exceeds" in warning


def test_find_spots_with_backend_parameters(mac1, monkeypatch):
    monkeypatch.chdir(mac1)
    (mac1 / "fs.phil").write_text("spotfinder.threshold.dispersion.sigma_strong = 4\n")
    assert (
        main(
            [
                "find_spots",
                "imported",
                "--phil",
                "fs.phil",
                "--phil",
                "sigma_strong=5",
                "--phil",
                "d_min=2.5",
            ]
        )
        == 0
    )
    rec = sidecar_read(mac1 / "knobs.find_spots.jsonl")
    assert rec.status == "ok"
    user = [p for p in rec.header["params"] if p["source"] in ("cli", "file:fs.phil")]
    assert user == [
        {
            "key": "spotfinder.threshold.dispersion.sigma_strong",
            "value": "4",
            "source": "file:fs.phil",
        },
        {"key": "spotfinder.threshold.dispersion.sigma_strong", "value": "5", "source": "cli"},
        {"key": "spotfinder.filter.d_min", "value": "2.5", "source": "cli"},
    ]
    # DIALS got full paths, after the inputs and before what knobs owns
    argv = rec.header["argv"]
    assert argv[1:5] == [
        "imported.expt",
        "spotfinder.threshold.dispersion.sigma_strong=4",
        "spotfinder.threshold.dispersion.sigma_strong=5",
        "spotfinder.filter.d_min=2.5",
    ]
    assert [f["path"] for f in rec.header["param_files"]] == ["fs.phil"]


def test_hints_for_known_failures():
    """A known failure's error or traceback gets a hint (runner.HINTS): two_theta_refine on data
    with no strong reflections (another backend's integrate) fails on a DIALS assertion."""
    from knobs.backends.dials.runner import hint

    error = (
        "AssertionError: Please report this error at https://github.com/dials/dials/issues or to "
        "dials-user-group@jiscmail.ac.uk: Empty reflection table given to reduce_data_for_export function"
    )
    assert "--no-two-theta-refine" in hint(error) and "strong" in hint(error)
    assert hint("Sorry: something else") is None


def test_status_lines_from_dials_log():
    """A log line saying what DIALS is doing goes to the status line; tables and warnings don't."""
    import logging

    from knobs.backends.dials.capture import Capture, _Tap
    from mxmod_control.protocol import BackendWarning, Status

    sent = []
    c = Capture(None)
    c.send = sent.append
    tap = _Tap(c)
    for level, text in [
        (logging.INFO, "Configuring refiner\nmore"),
        (logging.INFO, "+------+"),
        (logging.WARNING, "Reducing processes"),
        (logging.DEBUG, "Saving debug"),
    ]:
        tap.emit(logging.LogRecord("dials", level, "", 0, text, None, None))
    assert sent == [Status(text="Configuring refiner"), BackendWarning(text="Reducing processes")]
