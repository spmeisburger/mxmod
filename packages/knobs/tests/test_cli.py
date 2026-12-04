"""The command line, without running anything."""

import json
import os

import click
import pytest

from knobs.cli import GROUP, BackendArg, main, message, parse
from knobs.commands import COMMANDS
from mxmod_control.options import UsageError
from mxmod_control.protocol import PROTOCOL, decode, encode


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for name in ("imported.expt", "strong.refl", "scaled.expt", "scaled.refl"):
        (tmp_path / name).write_text("{}")
    (tmp_path / "index.phil").write_text("indexing.method = fft1d\n")
    (tmp_path / "empty.phil").write_text("\n")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_parsing(ws):
    job = parse(
        ["--nproc", "4", "--prefix", "p", "index", "imported", "--phil", "index.phil", "--space-group", "P43",
         "--phil", "indexing.method=fft3d", "strong"],
        ws,
    )  # fmt: skip
    assert job.command is COMMANDS["index"]
    assert job.options["nproc"] == 4 and job.options["prefix"] == "p"
    assert job.params["space_group"] == "P43" and job.given == {"space_group"}
    assert job.inputs.experiments == ["imported.expt"] and job.inputs.reflections == ["strong.refl"]
    # --phil values keep their order
    assert job.backend_args == [
        BackendArg("file", "index.phil"),
        BackendArg("phil", "indexing.method=fft3d"),
    ]


@pytest.mark.parametrize(
    "argv, match",
    [
        (["frobnicate"], "No such command 'frobnicate'"),
        (["run", "dials.index"], "No such command 'run'"),
        (["dials.show"], "No such command 'dials.show'"),
        (["--bogus", "index"], "No such option '--bogus'"),
        (
            ["index", "imported", "strong", "--nproc", "4"],
            "--nproc is a global option; put it before the command",
        ),
        (["index", "imported", "strong", "-v"], "use the global --verbose"),
        (
            ["index", "imported", "strong", "-c"],
            "DIALS's -c is not passed through; see knobs index --help",
        ),
        (["index", "imported", "strong", "--space-grp", "P43"], "Did you mean '--space-group'"),
        (
            ["index", "imported", "strong", "--phil", "nonsense"],
            "expected KEY=VALUE or a parameter file",
        ),
    ],
)
def test_click_errors(ws, argv, match):
    with pytest.raises(click.UsageError) as e:
        parse(argv, ws)
    assert match in e.value.format_message()


@pytest.mark.parametrize(
    "argv, match",
    [
        (
            ["index", "imported", "strong", "--phil", "missing.phil"],
            "--phil missing.phil: no such parameter file",
        ),
        (
            ["index", "imported", "strong", "--phil", "empty.phil"],
            "--phil empty.phil: empty parameter file",
        ),
        (["reindex", "scaled", "--reference", "nope.pdb"], "--reference: no such file: nope.pdb"),
        (
            ["index", "imported"],
            "index needs an experiments file and a reflections file; got imported.expt only.",
        ),
    ],
)
def test_knobs_errors(ws, argv, match):
    with pytest.raises(UsageError, match=match):
        parse(argv, ws)


def test_bare_key_value_is_an_input_now(ws):
    """Backend parameters come only through --phil; a bare key=value is taken as an input stem."""
    with pytest.raises(UsageError, match=r"no indexing.method=fft1d.expt"):
        parse(["index", "imported", "strong", "indexing.method=fft1d"], ws)


def test_reference_is_resolved(ws):
    (ws / "model.pdb").write_text("")
    assert parse(["reindex", "scaled", "--reference", "model.pdb"], ws).reference.files == (
        "model.pdb",
    )


def test_job_message(ws):
    job = parse(
        ["--nproc", "2", "--prefix", "p", "find_spots", "imported", "--max-separation", "0"], ws
    )
    m = encode(message(job))
    assert decode(m) == message(job)  # the wire form round-trips
    assert m["command"] == "find_spots" and m["backend"] == "dials"
    assert m["reads"] == ["imported.expt"] and m["param_files"] == []
    assert m["options"] == {
        "prefix": "p",
        "outdir": None,
        "nproc": 2,
        "max_memory": None,
        "verbose": False,
        "echo": False,
    }
    assert m["protocol"] == PROTOCOL
    r = m["request"]  # knobs's, which control passes on unread
    assert r["params"] == {
        "min_spot_size": 3,
        "max_spot_size": None,
        "max_separation": 0,
        "no_shoeboxes": False,
    }
    assert r["given"] == ["max_separation"] and r["rflx"] is None
    assert r["inputs"] == {
        "images": [],
        "experiments": ["imported.expt"],
        "reflections": [],
        "rflx": [],
        "sets": [],
    }
    json.dumps(m)  # plain JSON


