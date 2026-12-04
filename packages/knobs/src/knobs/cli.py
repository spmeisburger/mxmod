"""The `knobs` command line, on Click and rich-click.

    knobs [global options] COMMAND [command parameters] [--phil KEY=VALUE|FILE.phil ...] INPUTS...

The group and its commands are built from the declarations in `commands/` and `options.py`, so
parsing, help, shell completion and tools that read Click (e.g. Trogon) share one typed interface.
After parsing, knobs's own checks run (stems and signatures, import's rules, cross-checks), then the
job goes to the controller.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import rich_click as click
from click.core import ParameterSource
from click.shell_completion import BashComplete, CompletionItem, ZshComplete, add_completion_class

import knobs
from knobs import backends, images
from knobs.commands import COMMANDS, Command, Signature
from knobs.inputs import Inputs, Reference, resolve, resolve_reference
from knobs.options import DIALS_FLAGS, GLOBAL_PARAMS, PARAM_FILE_EXTENSIONS, is_param_file
from knobs.request import BackendArg
from mxmod_control import controller, protocol
from mxmod_control.options import Param, UsageError, resolve_nproc

DIALS_DOCS = "https://dials.github.io/documentation/programs/dials_{name}.html"


@dataclass
class Job:
    command: Command
    options: dict[str, Any]  # global options
    params: dict[str, Any]  # command parameters, with defaults
    given: set[str]  # command parameters given on the command line
    inputs: Inputs
    backend_args: list[BackendArg] = field(default_factory=list)
    reference: Reference | None = None  # reindex --reference


# --- types with completion -------------------------------------------------------------------


class InputType(click.ParamType):
    """Inputs: .expt/.refl files (or the backend's own file: mxi's .rflx), or stems. Completes the
    stems this command reads, and directories; import's images use the shell's file completion."""

    name = "input"

    def __init__(self, command: Command):
        self.command = command

    def shell_complete(self, ctx, param, incomplete):
        sig = self.command.signature
        if sig is Signature.IMAGES:
            return [CompletionItem(incomplete, type="file")]
        extensions = (".expt", ".refl") if sig.reads_reflections else (".expt",)
        own = backends.backend(
            ctx.find_root().params.get("backend") if ctx is not None else None
        ).own
        if own and sig.reads_reflections:
            # a stem reads the backend's own file (mxi's .rflx; inputs.resolve)
            extensions += (own,)
        directory, prefix = os.path.split(incomplete)
        try:
            names = sorted(os.listdir(directory or "."))
        except OSError:
            return []
        stems, dirs = set(), []
        for name in names:
            if not name.startswith(prefix):
                continue
            path = os.path.join(directory, name)
            if os.path.isdir(path):
                dirs.append(CompletionItem(path + "/", type="dir"))
            elif name.endswith(extensions):
                stems.add(os.path.join(directory, os.path.splitext(name)[0]))
        return [CompletionItem(s) for s in sorted(stems)] + dirs


class PhilType(click.ParamType):
    """`--phil KEY=VALUE` or `--phil FILE.phil`. Completes in two steps: the command's curated keys,
    full or by any component (`sigma<TAB>` → `…sigma_strong=`), then after the `=` the value:
    a choice's options (the default first), True/False, or the default when there is one."""

    name = "key=value|file.phil"

    def __init__(self, command: Command):
        self.command = command

    def convert(self, value, param, ctx):
        if is_param_file(value) or "=" in value:
            return value
        self.fail(
            f"expected KEY=VALUE or a parameter file ({', '.join(PARAM_FILE_EXTENSIONS)}), got {value!r}",
            param,
            ctx,
        )

    def shell_complete(self, ctx, param, incomplete):
        keys = _curated(self.command)
        if "=" in incomplete:
            key, _, value = incomplete.partition("=")
            matches = [k for k in keys if k == key or k.endswith("." + key)]
            if len(matches) != 1:
                return []
            return [
                CompletionItem(f"{key}={v}", help=note)
                for v, note in _values(keys[matches[0]])
                if v.startswith(value)
            ]
        if "/" in incomplete or incomplete.endswith(PARAM_FILE_EXTENSIONS):
            return [CompletionItem(incomplete, type="file")]
        hits = [
            k
            for k in keys
            if k.startswith(incomplete) or any(p.startswith(incomplete) for p in k.split("."))
        ]
        return [CompletionItem(f"{k}=") for k in hits]


