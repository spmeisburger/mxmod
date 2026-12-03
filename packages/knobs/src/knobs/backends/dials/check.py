"""Capturing DIALS's own parameter definitions, and the compatibility check.

Capture: patch `dials.util.options.PhilCommandParser.__init__` so that, once the parser has built
its combined scope (the program's master phil plus the `input` block its read flags add), it
raises a sentinel; then call the program's console script with no arguments and catch it.

    python -m knobs.backends.dials.check      compare every curated phil with this DIALS

A developer's tool, for moving knobs to a DIALS release (with `python -m knobs.backends.dials.curated`,
which regenerates the curated phils); a job refuses a version not in CHECKED_VERSIONS either way.
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any


class _Captured(BaseException):  # BaseException: DIALS's error decorator wraps Exception
    def __init__(self, parser, kwargs):
        super().__init__()
        self.parser = parser
        self.kwargs = kwargs


@dataclass
class Captured:
    program: str
    scope: Any  # libtbx.phil.scope
    read_experiments: bool
    read_reflections: bool
    read_experiments_from_images: bool


def capture(program: str) -> Captured:
    """DIALS's combined parameter scope for `program`, exactly as its `run()` builds it."""
    from dials.util import options

    original = options.PhilCommandParser.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise _Captured(self, kwargs)

    (ep,) = entry_points(group="console_scripts", name=program)
    options.PhilCommandParser.__init__ = init
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            ep.load()([])
    except _Captured as c:
        kw = c.kwargs
        return Captured(
            program,
            c.parser.system_phil,
            bool(kw.get("read_experiments")),
            bool(kw.get("read_reflections")),
            bool(kw.get("read_experiments_from_images")),
        )
    finally:
        options.PhilCommandParser.__init__ = original
    raise RuntimeError(f"{program} returned without building a parameter parser")


def definitions(scope) -> dict[str, Any]:
    """Every definition in a scope, by full path."""
    return {d.path: d.object for d in scope.all_definitions()}


def _is_file_or_output(path: str, definition: Any) -> bool:
    return (
        path.startswith("output.")
        or ".output." in path
        or getattr(definition.type, "phil_type", None) == "path"
    )


def compare(command: str) -> list[str]:
    """Problems between knobs' tables and curated phil for `command`, and this DIALS."""
    from knobs.backends.dials import curated
    from knobs.commands import COMMANDS

    t = curated.tables(command)
    problems: list[str] = []
    captured = capture(t.PROGRAM)
    dials = definitions(captured.scope)

    # curated definitions: path, type and its arguments, default (with choices), multiple
    for d in curated.curated_scope(command).all_definitions():
        ours, theirs = d.object, dials.get(d.path)
        if theirs is None:
            problems.append(f"curated {d.path}: not in {t.PROGRAM}")
            continue
        if ours.type.phil_type != theirs.type.phil_type or vars(ours.type) != vars(theirs.type):
            problems.append(
                f"curated {d.path}: type {curated.type_text(ours.type)}, DIALS has {curated.type_text(theirs.type)}"
            )
        ours_default = " ".join(str(w) for w in ours.words)
        theirs_default = " ".join(str(w) for w in theirs.words)
        if ours_default != theirs_default:
            problems.append(
                f"curated {d.path}: default {ours_default!r}, DIALS has {theirs_default!r}"
            )
        if bool(ours.multiple) != bool(theirs.multiple):
            problems.append(f"curated {d.path}: .multiple differs")
    listed = {d.path for d in curated.curated_scope(command).all_definitions()}
    if listed != set(t.CURATED):
        problems.append(
            f"{command}.phil doesn't match CURATED in programs/{command}.py; regenerate it"
        )

    # owned: every pattern matches, and the stubs are current
    for pattern in t.OWNED:
        if not any(curated.matches(pattern, p) for p in dials):
            problems.append(f"owned {pattern}: not in {t.PROGRAM}")
    owned_now = {p for p in dials if any(curated.matches(o, p) for o in t.OWNED)}
    if owned_now != set(curated.owned_paths(command)):
        problems.append(f"{command}.owned.phil is out of date; regenerate it")
    for path in t.ABSENT:
        if path not in dials:
            problems.append(f"absent {path}: not in {t.PROGRAM}")
    # the exact thread-count path --nproc sets (a pattern above matching isn't enough: a renamed
    # path inside it would only fail when a job runs)
    if getattr(t, "NPROC", None) and t.NPROC not in dials:
        problems.append(f"--nproc's path {t.NPROC}: not in {t.PROGRAM}")

    # every output or file parameter is classified, so a new one fails until it is
    for path, definition in dials.items():
        if not _is_file_or_output(path, definition):
            continue
        if path in t.CURATED or path in t.ABSENT or curated.owned_option(command, path) is not None:
            continue
        problems.append(
            f"unclassified output or file parameter {path}: curate, own or list it as ABSENT"
        )

    # read flags agree with the command's signature (a program run for a command: that command's)
    sig = COMMANDS[getattr(t, "COMMAND", command)].signature
    reads = (captured.read_experiments, captured.read_reflections)
    if command == "import":
        if not captured.read_experiments_from_images:
            problems.append("dials.import doesn't read images")
    elif reads != (sig.reads_experiments, sig.reads_reflections):
        problems.append(
            f"read flags (experiments, reflections) = {reads}, but the signature is {sig.value}"
        )
    return problems


