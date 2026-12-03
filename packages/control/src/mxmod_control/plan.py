"""A job's plan: the steps it runs, each a program with its arguments, inputs and outputs, and the
parameters with their sources. Shared by every backend; a backend's plan adds its own ways of
writing arguments.

- **Steps.** The main program first, then any a fused command runs after it (e.g. dials.scale, then
  dials.two_theta_refine). Each step's outputs are fixed when the
  job is planned.
- **Arguments are structured:** each is an input, a value the user gave, or one the front end sets. They
  make the command line, and the ▸ line: the inputs and the user's values,
  in short, and a count of the front end's.
- **The job's outputs** are its steps' outputs, in the order they were planned; one a later step
  rewrites belongs to both.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from mxmod_control.options import Param
from mxmod_control.outputs import place
from mxmod_control.protocol import ProgramPlan, Setting, StepArg

INPUT, USER, FRONT_END = "input", "user", "front_end"

MAX_INPUTS = 4  # more inputs on a ▸ line are shown as the first two and a count


@dataclass
class Arg:
    """Words on a step's command line, with whose they are (INPUT, USER, FRONT_END) and their short
    form on the ▸ line (a parameter's last name, a parameter file's name), if not the words."""

    words: list[str]
    role: str
    shown: str | None = None


def role_of(key: str, source: str) -> str:
    """Whose a parameter is, from its source."""
    if source == "inputs":
        return INPUT
    if source == "cli" or source.startswith(("--", "file:")):
        return USER
    return FRONT_END


@dataclass
class Step:
    program: str  # e.g. dials.scale, mxi convert
    args: list[Arg] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)  # the files it reads
    outputs: list[str] = field(default_factory=list)  # the files it writes
    # written under fixed names, then moved or removed
    transient: list[str] = field(default_factory=list)
    # parameters the front end set for it that are on no command line (Plan.note_param)
    noted: int = 0

    def arg(self, *words: str, role: str = FRONT_END, shown: str | None = None) -> None:
        self.args.append(Arg(list(words), role, shown))

    @property
    def front_end_set(self) -> int:
        """The settings the front end made for it: its FRONT_END arguments and noted parameters."""
        return sum(a.role == FRONT_END for a in self.args) + self.noted

    def words(self) -> list[str]:
        return [w for a in self.args for w in a.words]

    def argv(self) -> list[str]:
        return [*self.program.split(), *self.words()]

    def line(self) -> list[str]:
        """The ▸ line's words after the program: its inputs (the first two and a count, if many),
        the user's parameter files, then the user's values."""
        inputs = [a.shown or " ".join(a.words) for a in self.args if a.role == INPUT]
        if len(inputs) > MAX_INPUTS:
            inputs = [*inputs[:2], f"… ({len(inputs)} files)"]
        files, user = [], []
        for a in self.args:
            if a.role != USER:
                continue
            if a.shown and a.shown.startswith("file:"):
                if a.shown[5:] not in files:
                    files.append(a.shown[5:])
            else:
                user += [a.shown] if a.shown else a.words
        return [*inputs, *files, *user]

    def plan(self) -> ProgramPlan:
        args = [StepArg(a.words, a.role) for a in self.args]
        return ProgramPlan(
            self.program,
            self.argv(),
            self.inputs,
            self.outputs,
            self.line(),
            self.front_end_set,
            args,
        )


class Plan:
    """What a job runs. A program module builds it from the job (a dict, as the job message), the
    main step's program named."""

    def __init__(self, job: dict[str, Any], program: str):
        self.job = job
        self.options: dict[str, Any] = job["options"]
        self.steps: list[Step] = [Step(program)]
        self.main_index = 0  # the main program's step (a step may run before it: Plan.before)
        self.outputs: list[str] = []  # every step's, in the order planned
        self.params: list[dict[str, str]] = []  # with their sources, for the record
        self.notes: list[str] = []  # printed as the front end's notes
        self.warnings: list[str] = []  # printed as its warnings
        self.errors: list[str] = []  # refusals found while planning
        # the job's input files for the record, if not the given ones
        self.files_read: list[str] | None = None

    @property
    def main(self) -> Step:
        """The command's own program: the record's `backend`, its summary the command's."""
        return self.steps[self.main_index]

    def step(self, program: str, inputs: list[str] | None = None) -> Step:
        """A program run after the last, if it succeeds."""
        s = Step(program, inputs=list(inputs or []))
        self.steps.append(s)
        return s

    def before(self, program: str, inputs: list[str] | None = None) -> Step:
        """A program run before the main one (e.g. joining several inputs for it)."""
        s = Step(program, inputs=list(inputs or []))
        self.steps.insert(self.main_index, s)
        self.main_index += 1
        return s

    def output(self, base: str, step: Step | None = None) -> str:
        """Plan an output of a step (the main one by default): its path (prefix, outdir) relative to
        where the backend runs. The same output planned for a later step is one it rewrites."""
        path = place(base, self.options.get("prefix"), self.options.get("outdir"))
        if path not in self.outputs:
            self.outputs.append(path)
        s = step or self.main
        if path not in s.outputs:
            s.outputs.append(path)
        return path

    def param(self, key: str, value: str, source: str, *words: str) -> Arg:
        """A parameter with its source, for the record, and the `words` that pass it to the main
        step (added to its command line by the caller). Its short form on the ▸ line: a phil
        parameter's last name and value, or its file's name; a flag as it is."""
        self.params.append({"key": key, "value": value, "source": source})
        role = role_of(key, source)
        shown = None
        if role != FRONT_END and not key.startswith("-"):
            shown = (
                f"file:{source[5:]}"
                if source.startswith("file:")
                else f"{key.rsplit('.', 1)[-1]}={value}"
            )
        return Arg(list(words), role, shown)

    def note_param(self, key: str, value: str, source: str) -> None:
        """A parameter recorded with its source but passed to no program (one that chooses what
        the front end runs, e.g. --two-theta-refine)."""
        self.params.append({"key": key, "value": value, "source": source})
        if role_of(key, source) == FRONT_END:
            self.main.noted += 1

    def finish(self) -> None:
        """After the backend's checks, before the report: anything the plan builds last."""

    def transient(self) -> list[str]:
        return [t for s in self.steps for t in s.transient]

    def settings(self) -> list[Setting]:
        return [Setting(**q) for q in self.params]

    def check(self) -> list[str]:
        """The plan's invariants: what's wrong, or []."""
        problems = []
        stepped = {o for s in self.steps for o in s.outputs}
        problems += [f"{o}: planned for no step" for o in self.outputs if o not in stepped]
        problems += [
            f"{o}: a step's output, not the job's" for o in stepped if o not in self.outputs
        ]
        return problems