def _values(entry: dict[str, Any]) -> list[tuple[str, str | None]]:
    """Completions for a key's value, the default first and marked."""
    default = entry.get("default")
    if entry["type"] == "choice":
        chosen = default if isinstance(default, list) else [default] if default else []
        options = [c for c in entry["choices"] if c in chosen] + [
            c for c in entry["choices"] if c not in chosen
        ]
        return [(c, "default" if c in chosen else None) for c in options]
    if entry["type"] == "bool":
        return [(v, "default" if v == default else None) for v in ("True", "False")]
    return [(default, "default")] if default is not None else []


def _curated(command: Command) -> dict[str, dict[str, Any]]:
    """The command's curated keys from the manifest (plain JSON: no DIALS or iotbx import)."""
    from knobs.backends.dials.curated import keys

    return keys(command.name)


def _key_line(key: str, entry: dict[str, Any]) -> str:
    """A key with its default, phil-style: a choice lists its options, `*` on the default."""
    if entry["type"] == "choice":
        default = entry.get("default")
        chosen = default if isinstance(default, list) else [default]
        return f"{key} = " + " ".join(f"*{c}" if c in chosen else c for c in entry["choices"])
    return f"{key} = {entry.get('default') if entry.get('default') is not None else 'None'}"


# zsh: a completion ending in "=" (a --phil key) gets no trailing space, so the value follows
# directly; a "key=value" completion (a --phil value) is shown as its value alone, with the shared
# "key=" as a hidden prefix (compadd/_describe -P), in one list with its descriptions ("default").
# Click's own templates add a space after every completion and show whole words.
class KnobsZsh(ZshComplete):
    source_template = (
        ZshComplete.source_template.replace(
            """    local -a response""",
            """    local -a response
    local -a values
    local prefix""",
        )
        .replace(
            """            if [[ "$descr" == "_" ]]; then
                completions+=("$key")""",
            """            if [[ "$key" == *= ]]; then
                compadd -S '' -U -- "$key"
            elif [[ "$key" == *=?* ]]; then
                prefix="${key%%%%=*}="
                if [[ "$descr" == "_" ]]; then
                    values+=("${key#*=}")
                else
                    values+=("${key#*=}":"$descr")
                fi
            elif [[ "$descr" == "_" ]]; then
                completions+=("$key")""",
        )
        .replace(
            """    if [ -n "$completions_with_descriptions" ]; then""",
            """    if [ -n "$values" ]; then
        _describe -V unsorted values -P "$prefix" -U
    fi

    if [ -n "$completions_with_descriptions" ]; then""",
        )
    )


# bash: by default "=" is a word break (COMP_WORDBREAKS), so `--phil key=val` reaches the function
# as "key", "=", "val". Rejoin them before asking knobs; and since bash then replaces only the part
# after the "=", a value completion is returned as the value alone. (With the cursor right after the
# "=", bash's current word is "=" itself: COMP_WORDS ends "key", "=", not "key", "=", "".) A key completion ending in "="
# gets no trailing space. (Users needn't change COMP_WORDBREAKS; it works either way.)
class KnobsBash(BashComplete):
    source_template = BashComplete.source_template.replace(
        """    response=$(env COMP_WORDS="${COMP_WORDS[*]}" COMP_CWORD=$COMP_CWORD""",
        """    local -a words=()
    local i w cword=0
    for ((i = 0; i < ${#COMP_WORDS[@]}; i++)); do
        w=${COMP_WORDS[i]}
        if (( i > 0 && ${#words[@]} > 0 )) && [[ $w == "=" || ${COMP_WORDS[i-1]} == "=" ]]; then
            words[${#words[@]}-1]+=$w
        else
            words+=("$w")
        fi
        (( i == COMP_CWORD )) && cword=$(( ${#words[@]} - 1 ))
    done

    response=$(env COMP_WORDS="${words[*]}" COMP_CWORD=$cword""",
    ).replace(
        """        if [[ $type == 'dir' ]]; then""",
        """        if [[ $value == *= ]]; then
            compopt -o nospace 2>/dev/null
        elif [[ $value == *=* && ${words[cword]} == *=* \
                && ( ${COMP_WORDS[COMP_CWORD]} == "=" || ${COMP_WORDS[COMP_CWORD]} != *=* ) ]]; then
            value=${value#*=}
        fi
        if [[ $type == 'dir' ]]; then""",
    )