def check_all(out=None) -> int:
    """Run the check for every supported program; print a report; 0 if all pass."""
    import sys
    from importlib.metadata import version

    from knobs.backends.dials import curated

    out = out or sys.stdout
    failed = 0
    out.write(f"Checking knobs' curated phils against DIALS {version('dials')}\n")
    for command in curated.PROGRAMS:
        problems = compare(command)
        failed += bool(problems)
        out.write(f"  {command:<14} {'ok' if not problems else f'{len(problems)} problem(s)'}\n")
        for p in problems:
            out.write(f"      {p}\n")
    out.write("All programs pass.\n" if not failed else f"{failed} program(s) failed.\n")
    hooks_failed = check_hooks(out)
    return 1 if failed or hooks_failed else 0


# What every job's capture relies on, besides the program modules' own.
COMMON_INTERCEPTS = [
    ("dials.util.log", "config"),
    ("dxtbx.model", "ExperimentList.as_file"),
    ("dials.array_family.flex", "reflection_table.as_file"),
]


def hook_problems(intercepts, log_messages) -> list[str]:
    """The interception points (module, "name" or "Class.method") that this DIALS lacks, and the
    log message texts its modules no longer contain."""
    import importlib
    import inspect

    problems = []
    for module, attr in intercepts:
        try:
            obj = importlib.import_module(module)
            for part in attr.split("."):
                obj = getattr(obj, part)
        except (ImportError, AttributeError) as e:
            problems.append(f"no {module}.{attr} ({type(e).__name__})")
    for module, text in log_messages:
        try:
            source = inspect.getsource(importlib.import_module(module))
        except (ImportError, OSError, TypeError) as e:
            problems.append(f"can't read {module} ({type(e).__name__})")
            continue
        if text not in source:
            problems.append(f"{module} no longer logs {text!r}")
    return problems


def check_hooks(out) -> int:
    """Check the digest's interception points and log messages for every program; 0 if all pass."""
    from knobs.backends.dials import curated, programs

    out.write("Checking the digest's interception points and log messages\n")
    failed = 0
    rows = [("(all jobs)", hook_problems(COMMON_INTERCEPTS, []))]
    for command in curated.PROGRAMS:
        module = programs.load(command)
        rows.append(
            (
                command,
                hook_problems(
                    getattr(module, "INTERCEPTS", []), getattr(module, "LOG_MESSAGES", [])
                ),
            )
        )
    # programs a fused command runs after its main one
    for program in ("dials.two_theta_refine", "dials.combine_experiments"):
        module = programs.load_program(program)
        rows.append(
            (program.removeprefix("dials."), hook_problems(module.INTERCEPTS, module.LOG_MESSAGES))
        )
    for name, problems in rows:
        failed += bool(problems)
        out.write(f"  {name:<14} {'ok' if not problems else f'{len(problems)} problem(s)'}\n")
        for p in problems:
            out.write(f"      {p}\n")
    out.write(
        "All interception points found.\n" if not failed else f"{failed} program(s) failed.\n"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    import sys

    sys.exit(check_all())