def test_job_message_resolves_nproc(ws, monkeypatch):
    monkeypatch.setattr("mxmod_control.options.available_cores", lambda: 8)
    assert message(parse(["--nproc", "-2", "find_spots", "imported"], ws)).options.nproc == 7


def test_main_dry_run_through_runner(ws, capsys, fake_runner):
    assert main(["--dry-run", "find_spots", "imported"]) == 0
    assert "backend command line:" in capsys.readouterr().out


def test_main_echo_reaches_the_controller(ws, capfd, fake_runner):
    """--echo through the command line, not only controller.run."""
    assert message(parse(["--echo", "find_spots", "imported"], ws)).options.echo is True
    fake_runner(stdout=["DIALS log line"])
    main(["--echo", "find_spots", "imported"])
    assert "DIALS log line" in capfd.readouterr().out  # shown as it runs, not captured


def test_main_errors(ws, capsys):
    assert main(["index", "imported"]) == 2
    assert capsys.readouterr().err.startswith(
        "knobs: error: index needs an experiments file and a reflections file"
    )
    assert main(["index", "imported", "strong", "--nproc", "4"]) == 2
    assert "--nproc is a global option" in capsys.readouterr().err


def test_main_job_error(ws, capsys, fake_runner):
    fake_runner(errors=["nope"])
    assert main(["find_spots", "imported"]) == 2
    assert capsys.readouterr().err == "knobs: error: nope\n"


def test_main_nproc_beyond_cores(ws, capsys, monkeypatch):
    monkeypatch.setattr("mxmod_control.options.available_cores", lambda: 4)
    assert main(["--nproc", "-5", "--dry-run", "find_spots", "imported"]) == 2
    assert "only 4 cores" in capsys.readouterr().err


# --- help -------------------------------------------------------------------------------------


