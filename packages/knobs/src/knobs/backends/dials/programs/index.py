"""dials.index (docs/programs.md, index)."""

from knobs.backends.dials.programs import Plan, check_space_group, check_unit_cell

PROGRAM = "dials.index"
HONOURS = {"nproc"}  # beyond what every DIALS program honours

# Curated DIALS overrides: what users may set.
CURATED = (
    "indexing.method",
    "indexing.index_assignment.simple.hkl_tolerance",
    "indexing.refinement_protocol.n_macro_cycles",
    "indexing.refinement_protocol.d_min_start",
    "indexing.min_cell",
    "indexing.max_cell_estimation.filter_ice",
    "indexing.fft3d.reciprocal_space_grid.n_points",
    "indexing.fft3d.reciprocal_space_grid.d_min",
    "refinement.parameterisation.detector.fix",
    "refinement.parameterisation.beam.fix",
    "refinement.parameterisation.crystal.fix",
    "refinement.reflections.outlier.algorithm",
    "refinement.reflections.close_to_spindle_cutoff",
    "refinement.reflections.reflections_per_degree",
)

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
NPROC = "indexing.nproc"  # the exact path --nproc sets (checked by the DIALS check)
OWNED = {
    "output.*": "",
    "input.*": "give inputs as positional arguments",
    "indexing.nproc": "--nproc",
    "indexing.known_symmetry.space_group": "--space-group",
    "indexing.known_symmetry.unit_cell": "--known-cell",
    "indexing.max_cell": "--max-cell",
    "indexing.joint_indexing": "",  # always joint: one file is one sample
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = (
    "indexing.ffbidx.simple_data_filename",
    "refinement.refinery.log",
)


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    params = job["params"]
    p.inputs += p.files()
    if params["space_group"] is not None:
        p.errors += check_space_group(params["space_group"], "--space-group")
    if params["known_cell"] is not None:
        p.errors += check_unit_cell(params["known_cell"], "--known-cell")
    p.command_param("indexing.known_symmetry.space_group", "space_group")
    p.command_param("indexing.known_symmetry.unit_cell", "known_cell")
    p.command_param("indexing.max_cell", "max_cell")
    # one file is one sample: its sweeps are one crystal's, indexed together
    # (DIALS refuses to guess with several; with one, joint indexing changes nothing). Crystals are
    # indexed in files of their own, and combined at symmetry.
    p.set("indexing.joint_indexing", True, "knobs")
    p.nproc(NPROC)
    p.set("output.experiments", p.output("indexed.expt"), "knobs")
    p.set("output.reflections", p.output("indexed.refl"), "knobs")
    p.set("output.log", p.output("dials.index.log"), "knobs")
    return p


# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`: the
# functions they wrap, and text of the log messages they match (in the modules that log them).
INTERCEPTS = [
    ("dials.algorithms.refinement.refiner", "Refiner.calc_exp_rmsd_table"),
    ("dials.algorithms.indexing.indexer", "Indexer.show_experiments"),
]
LOG_MESSAGES = [("dials.algorithms.indexing.indexer", "Found max_cell: %.1f Angstrom")]


def capture(c, job) -> None:
    """Each macro-cycle (Indexer.show_experiments, called with the refined models and the
    unindexed reflections) as a milestone line; the last cycle's values as the result, with %
    indexed by image; max_cell from the log."""
    s = c.state
    s.update(cycles=0, rmsd=None)

    def rmsds(result, refiner):
        _header, rows = result
        s["rmsd"] = rmsd_rows(rows)

    def shown(result, indexer, experiments, reflections, d_min=None, unindexed_reflections=None):
        if unindexed_reflections is None:
            return  # the models before refinement; the cycle is reported after it
        s["cycles"] += 1
        cycle = _cycle(experiments, reflections, unindexed_reflections, d_min)
        cycle["rmsd"] = s["rmsd"]
        s["last"] = cycle
        s["last_tables"] = (experiments, reflections, unindexed_reflections, d_min)
        for row in _rows(s["cycles"], cycle):
            c.milestone(row, CYCLE_HEADER, "index.cycles")

    c.wrap("dials.algorithms.refinement.refiner", "Refiner.calc_exp_rmsd_table", rmsds)
    c.wrap("dials.algorithms.indexing.indexer", "Indexer.show_experiments", shown)
    c.tap(
        r"^Found max_cell: ([\d.]+) Angstrom",
        lambda m, r: s.__setitem__("max_cell", float(m.group(1))),
    )


def finish(c, job, rc) -> None:
    s = c.state
    if rc != 0 or "last" not in s:
        return
    last = dict(s["last"])
    last["macro_cycles"] = s["cycles"]
    last["pct_indexed_by_image"] = c.guard("% indexed by image", _by_image, *s["last_tables"]) or []
    if "max_cell" in s:
        last["max_cell"] = s["max_cell"]
    c.result({"results": last})


def rmsd_rows(rows) -> list[dict]:
    """Refiner.calc_exp_rmsd_table's rows ([exp id, nref, x px, y px, z images], as text) as data."""
    return [
        {
            "x": round(float(r[2]), 4),
            "y": round(float(r[3]), 4),
            "z": round(float(r[4]), 4),
            "n_ref": int(float(r[1])),
        }
        for r in rows
        if len(r) >= 5
    ]


def _cycle(experiments, reflections, unindexed, d_min) -> dict:
    from knobs.backends.dials.results import cell, space_group

    reflections, unindexed = _within(reflections, d_min), _within(unindexed, d_min)
    n_indexed = reflections.get_flags(reflections.flags.indexed).count(True)
    n_unindexed = len(reflections) - n_indexed + len(unindexed)
    total = n_indexed + n_unindexed
    return {
        "d_min": round(d_min, 3) if d_min else None,
        "cell": [cell(e.crystal) for e in experiments],
        "space_group": [space_group(e.crystal) for e in experiments],
        "n_indexed": n_indexed,
        "n_unindexed": n_unindexed,
        "pct_indexed": round(100 * n_indexed / total, 2) if total else None,
    }


def _within(reflections, d_min):
    if d_min is None or reflections is None or not len(reflections):
        return reflections
    return reflections.select(1 / reflections["rlp"].norms() > d_min)


# the live table of macro-cycles: a row per cycle, and per lattice when there are several (the
# cycle's d_min and % indexed on its first row only); no cycle number: rows count the cycles
CYCLE_FORMAT = "{:>5}  {:<10} {:>6} {:>6} {:>6} {:>5} {:>5} {:>5}  {:>7}  {:>5}  {:>5}  {:>5}"
CYCLE_HEADER = CYCLE_FORMAT.format(
    "d_min", "lattice", "a", "b", "c", "α", "β", "γ", "indexed", "x px", "y px", "z img"
)


def _rows(n: int, cycle: dict) -> list[str]:
    rmsd = cycle.get("rmsd") or []
    rows = []
    for i, (group, cell) in enumerate(zip(cycle["space_group"], cycle["cell"])):
        first = i == 0
        r = rmsd[i] if i < len(rmsd) else None
        rows.append(
            CYCLE_FORMAT.format(
                f"{cycle['d_min']:.2f}" if first and cycle["d_min"] else "",
                group,
                *(f"{v:.2f}" for v in cell[:3]),
                *(f"{v:.1f}" for v in cell[3:]),
                f"{cycle['pct_indexed']:.1f}%"
                if first and cycle["pct_indexed"] is not None
                else "",
                *((f"{r['x']:.2f}", f"{r['y']:.2f}", f"{r['z']:.2f}") if r else ("", "", "")),
            ).rstrip()
        )
    return rows


def _by_image(experiments, reflections, unindexed, d_min) -> list:
    """% indexed by image, per sweep (imageset), binned: indexed / (indexed + unindexed)."""
    from knobs.backends.dials.results import counts_per_image, imageset_scans
    from knobs.results import binned

    reflections, unindexed = _within(reflections, d_min), _within(unindexed, d_min)
    out = []
    for i, scan in enumerate(imageset_scans(experiments)):
        if scan is None or scan.is_still():
            continue
        start, end = scan.get_array_range()
        n = end - start
        sel = reflections["imageset_id"] == i
        r = reflections.select(sel)
        indexed = r.select(r.get_flags(r.flags.indexed))
        u = (
            unindexed.select(unindexed["imageset_id"] == i)
            if unindexed is not None and len(unindexed)
            else None
        )
        idx = counts_per_image(indexed["xyzobs.px.value"].parts()[2], start, n)
        tot = counts_per_image(r["xyzobs.px.value"].parts()[2], start, n)
        if u is not None:
            tot = [
                a + b
                for a, b in zip(tot, counts_per_image(u["xyzobs.px.value"].parts()[2], start, n))
            ]
        first = scan.get_image_range()[0]
        out.append(
            binned(
                [100 * a / b if b else None for a, b in zip(idx, tot)],
                first,
                digits=2,
                osc=scan.get_oscillation()[1],
            )
        )
    return out
