"""dials.import (docs/programs.md, import)."""

import os
from pathlib import Path

from knobs import images as image_inputs
from knobs.backends.dials.programs import Plan

PROGRAM = "dials.import"

# Curated DIALS overrides: what users may set.
CURATED = (
    "geometry.beam.wavelength",
    "geometry.detector.fast_slow_beam_centre",
    "geometry.detector.distance",
    "geometry.detector.panel.trusted_range",
    "geometry.scan.oscillation",
    "geometry.goniometer.axis",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.experiments": "",
    "output.log": "",
    "input.*": "give inputs as positional arguments",
    "geometry.scan.image_range": "--image-range",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ("output.compact",)


def plan(job) -> Plan:
    given = image_inputs.sweeps(job["inputs"]["images"])
    if given is not None:
        return _sweeps(job, given)
    p = Plan(job, PROGRAM)
    imgs = image_inputs.classify(job["inputs"]["images"], Path.cwd())
    image_range = job["params"]["image_range"]
    source = "--image-range"
    if imgs.data_files:
        from knobs.hdf5 import RangeError, derive

        try:
            image_range = derive(imgs.masters, imgs.data_files)
            source = "listed data files"
        except (RangeError, OSError) as e:
            p.errors.append(str(e))

    # templates by name, masters and listed files as positional arguments; data files aren't passed
    p.inputs += imgs.masters + imgs.files
    for template in imgs.templates:
        p.set("input.template", template, "inputs")
    if image_range:
        p.set("geometry.scan.image_range", image_range, source)
    p.set("output.experiments", p.output("imported.expt"), "knobs")
    p.set("output.log", p.output("dials.import.log"), "knobs")

    p.files_read = (
        image_inputs.files_for(imgs, image_range) if image_range or not imgs.templates else None
    )
    if image_range and imgs.masters and not imgs.data_files:
        # the data files a range reads: recorded, and a hole from a missing one refused
        from knobs.hdf5 import RangeError, covering

        for master in imgs.masters:
            try:
                p.files_read += covering(master, *image_range)
            except (RangeError, OSError) as e:
                p.errors.append(str(e))
    given = imgs.templates + imgs.masters + imgs.files
    p.keep_absolute = [g for g in given if os.path.isabs(g)]
    if any(os.path.isabs(f) for f in imgs.files):
        # dials.import stores a listed sequence as a template
        from dxtbx.sequence_filenames import template_regex

        p.keep_absolute += [template_regex(f)[0] for f in imgs.files if os.path.isabs(f)]
    return p


def _sweeps(job, given: list[image_inputs.Sweep]) -> Plan:
    """Each sweep with its own range (PATH:START:END[:CHUNK]): a dials.import each, into a temporary
    experiments file, then dials.combine_experiments into imported.expt, one crystal's sweeps
    (dials.import has one image_range; xia2 imports each sweep apart too). The user's --phil values
    go to every import; the imports' logs are joined into dials.import.log after the job. One sweep:
    one dials.import with its range, into imported.expt (nothing to combine)."""
    from knobs.hdf5 import RangeError, covering
    from mxmod_control.outputs import place
    from mxmod_control.plan import INPUT

    p = Plan(job, PROGRAM)
    prefix, outdir = p.options.get("prefix"), p.options.get("outdir")
    parts, logs, read = [], [], []
    one = len(given) == 1
    for i, sweep in enumerate(given, 1):
        if one:  # the job's own outputs
            part, log = p.output("imported.expt"), p.output("dials.import.log")
        else:
            part, log = (
                place(f"imported.{i}.expt", prefix, outdir),
                place(f"dials.import.{i}.log", prefix, outdir),
            )
        template = "#" in os.path.basename(sweep.path)
        rng = f"{sweep.first},{sweep.last}"
        if i == 1:  # the main program: its arguments ordered by Plan.finish
            s = p.main
            if template:
                p.set("input.template", sweep.path, "inputs")
            else:
                p.inputs.append(sweep.path)
            p.set("geometry.scan.image_range", (sweep.first, sweep.last), "inputs")
            p.set("output.experiments", part, "knobs")
            p.set("output.log", log, "knobs")
        else:
            s = p.step(PROGRAM)
            if template:
                s.arg(f"input.template={sweep.path}", role=INPUT, shown=f"template={sweep.path}")
            else:
                s.arg(sweep.path, role=INPUT)
            s.arg(f"geometry.scan.image_range={rng}", role=INPUT, shown=f"image_range={rng}")
            s.arg(f"output.experiments={part}")
            s.arg(f"output.log={log}")
            p.also_user.append(s)
        s.inputs = [sweep.path]
        if not one:
            s.transient += [part, log]
        parts.append(part)
        logs.append(log)
        if template:
            read += [
                image_inputs.template_file(sweep.path, n)
                for n in range(sweep.first, sweep.last + 1)
            ]
        else:  # the data files the range reads: recorded, and a hole from a missing one refused
            read.append(sweep.path)
            try:
                read += [f for f in covering(sweep.path, sweep.first, sweep.last) if f not in read]
            except (RangeError, OSError) as e:
                p.errors.append(str(e))
    p.files_read = read
    p.keep_absolute = [s.path for s in given if os.path.isabs(s.path)]
    if one:
        return p
    joined = p.output("dials.import.log")  # the imports' logs, joined after the job
    combine = p.step("dials.combine_experiments", parts)
    for part in parts:
        combine.arg(part, role=INPUT)
    combine.arg(f"output.experiments_filename={p.output('imported.expt', combine)}")
    combine.arg(f"output.log={p.output('dials.combine_experiments.log', combine)}")
    p.temporary = parts + logs
    p.joined_logs = (joined, logs)
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [("dials.command_line.dials_import", "do_import")]
LOG_MESSAGES = []


def capture(c, job) -> None:
    """The experiments do_import returns: sweeps and stills, images, and the format class, which no
    output file records. Sweeps given with their ranges are imported one by one: their results are
    gathered (c.state) and recorded once, with dials.combine_experiments (its hooks)."""
    if c.state.get("import wrapped"):  # the next sweep's import: wrapped already
        return
    c.state["import wrapped"] = True
    given = image_inputs.sweeps(job["inputs"]["images"])
    # several sweeps: recorded with combine_experiments
    ranged = given is not None and len(given) > 1

    def imported(experiments, *args, **kwargs):
        from dxtbx.imageset import ImageSequence

        sweeps, stills, formats, seen = [], 0, [], []
        for e in experiments:
            if any(e.imageset is s for s in seen):
                continue
            seen.append(e.imageset)
            fmt = e.imageset.get_format_class()
            name = getattr(fmt, "__name__", str(fmt))
            if name not in formats:
                formats.append(name)
            if isinstance(e.imageset, ImageSequence) and not e.imageset.get_scan().is_still():
                first, last = e.imageset.get_scan().get_image_range()
                sweeps.append({"first": first, "last": last, "images": last - first + 1})
            else:
                stills += len(e.imageset)
        if ranged:
            got = c.state.setdefault("imports", {"sweeps": [], "stills": 0, "formats": []})
            got["sweeps"] += sweeps
            got["stills"] += stills
            got["formats"] += [f for f in formats if f not in got["formats"]]
            return
        c.result({"results": {"sweeps": sweeps, "stills": stills, "format_class": formats}})

    c.wrap("dials.command_line.dials_import", "do_import", imported)