def help_text(*argv):
    from click.testing import CliRunner

    result = CliRunner().invoke(GROUP, list(argv), prog_name="knobs", env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result.output


def test_global_help():
    out = help_text("--help")
    assert "Global options (before the command)" in out
    for flag in (
        "--prefix",
        "--no-clobber",
        "--dry-run",
        "--nproc",
        "--max-memory",
        "--outdir",
        "--verbose",
    ):
        assert flag in out
    positions = [out.index(f" {name} ") for name in COMMANDS]
    assert positions == sorted(positions)  # pipeline order


@pytest.mark.parametrize("name", list(COMMANDS))
def test_command_help(name):
    out = help_text(name, "--help")
    assert f"Backend: dials.{name}." in out
    assert "Command parameters" in out and "Backend: DIALS" in out and "--phil" in out
    assert f"https://dials.github.io/documentation/programs/dials_{name}.html" in out
    for p in COMMANDS[name].params:
        assert p.flag in out


def test_help_lists_phil_keys():
    out = help_text("find_spots", "--help")
    assert "spotfinder.threshold.dispersion.sigma_strong" in out
    assert "accepts none" in help_text("reindex", "--help")


# --- completion -------------------------------------------------------------------------------


def complete(cwd, line):
    """Completions for a command line, as Click's shell protocol returns them."""
    from click.shell_completion import ShellComplete

    words = line.split(" ")
    old = os.getcwd()
    os.chdir(cwd)
    try:
        sc = ShellComplete(GROUP, {}, "knobs", "_KNOBS_COMPLETE")
        return [(c.type, c.value) for c in sc.get_completions(words[1:-1], words[-1])]
    finally:
        os.chdir(old)


def test_complete_stems(tmp_path):
    for name in (
        "imported.expt",
        "strong.refl",
        "indexed.expt",
        "indexed.refl",
        "ds1/integrated.expt",
        "ds1/integrated.refl",
    ):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("")
    assert complete(tmp_path, "knobs find_spots ") == [
        ("plain", "imported"),
        ("plain", "indexed"),
        ("dir", "ds1/"),
    ]
    assert complete(tmp_path, "knobs refine ind") == [("plain", "indexed")]
    assert complete(tmp_path, "knobs index imported st") == [("plain", "strong")]
    assert complete(tmp_path, "knobs scale ds1/") == [("plain", "ds1/integrated")]
    (tmp_path / "only.rflx").write_text("")  # an mxi file alone: a stem for mxi, not for DIALS
    assert complete(tmp_path, "knobs --backend mxi refine o") == [("plain", "only")]
    assert complete(tmp_path, "knobs refine o") == []
    assert complete(tmp_path, "knobs --backend mxi find_spots o") == []  # reads experiments only


def test_complete_phil_keys(tmp_path):
    assert complete(tmp_path, "knobs find_spots imported --phil sigma_s") == [
        ("plain", "spotfinder.threshold.dispersion.sigma_strong="),
    ]
    assert ("plain", "refinement.reflections.outlier.algorithm=") in complete(
        tmp_path, "knobs index --phil refinement.ref"
    )


def test_complete_commands_and_choices(tmp_path):
    assert complete(tmp_path, "knobs ind") == [("plain", "index")]
    assert complete(tmp_path, "knobs scale --absorption-level ") == [
        ("plain", "low"),
        ("plain", "medium"),
        ("plain", "high"),
    ]


def test_completion_templates_add_no_space_after_equals():
    from knobs.cli import KnobsBash, KnobsZsh

    assert "compadd -S '' -U" in KnobsZsh.source_template
    assert "compopt -o nospace" in KnobsBash.source_template


def _bash_44():
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if not bash:
        return None
    ok = (
        subprocess.run(
            [bash, "-c", "(( BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1] >= 404 ))"]
        ).returncode
        == 0
    )
    return bash if ok else None


def test_bash_completion_script(tmp_path):
    """The bash script, as bash splits `key=value` (at "="): keys get no space, values come back alone."""
    import shutil
    import subprocess

    bash = _bash_44()
    if not bash or not shutil.which("knobs"):
        pytest.skip("needs bash >= 4.4 and the knobs command on PATH")
    script = r"""
eval "$(_KNOBS_COMPLETE=bash_source knobs)"
compopt() { echo "compopt $1 $2"; }
try() { COMP_WORDS=("$@"); COMP_CWORD=$(( ${#COMP_WORDS[@]} - 1 )); COMPREPLY=()
        _knobs_completion knobs; local IFS=,; echo "${COMPREPLY[*]}"; }
try knobs find_spots imported --phil sigma_s
try knobs find_spots imported --phil spotfinder.threshold.algorithm =
try knobs find_spots imported --phil spotfinder.threshold.algorithm = r
try knobs find_spots imported --phil spotfinder.threshold.algorithm=r
"""
    out = subprocess.run(
        [bash, "-c", script], cwd=tmp_path, capture_output=True, text=True
    ).stdout.splitlines()
    assert out == [
        "compopt -o nospace",
        "spotfinder.threshold.dispersion.sigma_strong=",
        # cursor right after "=": bash's word is "="
        "dispersion_extended,dispersion,radial_profile",
        "radial_profile",  # bash split at "=": only the value is replaced
        "spotfinder.threshold.algorithm=radial_profile",  # "=" not a word break
    ]


def test_complete_phil_values(tmp_path):
    """The second TAB, after `key=`: a choice's options (default first), True/False, or the default."""
    assert complete(tmp_path, "knobs find_spots --phil spotfinder.threshold.algorithm=") == [
        ("plain", "spotfinder.threshold.algorithm=dispersion_extended"),
        ("plain", "spotfinder.threshold.algorithm=dispersion"),
        ("plain", "spotfinder.threshold.algorithm=radial_profile"),
    ]
    assert complete(
        tmp_path, "knobs find_spots --phil spotfinder.threshold.dispersion.sigma_strong="
    ) == [
        ("plain", "spotfinder.threshold.dispersion.sigma_strong=3"),
    ]
    assert complete(tmp_path, "knobs find_spots --phil spotfinder.filter.ice_rings.filter=") == [
        ("plain", "spotfinder.filter.ice_rings.filter=True"),
        ("plain", "spotfinder.filter.ice_rings.filter=False"),
    ]
    # default None
    assert complete(tmp_path, "knobs find_spots --phil spotfinder.filter.d_min=") == []
    # a short key typed by hand works too, and a partial value narrows the options
    assert complete(tmp_path, "knobs find_spots --phil algorithm=r") == [
        ("plain", "algorithm=radial_profile")
    ]


def test_help_shows_defaults():
    out = help_text("find_spots", "--help")
    assert "spotfinder.threshold.dispersion.sigma_strong = 3" in out
    assert "spotfinder.threshold.algorithm = dispersion *dispersion_extended" in out