add_completion_class(KnobsZsh, "zsh")
add_completion_class(KnobsBash, "bash")


# --- building the group from the declarations ------------------------------------------------


def _option(p: Param) -> click.Option:
    if p.off:
        return click.Option([f"{p.flag}/{p.off}"], default=p.default, help=p.help)
    if not p.takes_value:
        return click.Option([p.flag], is_flag=True, help=p.help)
    if p.repeat:
        return click.Option([p.flag], type=p.type, metavar=p.metavar, multiple=True, help=p.help)
    return click.Option([p.flag], type=p.type, metavar=p.metavar, default=p.default, help=p.help)


class KnobsCommand(click.RichCommand):
    """A command; knobs's hints for options that belong elsewhere; its help for the backend chosen."""

    def get_help(self, ctx):
        """The help for the backend given before the command (--backend; the global options are
        parsed before the command's --help): DIALS's, or another backend's in its place."""
        backend = ctx.find_root().params.get("backend") or "dials"
        if backend == "dials":
            return super().get_help(ctx)
        key = f"knobs {self.name}"
        saved = self.help, click.rich_click.OPTION_GROUPS.get(key)
        phil = next(p for p in self.params if p.name == "phil")
        saved_phil = phil.help
        self.help, phil.help = _backend_help(self.name, backend)
        click.rich_click.OPTION_GROUPS[key] = [
            {
                "name": "Command parameters",
                "options": [
                    *(p.opts[0] for p in self.params if p.name not in ("phil", "inputs")),
                    "--help",
                ],
            },
            {"name": f"Backend: {backend}", "options": ["--phil"]},
        ]
        try:
            return super().get_help(ctx)
        finally:
            self.help, phil.help = saved[0], saved_phil
            click.rich_click.OPTION_GROUPS[key] = saved[1]

    def parse_args(self, ctx, args):
        try:
            return super().parse_args(ctx, args)
        except click.NoSuchOption as e:
            flag = e.option_name
            if flag in {p.flag for p in GLOBAL_PARAMS}:
                raise click.UsageError(
                    f"{flag} is a global option; put it before the command: knobs {flag} … {self.name} …",
                    ctx,
                ) from None
            if flag in DIALS_FLAGS:
                raise click.UsageError(DIALS_FLAGS[flag].format(cmd=self.name), ctx) from None
            raise


class KnobsGroup(click.RichGroup):
    """The commands in pipeline order."""

    def list_commands(self, ctx):
        return list(self.commands)


def _backend_help(name: str, backend: str) -> tuple[str, str]:
    """A command's help text and --phil's for a backend other than DIALS (mxi, a prototype)."""
    command = COMMANDS[name]
    summary = f"{command.summary[0].upper()}{command.summary[1:]}."
    if backend == "mxi":
        from knobs.backends.mxi.runner import PROGRAMS

        module = PROGRAMS.get(name)
        if module is None:
            return f"{summary} No mxi backend yet (so far: {', '.join(PROGRAMS)}).", "Not with mxi."
        from knobs.backends.mxi import HONOURS
        from knobs.options import not_honoured

        refused = not_honoured(HONOURS | module.HONOURS)
        lines = [*module.HELP, *([f"Not with mxi yet: {', '.join(refused)}."] if refused else [])]
        return f"{summary} Backend: {module.PROGRAM}.\n\n" + "\n\n".join(lines), "Not with mxi yet."
    return summary, ""


def _phil_help(command: Command) -> str:
    keys = _curated(command)
    if not keys:
        return f"A DIALS parameter (KEY=VALUE) or parameter file; {command.name} accepts none."
    return (
        "A DIALS parameter, KEY=VALUE (short forms work when unambiguous), or a parameter file; "
        "repeatable, later wins. Keys, with their defaults:\n\n"
        + "\n\n".join(_key_line(k, e) for k, e in keys.items())
    )


