"""dials.find_spots (docs/programs.md, find_spots)."""

from knobs.backends.dials.programs import Plan, check_untrusted

PROGRAM = "dials.find_spots"
HONOURS = {"nproc"}  # beyond what every DIALS program honours

# Curated DIALS overrides: what users may set.
CURATED = (
    "spotfinder.threshold.algorithm",
    "spotfinder.threshold.dispersion.sigma_strong",
    "spotfinder.threshold.dispersion.sigma_background",
    "spotfinder.threshold.dispersion.min_local",
    "spotfinder.threshold.dispersion.kernel_size",
    "spotfinder.threshold.dispersion.global_threshold",
    "spotfinder.threshold.dispersion.gain",
    "spotfinder.filter.ice_rings.filter",
    "spotfinder.filter.d_min",
    "spotfinder.filter.d_max",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
NPROC = "spotfinder.mp.nproc"  # the exact path --nproc sets (checked by the DIALS check)
OWNED = {
    "output.*": "",
    "output.shoeboxes": "--no-shoeboxes",
    "input.*": "give inputs as positional arguments",
    "spotfinder.mp.*": "--nproc",
    "spotfinder.lookup.mask": "the mask comes from the .expt",
    "spotfinder.filter.min_spot_size": "--min-spot-size",
    "spotfinder.filter.max_spot_size": "--max-spot-size",
    "spotfinder.filter.max_separation": "--max-separation",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    p.inputs += p.files()
    p.errors += check_untrusted(job["inputs"]["experiments"][0], "find spots")
    # the pair, as every step before integrate writes: index then takes one stem (strong), the
    # experiments find_spots read, mask included
    p.set("output.experiments", p.output("strong.expt"), "knobs")
    p.set("output.reflections", p.output("strong.refl"), "knobs")
    p.set("output.log", p.output("dials.find_spots.log"), "knobs")
    p.command_param("spotfinder.filter.min_spot_size", "min_spot_size")
    p.command_param("spotfinder.filter.max_spot_size", "max_spot_size")
    # mxi's 0 turns the filter off; DIALS's off is None
    p.command_param(
        "spotfinder.filter.max_separation", "max_separation", convert=lambda d: d or None
    )
    if job["params"]["no_shoeboxes"]:
        p.set("output.shoeboxes", False, "--no-shoeboxes")
    p.nproc(NPROC)
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [
    ("dials.command_line.find_spots", "do_spotfinding"),
    ("dials.algorithms.spot_finding.per_image_analysis", "stats_per_image"),
]
LOG_MESSAGES = [
    ("dials.algorithms.spot_finding.finder", "strong pixels on image"),
    ("dials.algorithms.spot_finding.finder", "Setting chunksize="),
    ("dials.algorithms.spot_finding.finder", " Using multiprocessing with"),
    ("dials.algorithms.spot_finding.finder", "Extracted "),
    ("dials.algorithms.spot_finding.finder", "spots with size <"),
    ("dials.algorithms.spot_finding.finder", "spots with size >"),
    ("dials.algorithms.spot_finding.factory", "spots by"),
]


def capture(c, job) -> None:
    """Progress from the per-image log lines; procs and the spot filter from the log; the strong
    spots per image (stats_per_image, as dials.spot_counts_per_image) from the table in memory."""
    s = c.state
    s.update(images=0, done=0, filter={})

    def before(experiments, params):
        imagesets = []
        for e in experiments:
            if not any(e.imageset is i for i in imagesets):
                imagesets.append(e.imageset)
        s["images"] = sum(len(i) for i in imagesets)

    def image_done(m, record):
        s["done"] += 1
        c.progress(f"image {s['done']}/{s['images']}" if s["images"] else f"image {m.group(2)}")

    def procs(m, record):
        s["procs"] = int(m.group(1))
        chunk = f", chunks of {s['chunksize']} images" if "chunksize" in s else ""
        c.milestone(f"{s['procs']} processes{chunk}")

    c.tap(r"^Found (\d+) strong pixels on image (\d+)", image_done)
    c.tap(r"^Setting chunksize=(\d+)", lambda m, r: s.__setitem__("chunksize", int(m.group(1))))
    c.tap(r"^ Using multiprocessing with (\d+) parallel job", procs)
    c.tap(
        r"^\s*Extracted (\d+) spots",
        lambda m, r: s["filter"].__setitem__("extracted", int(m.group(1))),
    )
    c.tap(
        r"^Removed (\d+) spots with size < (\d+)",
        lambda m, r: s["filter"].__setitem__("removed_small", int(m.group(1))),
    )
    c.tap(
        r"^Removed (\d+) spots with size > (\d+)",
        lambda m, r: s["filter"].__setitem__("removed_large", int(m.group(1))),
    )
    c.tap(
        r"^Filtered (\d+) of (\d+) spots by (.+)",
        lambda m, r: (
            s["filter"]
            .setdefault("filtered", {})
            .__setitem__(m.group(3).strip(), [int(m.group(1)), int(m.group(2))])
        ),
    )

    def found(result, experiments, params):
        reflections = result[1] if isinstance(result, tuple) else result
        s["results"] = _per_image(experiments, reflections)

    _wrap_with_before(c, "dials.command_line.find_spots", "do_spotfinding", before, found)


def finish(c, job, rc) -> None:
    s = c.state
    if rc != 0 or "results" not in s:
        return
    dials = {"spot_filter": s["filter"]}
    for key in ("procs", "chunksize"):
        if key in s:
            dials[key] = s[key]
    c.result({"results": s["results"], "dials": dials})


def _wrap_with_before(c, module, attr, before, after) -> None:
    import importlib

    mod = importlib.import_module(module)
    original = getattr(mod, attr)

    def call(*args, **kwargs):
        c.guard(f"{module}.{attr} (before)", before, *args, **kwargs)
        result = original(*args, **kwargs)
        c.guard(f"{module}.{attr}", after, result, *args, **kwargs)
        return result

    call.__wrapped__ = original
    setattr(mod, attr, call)


def _per_image(experiments, reflections) -> dict:
    """Spots per image for each sweep (imageset), binned: all, away from ice rings, and the
    estimated resolution (per_image_analysis.stats_per_image)."""
    from dials.algorithms.spot_finding import per_image_analysis

    from knobs.results import binned

    sweeps = []
    seen = []
    for i, e in enumerate(experiments):
        if any(e.imageset is s for s in seen) or e.scan is None or e.scan.is_still():
            continue
        seen.append(e.imageset)
        refl = reflections.select(reflections["id"] == i)
        refl.centroid_px_to_mm([e])
        refl.map_centroids_to_reciprocal_space([e])
        stats = per_image_analysis.stats_per_image(e, refl, resolution_analysis=True)
        first, osc = e.scan.get_image_range()[0], e.scan.get_oscillation()[1]
        d_min = [v if v and v > 0 else None for v in stats.estimated_d_min]
        sweeps.append(
            {
                "spots": binned(stats.n_spots_total, first, osc=osc),
                "spots_no_ice": binned(stats.n_spots_no_ice, first, osc=osc),
                "d_min": binned(d_min, first, digits=3, osc=osc),
            }
        )
    return {"n_spots": len(reflections), "per_image": sweeps}
