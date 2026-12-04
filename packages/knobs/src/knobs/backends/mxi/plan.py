"""An mxi program's plan: its command line, the parameters with their sources, inputs, outputs, and
what can't be done (errors) or is done only in part (notes).
A step that writes its .rflx is followed by `mxi convert`, a step of its own, writing the pair.
Several data sets (symmetry, scale) are joined first (Plan.join)."""

from __future__ import annotations

from typing import Any

import mxmod_control.plan
from knobs.options import DETECTED
from mxmod_control.outputs import place
from mxmod_control.plan import INPUT, Step

CONVERT_LOG = "mxi_convert.log"  # mxi convert's fixed log: its lines go into the job's log instead
COMBINE_LOG = "mxi_combine.log"  # mxi combine's, likewise


class Plan(mxmod_control.plan.Plan):
    def __init__(self, job: dict[str, Any], program: str):
        super().__init__(job, program)
        self.log = ""
        self.convert: Step | None = None  # mxi convert, run after the program
        # run before it (Plan.join), each with the .rflx it writes
        self.joining: list[tuple[Step, str]] = []
        self.combine: Step | None = None  # mxi combine, the last of them
        self.combined = ""  # combine's output, the program's input
        self.joined: list[str] = []  # the data sets' .expt files, for the checks that read them
        # what they printed: into the program's log
        self.before_lines: list[tuple[Step, list[str]]] = []
        self.rflx = ""  # the step's .rflx; removed after the conversion with --no-rflx
        self.summary_json = ""  # mxi.<program>.json, written after the conversion
        self.summary: dict | None = None  # the step's summary, read from its .rflx
        # the .rflx's experiment list (models, scaling model)
        self.rflx_experiments: dict | None = None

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
        self.main.args.append(
            self.param(flag, text, source, *([flag] if value is True else [flag, str(value)]))
        )

    def given(self, flag: str, value: Any, key: str, fmt=str) -> None:
        """A command parameter passed on to mxi's flag when the user gave a value."""
        if value is not None:
            self.flag(flag, fmt(value), f"--{key.replace('_', '-')}")

    def read(self) -> str | None:
        """The step's inputs, first on its command line: the .rflx or the pair. Returns the .expt for
        the checks that read it (beside the .rflx when there is one), or None."""
        given = self.job["inputs"]
        self.main.inputs = list(given.get("rflx") or []) or [
            *given["experiments"],
            *given["reflections"],
        ]
        for f in self.main.inputs:
            self.arg(f)
        return (given["experiments"] or [None])[0]

    def _threads(self) -> str:
        from mxmod_control import machine

        nproc = self.options.get("nproc")
        return str(nproc if nproc is not None else machine.available()[0])

    def join(self) -> bool:
        """Several data sets in, one file for the program: `mxi combine` joins their .rflx files, a
        pair without one converted first (`mxi convert`: combine reads only mxi's own files). The
        converted files and the combined one are intermediates, removed after the job. False, with
        nothing planned, for one data set."""
        given = self.job["inputs"]
        own = {r[: -len(".rflx")]: r for r in given.get("rflx") or []}
        reflections = {r[: -len(".refl")]: r for r in given["reflections"]}
        sets: list[tuple[str | None, str | None, str | None]] = []  # (.expt, .rflx, .refl)
        for e in given["experiments"]:
            stem = e[: -len(".expt")]
            if stem in own:
                sets.append((e, own.pop(stem), None))
                reflections.pop(stem, None)
            else:
                sets.append((e, None, reflections.pop(stem, None)))
        # files named, stems differing: paired in the order given, as DIALS pairs them
        unpaired = [i for i, (_, rflx, refl) in enumerate(sets) if not rflx and not refl]
        if len(unpaired) == len(reflections):
            for i, refl in zip(unpaired, reflections.values(), strict=True):
                sets[i] = (sets[i][0], None, refl)
        sets += [(None, r, None) for r in own.values()]
        if len(sets) < 2:
            return False
        prefix, outdir = self.options.get("prefix"), self.options.get("outdir")
        files = []
        for i, (expt, rflx, refl) in enumerate(sets):
            if rflx:
                files.append(rflx)
                continue
            if expt is None or refl is None:
                self.errors.append(f"{expt}: no reflections file to pair with it for mxi combine")
                continue
            out = place(f"mxi.converted.{i + 1}.rflx", prefix, outdir)
            convert = self.before("mxi convert", [expt, refl])
            convert.arg(expt, role=INPUT)
            convert.arg(refl, role=INPUT)
            convert.arg("-o", out)
            convert.arg("-j", self._threads())
            convert.transient += [out, CONVERT_LOG]
            self.joining.append((convert, out))
            files.append(out)
        self.combined = place("mxi.combined.rflx", prefix, outdir)
        combine = self.before("mxi combine", files)
        for f in files:
            combine.arg(f, role=INPUT)
        combine.arg("-o", self.combined)
        combine.arg("-j", self._threads())
        combine.transient += [self.combined, COMBINE_LOG]
        self.joining.append((combine, self.combined))
        self.combine = combine
        self.joined = [e for e, _, _ in sets if e]
        self.files_read = [
            f for e, rflx, refl in sets for f in ([rflx] if rflx else [e, refl]) if f
        ]
        self.main.inputs = [self.combined]
        self.arg(self.combined)
        return True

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
            self.rflx = place(
                f"{stem}.rflx", self.options.get("prefix"), self.options.get("outdir")
            )
        else:
            self.rflx = self.output(f"{stem}.rflx")
        self.flag("-o", self.rflx, "knobs")
        convert.inputs = [self.rflx]
        convert.arg(self.rflx, role=INPUT)
        convert.arg("--output-expt", expt)
        convert.arg("--output-refl", refl)
        convert.arg("-j", self._threads())
        convert.transient.append(CONVERT_LOG)
        self.steps.append(convert)
        self.convert = convert