def _make_command(command: Command) -> click.Command:
    def callback(inputs, phil, **values):
        ctx = click.get_current_context()
        return _job(ctx, command, inputs, phil, values)

    params = [_option(p) for p in command.params]
    params.append(
        click.Option(["--phil"], type=PhilType(command), multiple=True, help=_phil_help(command))
    )
    params.append(click.Argument(["inputs"], nargs=-1, type=InputType(command)))
    summary = f"{command.summary[0].upper()}{command.summary[1:]}. Backend: {command.program}."
    notes = []
    if command.signature.reads_experiments:
        notes.append(
            "Inputs may be stems: imported means imported.expt (and imported.refl, where read)."
        )
    notes += command.notes
    text = summary + ("\n\n" + "\n\n".join(notes) if notes else "")
    return KnobsCommand(
        command.name,
        params=params,
        callback=callback,
        help=text,
        short_help=command.summary,
        context_settings={"help_option_names": ["-h", "--help"]},
    )


# --- tools: commands that run no job (no sidecar, no outputs; global options don't apply) --------


def _no_global_options(ctx: click.Context, tool: str) -> None:
    root = ctx.find_root()
    for p in GLOBAL_PARAMS:
        if root.get_parameter_source(p.dest) is not ParameterSource.DEFAULT:
            raise click.UsageError(
                f"{p.flag} doesn't apply to knobs {tool}, which runs no job", ctx
            )


def _ls(directories: tuple[str, ...], recursive: bool) -> int:
    from knobs import ls

    _no_global_options(click.get_current_context(), "ls")
    directories = directories or (".",)
    rows = ls.walk(list(directories), recursive)
    if not rows:
        sys.stderr.write(
            f"knobs: no images in {', '.join(directories)}{' (or below)' if recursive else ''}\n"
        )
        return 0
    click.echo(ls.table(rows))
    return 0


def _ls_command() -> click.Command:
    return click.RichCommand(
        "ls",
        params=[
            click.Option(["-r", "--recursive"], is_flag=True, help="also list every subdirectory"),
            click.Argument(
                ["directories"], nargs=-1, type=click.Path(exists=True, file_okay=False)
            ),
        ],
        callback=_ls,
        help=(
            "List the image data sets in DIRECTORIES (default: the current directory): one row per "
            "template or HDF5 master, with its image range, the images present, and notes (gaps, "
            "data files missing or not fetched). An entry and its range go straight into knobs "
            "import: knobs import ENTRY --image-range FIRST,LAST."
        ),
        short_help="list image data sets: templates and HDF5 masters, with their ranges",
        context_settings={"help_option_names": ["-h", "--help"]},
    )


def _demo(sections: tuple[str, ...], colour: str, rows: int) -> int:
    from mxmod_control import demo

    _no_global_options(click.get_current_context(), "demo")
    demo.run(list(sections), demo.colour_mode(colour), rows)
    return 0


def _demo_command() -> click.Command:
    from mxmod_control.plot import MAX_ROWS, MIN_ROWS

    return click.RichCommand(
        "demo",
        params=[
            click.Option(
                ["--colour", "--color", "colour"],
                type=click.Choice(["auto", "truecolor", "256", "none"]),
                default="auto",
                show_default=True,
                help=(
                    "auto: as for everything knobs prints: on a terminal, as rich detects it "
                    "(24-bit with COLORTERM=truecolor, else 256 for a *-256color TERM); MXMOD_COLOR "
                    "(truecolor, 256, none) and NO_COLOR override"
                ),
            ),
            click.Option(
                ["--rows"],
                type=click.IntRange(MIN_ROWS, MAX_ROWS),
                default=4,
                show_default=True,
                help="the plots' height in lines",
            ),
            click.Argument(
                ["sections"], nargs=-1, type=click.Choice(["env", "glyphs", "colour", "plots"])
            ),
        ],
        callback=_demo,
        help=(
            "Show knobs's terminal output on made-up data, to check a terminal (over ssh, in tmux, in "
            "an IDE) before processing: SECTIONS env (what knobs sees of the terminal), glyphs (the "
            "characters plots use), colour, plots (sweeps of several lengths, and each kind of y "
            "axis); all by default. Reads and writes nothing."
        ),
        short_help="show plots and colours on made-up data, to check this terminal",
        context_settings={"help_option_names": ["-h", "--help"]},
    )


