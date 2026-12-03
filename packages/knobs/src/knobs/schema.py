"""knobs's results schema, each command's keys (their meanings and units: docs/results.md), as the
controller fills them (mxmod_control.schema)."""

from __future__ import annotations

from mxmod_control.schema import ONCE, REFINED, RESULTS, Schema

TABLE1 = {"table1": ONCE}

SCHEMA: Schema = {
    "import": {
        RESULTS: {"sweeps": ONCE, "stills": ONCE, "format_class": ONCE},
    },
    "find_spots": {
        RESULTS: {"n_spots": ONCE, "per_image": ONCE},
    },
    "generate_mask": {RESULTS: {}},
    "index": {
        RESULTS: {
            "cell": ONCE, "space_group": ONCE, "n_indexed": ONCE, "n_unindexed": ONCE, "pct_indexed": ONCE,
            "d_min": ONCE, "rmsd": ONCE, "macro_cycles": ONCE, "pct_indexed_by_image": ONCE,
            "max_cell": ONCE, "search_d_min": ONCE,
        },
    },
    "refine": {
        RESULTS: {
            "cell": ONCE, "cell_esd": ONCE, "space_group": ONCE, "beam_centre": ONCE, "rmsd": ONCE,
            "cell_volume_change": ONCE, "cell_volume_by_image": ONCE, "residuals_by_image": ONCE,
        },
    },
    "integrate": {
        RESULTS: {
            "integration": ONCE, "i_over_sigma_by_image": ONCE, "beam_centre": ONCE,
            "sigma_m": ONCE, "sigma_b": ONCE,
        },
    },
    "symmetry": {
        RESULTS: {
            "laue_group": ONCE, "mx_group": ONCE, "likelihood": ONCE, "confidence": ONCE,
            "reindex": ONCE, "n_ref": ONCE, "d_min": ONCE, "cc_unrelated": ONCE, "e_cc": ONCE,
            # REFINED: after dials.reindex against a reference
            "space_group": REFINED, "cell": REFINED, "enantiomorph": REFINED, "absences": ONCE, "subgroup_scores": ONCE,
            "reference": ONCE,
        },
    },
    "scale": {
        RESULTS: {
            **TABLE1, "table1_cut": ONCE, "d_min_suggested": ONCE, "cc_half_limit": ONCE, "scale_by_image": ONCE,
            "error_model": ONCE, "cell_refined": ONCE, "cell_refined_esd": ONCE, "space_group": ONCE,
            "cell_refined_saved": ONCE,
        },
    },
    "merge": {RESULTS: dict(TABLE1)},
    "export": {RESULTS: {}},
    "reindex": {RESULTS: {"reference": ONCE}},
    "report": {RESULTS: {}},
}  # fmt: skip