# --- the advisory options a program honours ------------------------------------------------


def advisory_given(options: dict[str, Any], params: Sequence[Param]) -> dict[str, str]:
    """The advisory options the user gave (of the global options `params`, those Param.advisory):
    dest -> its flag as given (--rflx or --no-rflx)."""
    given = {}
    for p in params:
        if not p.advisory:
            continue
        value = options.get(p.dest)
        if value is None or value is False and p.off is None:
            continue
        given[p.dest] = p.off if value is False and p.off else p.flag
    return given


def changing(params: Sequence[Param]) -> set[str]:
    """The options that change results (Param.changes_results)."""
    return {p.dest for p in params if p.changes_results}


def honour(
    given: dict[str, str],
    honours: set[str],
    program: str,
    changes: set[str],
    why: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    """Each advisory option given (dest -> flag) that the program doesn't
    honour is a note (it has no effect) or, if it would change the results (`changes`), an error.
    `why`: the reason, by option. (notes, errors)."""
    notes, errors = [], []
    for dest, flag in given.items():
        if dest in honours:
            continue
        reason = f" ({why[dest]})" if why and dest in why else ""
        if dest in changes:
            errors.append(f"{flag}: not with {program}{reason}")
        else:
            notes.append(f"{flag} has no effect on {program}{reason}")
    return notes, errors


def not_honoured(honours: set[str], params: Sequence[Param]) -> list[str]:
    """The flags a program refuses (those changing results it doesn't honour), for its --help."""
    return [p.flag for p in params if p.changes_results and p.dest not in honours]