def _summary(records: tuple[str, ...]) -> int:
    from mxmod_control import summary

    _no_global_options(click.get_current_context(), "summary")
    from knobs.frontend import KNOBS

    if summary.run(list(records), sys.stdout, KNOBS):
        sys.stderr.write(f"knobs: no job records in {', '.join(records) or '.'}\n")
    return 0


def _summary_command() -> click.Command:
    from knobs.frontend import KNOBS
    from mxmod_control.summary import completer

    return click.RichCommand(
        "summary",
        params=[
            click.Argument(
                ["records"], nargs=-1, type=click.Path(exists=True), shell_complete=completer(KNOBS)
            )
        ],
        callback=_summary,
        help=(
            "Show the digest of finished jobs again, from their records (knobs.<command>.jsonl, with "
            "any prefix): the command line and the summary, as the job printed them. A directory "
            "stands for the records in it, in the order the jobs ran (default: the current "
            "directory). A failed or unfinished job shows its status and reason. Reads only."
        ),
        short_help="show the digest of finished jobs from their records",
        context_settings={"help_option_names": ["-h", "--help"]},
    )


def _env() -> int:
    from mxmod_control import env

    _no_global_options(click.get_current_context(), "env")
    from knobs.frontend import KNOBS

    return env.run(sys.stdout, KNOBS)


def _env_command() -> click.Command:
    return click.RichCommand(
        "env",
        params=[],
        callback=_env,
        help=(
            "Show what knobs would run with here: the machine (as a job's record has it), knobs "
            "itself (version, location, Python, the record format it writes and reads), and each "
            "backend (its version, where it's installed, whether knobs is checked with it). Runs no job."
        ),
        short_help="show the machine, knobs and the backends it would run with",
        context_settings={"help_option_names": ["-h", "--help"]},
    )


TOOLS = ("ls", "summary", "env", "demo")


def build() -> click.Group:
    group = KnobsGroup(
        "knobs",
        params=[_option(p) for p in GLOBAL_PARAMS],
        callback=lambda **_: None,
        help=(
            f"A stateless front end for diffraction data processing (knobs {knobs.__version__}). Each "
            "processing command is a step run by a backend (DIALS); a command's --help names the "
            "programs it runs."
        ),
        context_settings={"help_option_names": ["-h", "--help"]},
    )
    for command in COMMANDS.values():
        group.add_command(_make_command(command))
    group.add_command(_ls_command())
    group.add_command(_summary_command())
    group.add_command(_env_command())
    group.add_command(_demo_command())
    return group


def _panels() -> None:
    """rich-click help panels: command parameters, then the backend's panel."""
    groups = {
        "knobs": [
            {
                "name": "Global options (before the command)",
                "options": [*(p.flag for p in GLOBAL_PARAMS), "--help"],
            }
        ]
    }
    for command in COMMANDS.values():
        groups[f"knobs {command.name}"] = [
            {
                "name": "Command parameters",
                "options": [*(p.flag for p in command.params), "--help"],
            },
            {
                "name": "Backend: DIALS",
                "help": f"All DIALS parameters (more than knobs accepts): {DIALS_DOCS.format(name=command.name)}",
                "options": ["--phil"],
            },
        ]
    click.rich_click.OPTION_GROUPS = groups
    click.rich_click.COMMAND_GROUPS = {
        "knobs": [
            {"name": "Processing commands", "commands": list(COMMANDS)},
            {"name": "Tools", "commands": list(TOOLS)},
        ]
    }


_panels()
GROUP = build()


# --- after parsing: the job ------------------------------------------------------------------


class _ParseOnly(Exception):
    def __init__(self, job: Job):
        self.job = job


