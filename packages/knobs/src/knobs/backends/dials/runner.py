"""The DIALS backend of the executor.

Preparing: check the DIALS version, plan the DIALS command line and outputs, validate the user's
backend parameters against the curated phil. On go: apply the patches (before any DIALS command
module is imported), then run each step's DIALS program in this process. Patching after the report
keeps errors and --dry-run fast. After the steps: knobs's extra files, and the image-path safety net.
"""

from __future__ import annotations

import os
import platform
import sys
import traceback
from importlib.metadata import PackageNotFoundError, entry_points, version
from pathlib import Path
from typing import Any

from knobs import paths, request
from knobs.backends.dials import CHECKED_VERSIONS, HONOURS, WHY, capture, patches, programs
from knobs.backends.dials.validate import validate
from knobs.options import DETECTED, honour
from mxmod_control import env, outputs
from mxmod_control.executor import Ending, Outcome
from mxmod_control.plan import USER, Arg, Step
from mxmod_control.protocol import Channel, Job, PatchUse, Report

# Known failures: a pattern in the error or its traceback, and what it usually means (as xia2 matches
# its failure messages). Shown with the error, and kept in the job record.
HINTS = [
    (
        r"depends_on is not None",
        "the images' format class may not be installed: dxtbx read them with its generic NeXus "
        "reader (some beamlines' data need a format class from outside DIALS, e.g. dials-extensions)",
    ),
    (
        # dials.two_theta_refine keeps only reflections flagged strong and integrated; another
        # backend's integrate may flag none strong (mxi 1.3), and DIALS then fails
        # on an assertion asking for a bug report
        r"Empty reflection table given to reduce_data_for_export",
        "no reflection is flagged both strong and integrated, which dials.two_theta_refine needs: the "
        "data were probably integrated by another backend (mxi's integrate flags none strong). "
        "Scale with --no-two-theta-refine, or integrate with the DIALS backend",
    ),
]


def hint(text: str) -> str | None:
    import re

    return next((h for pattern, h in HINTS if re.search(pattern, text)), None)


def versions() -> dict[str, str]:
    out = {}
    for key, package in (
        ("knobs", "mxmod-knobs"),
        ("dials", "dials"),
        ("dxtbx", "dxtbx"),
        ("cctbx-base", "cctbx-base"),
    ):
        try:
            out[key] = version(package)
        except PackageNotFoundError:
            pass
    out["python"] = platform.python_version()
    return out


def version_error(found: dict[str, str]) -> str | None:
    """None if this DIALS was checked; else the refusal."""
    dials = found.get("dials")
    if dials is None:
        return (
            "DIALS isn't installed for this Python; knobs runs DIALS in the Python that runs knobs"
        )
    if not env.matches(dials, CHECKED_VERSIONS):
        checked = ", ".join(CHECKED_VERSIONS)
        return f"knobs {found.get('knobs', '?')} is checked with DIALS {checked}; found {dials}. Install DIALS {checked}."
    return None


