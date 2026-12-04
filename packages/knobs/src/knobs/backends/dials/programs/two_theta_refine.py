"""dials.two_theta_refine, as a fused command's later program (scale runs it: docs/programs.md,
scale). Not a knobs command of its own: only its hooks for the job record's results."""

PROGRAM = "dials.two_theta_refine"

# --- results ---------------------------------------------------------------------------------

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`.
INTERCEPTS: list = []  # only the saved experiments (capture.keep_saved, checked for all jobs)
LOG_MESSAGES: list = []


def capture(c, job) -> None:
    c.keep_saved()


def finish(c, job, rc) -> None:
    """The cell it refined (the crystal's recalculated cell) and its esds; one cell for all crystals
    (combine_crystal_models), so the first experiment's."""
    if rc != 0:
        return
    experiments = c.saved_as(".expt")
    if experiments is None:
        return
    from knobs.backends.dials.results import space_group

    crystal = experiments[0].crystal
    cell = crystal.get_recalculated_unit_cell()
    if cell is None:
        return
    c.result(
        {
            "results": {
                "cell_refined": [round(v, 6) for v in cell.parameters()],
                "cell_refined_esd": [
                    round(v, 7) for v in (crystal.get_recalculated_cell_parameter_sd() or [])
                ],
                "cell_refined_saved": True,
                "space_group": [space_group(crystal)],
            }
        }
    )
