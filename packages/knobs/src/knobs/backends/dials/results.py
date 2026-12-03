"""Helpers for the program modules' result hooks: binning per-image series, crystal models,
table 1. Keys are knobs's own (docs/results.md)."""

from __future__ import annotations

from typing import Any

from knobs.results import BIN_DEGREES, MAX_BINS, MIN_BINS, binned  # noqa: F401 (re-exported)


def counts_per_image(z, first_array_index: int, n: int) -> list[int]:
    """Counts of reflections per image from their z (image) centroids, for an image range starting
    at array index first_array_index (scan.get_array_range()[0])."""
    import numpy as np

    i = np.floor(np.asarray(z)).astype(int) - first_array_index
    i = i[(i >= 0) & (i < n)]
    return np.bincount(i, minlength=n)[:n].tolist()


def cell(crystal) -> list[float]:
    return [round(v, 4) for v in crystal.get_unit_cell().parameters()]


def space_group(crystal) -> str:
    return str(crystal.get_space_group().info())


def imageset_scans(experiments) -> list:
    """The scan of each distinct imageset, in imageset order (reflections' imageset_id)."""
    seen, scans = [], []
    for e in experiments:
        if not any(e.imageset is s for s in seen):
            seen.append(e.imageset)
            scans.append(e.scan)
    return scans


def beam_centre(experiment) -> list[float] | None:
    """The beam centre on the detector, mm (ISPyB's refinedXBeam, refinedYBeam)."""
    try:
        _, (x, y) = experiment.detector.get_ray_intersection(experiment.beam.get_s0())
        return [round(x, 3), round(y, 3)]
    except Exception:
        return None


# DIALS's table-1 labels (report.analysis.table_1_stats) -> knobs's keys
TABLE1_KEYS = {
    "Low resolution limit": "d_max",
    "High resolution limit": "d_min",
    "Completeness": "completeness",
    "Multiplicity": "multiplicity",
    "I/sigma": "i_over_sigma",
    "Rmerge(I)": "r_merge",
    "Rmerge(I+/-)": "r_merge_pm",
    "Rmeas(I)": "r_meas",
    "Rmeas(I+/-)": "r_meas_pm",
    "Rpim(I)": "r_pim",
    "Rpim(I+/-)": "r_pim_pm",
    "CC half": "cc_half",
    "Anomalous completeness": "anom_completeness",
    "Anomalous multiplicity": "anom_multiplicity",
    "Anomalous correlation": "cc_anom",
    "Anomalous slope": "anom_slope",
    "dF/F": "df_f",
    "dI/s(dI)": "di_sigdi",
    "Partial bias": "partial_bias",
    "Wilson B factor": "wilson_b",
    "Rsplit(I)": "r_split",
    "Total observations": "n_obs",
    "Total unique": "n_unique",
}
SHELLS = ("overall", "low", "high")


def table1(stats: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """table_1_stats's dict (label -> (overall, low, high)) as {shell: {key: value}}."""
    out: dict[str, dict[str, Any]] = {s: {} for s in SHELLS}
    for label, values in stats.items():
        key = TABLE1_KEYS.get(label)
        if key is None:
            continue
        values = list(values) + [None] * (3 - len(values))
        for shell, v in zip(SHELLS, values):
            if v is not None:
                out[shell][key] = round(float(v), 6) if not isinstance(v, int) else v
    return out


def capture_table1(c) -> None:
    """Wrap report.analysis.table_1_stats (scale and merge log table 1 through it): keep the full
    statistics (overall, low, high) and, when DIALS also computed them cut at a suggested limit,
    the cut ones."""

    def computed(
        result, merging, anomalous=None, selected=None, selected_anomalous=None, Wilson_B_iso=None
    ):
        from dials.report import analysis

        original = analysis.table_1_stats.__wrapped__
        # merge passes the Wilson B (mmtbx's wilson_scaling, iso_b_wilson): keep it
        c.state["table1"] = table1(original(merging, anomalous, Wilson_B_iso=Wilson_B_iso))
        c.state["table1_cut"] = (
            table1(original(selected, selected_anomalous)) if selected is not None else None
        )

    c.wrap("dials.report.analysis", "table_1_stats", computed)