def prepare(typed: Job) -> tuple[Report, Any, Any]:
    """The report on a job, and the program module and plan it was made from (None, None if it's
    refused before planning). Applies the memory limit (a planned patch)."""
    job = request.view(typed)  # the program modules read the job as a dict
    found = versions()
    errors: list[str] = []
    warnings: list[str] = []
    if error := version_error(found):
        return Report(errors=[error], versions=found), None, None

    module = programs.load(typed.command)

    # The help and paths patches import DIALS and dxtbx (~1.3 s), so they're applied after "go",
    # just before the program module is imported: errors and --dry-run come back without them.
    applied = ["print_help", "expt_untrusted", "expt_relative_paths"]
    honours = HONOURS | getattr(module, "HONOURS", set())
    # integrate's memory limit (DIALS's MEMORY_LIMIT): --max-memory, else what the job may use
    memory = None
    if "max_memory" in honours:
        from mxmod_control import machine

        given = job["options"].get("max_memory")
        # DIALS reads a cgroup's memory limit only at the root (a container's), not a batch job's
        # deeper in the hierarchy; knobs's limit is the tightest of them (machine.available)
        requested = given or machine.available()[1]
        if requested:
            # DIALS takes the least of it and what's free
            _, warning = patches.patch_memory_limit(requested)
            memory = (requested, "--max-memory" if given else DETECTED)
            applied.append("memory_limit")
            # what's free is often less than what's there: said only when asked for
            if warning and given:
                warnings.append(warning)

    plan = module.plan(job)
    if "reindex_reference" in plan.patches and patches.needs_reindex_reference(found["dials"]):
        applied.append("reindex_reference")
    if memory is not None:  # recorded with its source, passed to no program: a patch
        plan.note_param("max_memory", memory[0], memory[1])
    errors += plan.errors
    # the program the job runs for the command (symmetry of several crystals: dials.cosym), with
    # its own declarations and curated parameters
    main = programs.load_program(plan.main.program) or module
    honours = HONOURS | getattr(main, "HONOURS", set())
    # an option the program doesn't honour is a note (--nproc on refine: so a script can pass it
    # to every step), or an error if it would change the results
    notes, refused = honour(job, honours, plan.main.program, WHY)
    plan.notes += notes
    errors += refused
    patches.keep_absolute(plan.keep_absolute)
    validated = validate(getattr(plan, "curated", job["command"]), job["backend_args"], Path.cwd())
    errors += validated.errors
    # a command parameter and the curated override it sets can't both be given
    by_flag = {q["key"]: q["source"] for q in plan.params if q["source"].startswith("--")}
    for q in validated.params:
        if q["key"] in by_flag:
            errors.append(f"{q['key']} is set by {by_flag[q['key']]}; give one or the other")
    plan.validated(validated.args, validated.params)
    if job["options"].get("verbose"):
        plan.owned.append(Arg(["-v"], USER))
    plan.finish()
    report = Report(
        programs=[s.plan() for s in plan.steps],
        main=plan.main_index,  # then a fused command's later programs
        params=plan.settings(),
        outputs=plan.outputs,
        inputs=plan.files_read or typed.reads,
        versions=found,
        patches=applied,
        warnings=warnings + plan.warnings,
        notes=plan.notes,
        errors=errors,
    )
    return report, module, plan


