"""An mxi program's plan: its command line, the parameters with their sources, inputs, outputs, and
what can't be done (errors) or is done only in part (notes).
A step that writes its .rflx is followed by `mxi convert`, a step of its own, writing the pair."""

from __future__ import annotations

from typing import Any

import mxmod_control.plan
from mxmod_control.outputs import place
from mxmod_control.plan import INPUT, Step
from knobs.options import DETECTED

CONVERT_LOG = "mxi_convert.log"  # mxi convert's fixed log: its lines go into the job's log instead


class Plan(mxmod_control.plan.Plan):
    def __init__(self, job: dict[str, Any], program: str):
        super().__init__(job, program)
        self.log = ""
        self.convert: Step | None = None  # mxi convert, run after the program
        self.combine: Step | None = None  # mxi combine, run before it (several inputs: symmetry)
        self.combined = ""  # combine's output, the program's input: removed after the job
        self.combine_lines: list[str] = []  # what combine printed: into the program's log
        self.rflx = ""  # the step's .rflx; removed after the conversion with --no-rflx
        self.summary_json = ""  # mxi.<program>.json, written after the conversion
        self.summary: dict | None = None  # the step's summary, read from its .rflx
        self.rflx_experiments: dict | None = None  # the .rflx's experiment list (models, scaling model)

    @property
    def inputs(self) -> list[str]:
        return self.main.inputs

    @property
    def args(self) -> list[str]:
        return self.main.words()

    def arg(self, *words: str, role: str = INPUT) -> None:
        self.main.arg(*words, role=role)

    def flag(self, flag: str, value: Any, source: str) -> None:
        """An mxi option: `--flag value`, or `--flag` alone when value is True."""
        text = "True" if value is True else str(value)
        self.main.args.append(self.param(flag, text, source, *([flag] if value is True else [flag, str(value)])))

    def given(self, flag: str, value: Any, key: str, fmt=str) -> None:
        """A command parameter passed on to mxi's flag when the user gave a value."""
        if value is not None:
            self.flag(flag, fmt(value), f"--{key.replace('_', '-')}")

    def read(self) -> str | None:
        """The step's inputs, first on its command line: the .rflx or the pair. Returns the .expt for
        the checks that read it (beside the .rflx when there is one), or None."""
        given = self.job["inputs"]
        self.main.inputs = list(given.get("rflx") or []) or [*given["experiments"], *given["reflections"]]
        for f in self.main.inputs:
            self.arg(f)
        return (given["experiments"] or [None])[0]

    def nproc(self) -> None:
        """--nproc, else the cores this job may use (machine.available): mxi counts only its CPU
        affinity, so a container's quota (docker --cpus) would have it start a thread per host core."""
        from mxmod_control import machine

        if self.options.get("nproc") is not None:
            self.flag("-j", self.options["nproc"], "--nproc")
        else:
            self.flag("-j", machine.available()[0], DETECTED)

    def via_rflx(self, stem: str) -> None:
        """The step writes its .rflx, then `mxi convert` writes the pair from it (always both:
        convert writes the experiment list beside the .rflx otherwise). STEM.rflx is kept unless
        --no-rflx. Outputs in that order, the pair first."""
        convert = Step("mxi convert")
        expt = self.output(f"{stem}.expt", convert)
        refl = self.output(f"{stem}.refl", convert)
        if self.options.get("rflx") is False:
            self.rflx = place(f"{stem}.rflx", self.options.get("prefix"), self.options.get("outdir"))
        else:
            self.rflx = self.output(f"{stem}.rflx")
        self.flag("-o", self.rflx, "knobs")
        convert.inputs = [self.rflx]
        convert.arg(self.rflx, role=INPUT)
        convert.arg("--output-expt", expt)
        convert.arg("--output-refl", refl)
        if self.options.get("nproc") is not None:
            convert.arg("-j", str(self.options["nproc"]))
        else:
            from mxmod_control import machine

            convert.arg("-j", str(machine.available()[0]))
        convert.transient.append(CONVERT_LOG)
        self.steps.append(convert)
        self.convert = convert