def _job(ctx: click.Context, command: Command, inputs: tuple, phil: tuple, values: dict) -> int:
    cwd = Path.cwd()
    params = {
        k: list(v) if isinstance(v, tuple) and _repeat(command, k) else v for k, v in values.items()
    }
    given = {k for k in values if ctx.get_parameter_source(k) is not ParameterSource.DEFAULT}
    if command.check:
        command.check(params)
    backend_args = []
    for value in phil:
        if is_param_file(value):
            path = cwd / value
            if not path.is_file():
                raise UsageError(f"--phil {value}: no such parameter file")
            if not path.read_text().strip():
                raise UsageError(f"--phil {value}: empty parameter file")
            backend_args.append(BackendArg("file", value))
        else:
            backend_args.append(BackendArg("phil", value))
    resolved = resolve(command, list(inputs), cwd, ctx.find_root().params.get("backend") or "dials")
    if command.signature is Signature.IMAGES:
        ranged = images.sweeps(resolved.images)  # each with its range (PATH:START:END[:CHUNK])
        if ranged is not None:
            images.check_sweeps(ranged, params.get("image_range"), cwd)
        else:
            images.check(images.classify(resolved.images, cwd), params.get("image_range"), cwd)
    reference = resolve_reference(params["reference"], cwd) if params.get("reference") else None
    options = dict(ctx.find_root().params)
    if options["nproc"] is not None:
        resolve_nproc(options["nproc"])
    job = Job(command, options, params, given, resolved, backend_args, reference)
    if ctx.obj and ctx.obj.get("parse_only"):
        raise _ParseOnly(job)
    from knobs.frontend import KNOBS

    return controller.run(
        message(job), cwd, KNOBS, dry_run=options["dry_run"], no_clobber=options["no_clobber"]
    )


def _repeat(command: Command, dest: str) -> bool:
    return any(p.dest == dest and p.repeat for p in command.params)


def parse(argv: Sequence[str], cwd: Path | None = None) -> Job:
    """Parse a command line into a job, without running it (for tests and tools).

    Raises click's exceptions for parsing errors and knobs's UsageError for the checks after it."""
    old = Path.cwd()
    if cwd is not None:
        os.chdir(cwd)
    try:
        GROUP.main(list(argv), prog_name="knobs", standalone_mode=False, obj={"parse_only": True})
    except _ParseOnly as p:
        return p.job
    finally:
        os.chdir(old)
    raise UsageError("no command given")


# --- the job message ----------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    return value


def message(job: Job) -> protocol.Job:
    """The job as the runner receives it: control's envelope around knobs's request."""
    options = dict(job.options)
    if options["nproc"] is not None:
        options["nproc"] = resolve_nproc(options["nproc"])
    from knobs import request

    inputs = request.Inputs(
        images=job.inputs.images,
        experiments=job.inputs.experiments,
        reflections=job.inputs.reflections,
        rflx=job.inputs.rflx,
        sets=job.inputs.sets,
    )
    content = request.Request(
        params={k: _jsonable(v) for k, v in job.params.items()},
        given=sorted(job.given),
        inputs=inputs,
        reference=list(job.reference.files) if job.reference else [],
        backend_args=list(job.backend_args),
        rflx=options["rflx"],
    )
    generic = protocol.JobOptions(
        **{k: options[k] for k in ("prefix", "outdir", "nproc", "max_memory", "verbose", "echo")}
    )
    return request.job(
        job.command.name,
        job.options.get("backend") or "dials",
        content,
        command_line=list(_ARGV),
        options=generic,
    )


# --- entry point ----------------------------------------------------------------------------


# The command line as typed, for the job record (command_line): set by main for the job it runs.
_ARGV: list[str] = []


def main(argv: Sequence[str] | None = None) -> int:
    global _ARGV
    argv = sys.argv[1:] if argv is None else list(argv)
    _ARGV = ["knobs", *argv]
    try:
        rv = GROUP.main(argv, prog_name="knobs", standalone_mode=False)
    except click.ClickException as e:
        e.show()
        return e.exit_code
    except click.exceptions.Abort:
        sys.stderr.write("Aborted!\n")
        return 1
    except UsageError as e:
        sys.stderr.write(f"knobs: error: {e}\n")
        return 2
    except controller.JobError as e:
        # one error per line; indented lines continue the one before
        for line in str(e).splitlines():
            sys.stderr.write(f"{line}\n" if line.startswith(" ") else f"knobs: error: {line}\n")
        return 2
    return rv if isinstance(rv, int) else 0


if __name__ == "__main__":
    sys.exit(main())