class Dials:
    """Each step a DIALS console script run in this process, with its program module's hooks
    (capture before, finish after)."""

    def __init__(self) -> None:
        self.plan: Any = None
        self.module: Any = None
        self.job: dict[str, Any] = {}
        self.applied: list[str] = []  # the patches this job applies (its report's)
        self.before: dict[str, outputs.Stamp | None] = {}

    def prepare(self, job: Job) -> Report:
        self.job = request.view(job)
        report, self.module, self.plan = prepare(job)
        self.applied = list(report.patches)
        return report

    def events(self, channel: Channel) -> capture.Capture:
        return capture.Capture(channel)

    def start(self, c: capture.Capture) -> None:
        options = self.job["options"]
        self.before = outputs.stamps(self.plan.outputs, Path.cwd())  # for the image-path safety net
        patches.patch_print_help(self.plan.main.program)
        # first: it matches image sets by their absolute paths
        patches.patch_untrusted(self.plan.untrusted)
        patches.patch_relative_paths(options.get("outdir") or ".")
        if "reindex_reference" in self.applied:
            patches.patch_reindex_reference()
        # before the program is imported, so a module that binds a wrapped function by name at
        # import gets the wrapper
        c.guard("log patch", capture.patch_log, c)

    def _hooks(self, step: Step):
        return programs.load_program(step.program) or (
            self.module if step is self.plan.main else None
        )

    def run_step(self, step: Step, c: capture.Capture) -> Outcome:
        if step is not self.plan.main:
            capture.reset_logging()  # a fused command's later program: its own log only
        hooks = self._hooks(step)
        if hooks is not None and hasattr(hooks, "capture"):
            c.guard("capture", hooks.capture, c, self.job)
        fired = set(patches.FIRED)
        rc, error, tb = invoke(
            step.program, step.words(), print_traceback=bool(self.job["options"].get("echo"))
        )
        took = self._patches(patches.FIRED - fired)
        # a program that gives up without an error status (dials.cosym logs why, exits 0 and
        # writes nothing): its reason, as the step's failure
        if (
            rc == 0
            and hooks is not None
            and hasattr(hooks, "failure")
            and (reason := c.guard("failure", hooks.failure, c))
        ):
            return Outcome(1, reason, patches=took)
        return Outcome(rc, error, tb, patches=took)

    def _patches(self, fired: set[str]) -> list[PatchUse]:
        """The patches in effect during a step (every one applied: they stay for the whole job),
        each with whether it can change outputs and, where tracked, whether it took effect."""
        return [
            PatchUse(
                name,
                patches.CHANGES_OUTPUTS.get(name, True),
                (name in fired) if name in patches.TRACKED else None,
            )
            for name in self.applied
        ]

    def results(self, step: Step, c: capture.Capture, outcome: Outcome) -> None:
        if outcome.rc == 0:  # the data sets the results are listed by: the .expt the step wrote
            expt = next(
                (o for o in step.outputs if o.endswith(".expt") and os.path.exists(o)), None
            )
            if expt:
                c.guard("the output's experiments", _send_experiments, c, expt)
        hooks = self._hooks(step)
        if hooks is not None and hasattr(hooks, "finish"):
            c.progress("results")
            c.guard("finish", hooks.finish, c, self.job, outcome.rc)

    def finish(self, c: capture.Capture, rc: int) -> Ending:
        warnings = []
        if rc == 0:
            for path, text in self.plan.extra_files.items():
                with open(path, "w") as f:
                    f.write(text)
                c.action("write", [path])
        if self.plan.joined_logs:  # several programs' logs as one (import's sweeps), in order
            joined, parts = self.plan.joined_logs
            with open(joined, "w") as out:
                for part in parts:
                    if os.path.exists(part):
                        with open(part) as f:
                            out.write(f"--- {part}\n" + f.read() + "\n")
            c.action("join", list(parts), into=joined)
        for path in self.plan.temporary:  # one step's output for the next, not the job's
            if os.path.exists(path):
                os.remove(path)
                c.action("remove", [path])
        # safety net: no .expt this job wrote has an absolute image path the user didn't give
        cwd = Path.cwd()
        unwritten = outputs.unwritten(self.before, cwd)
        keep = {os.path.normpath(p) for p in patches.KEEP_ABSOLUTE}
        for o in self.plan.outputs:
            if not o.endswith(".expt") or o in unwritten:
                continue
            try:
                left = [p for p in paths.absolute_paths(cwd / o) if os.path.normpath(p) not in keep]
                if left and paths.make_relative(cwd / o, keep):
                    c.action("rewrite", [o], how="image paths made relative")
                    warnings.append(
                        f"{o} had absolute image paths ({left[0]}, …); knobs made them relative"
                    )
            except (OSError, ValueError) as e:
                warnings.append(f"couldn't check image paths in {o}: {e}")
        return Ending(patches=sorted(patches.FIRED), warnings=warnings)

    def hint(self, text: str) -> str | None:
        return hint(text)


def _send_experiments(c: capture.Capture, expt: str) -> None:
    import json

    with open(expt) as f:
        c.experiments_of(json.load(f), os.path.dirname(expt) or ".")


def invoke(
    program: str, args: list[str], print_traceback: bool = True
) -> tuple[int, str | None, str | None]:
    """Run a DIALS console script in this process; return its exit status, the reason for a
    failure when there's one to give (an exit message, an exception), and an exception's traceback.
    DIALS doesn't log an uncaught exception, so its traceback is in no file: the controller keeps it
    in the job record. It's printed here only if asked (--echo)."""
    (ep,) = entry_points(group="console_scripts", name=program)
    sys.argv = [program, *args]
    try:
        result = ep.load()()
    except SystemExit as e:
        if e.code is None:
            return 0, None, None
        if isinstance(e.code, int):
            return e.code, None, None
        sys.stderr.write(f"{e.code}\n")
        return 1, str(e.code).strip(), None
    except KeyboardInterrupt:
        return 130, "interrupted", None
    except BaseException as e:
        tb = traceback.format_exc()
        if print_traceback:
            sys.stderr.write(tb)
        return 1, f"{type(e).__name__}: {str(e).strip()}", tb
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
    return (result if isinstance(result, int) else 0), None, None
