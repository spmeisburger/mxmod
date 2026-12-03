"""dials.combine_experiments, as import's last program when sweeps are given with their ranges
(images.py: a dials.import each, then this into imported.expt). Not a knobs command of its own:
its hooks record what the imports found, once, for the job."""

PROGRAM = "dials.combine_experiments"

# What the hooks below rely on in DIALS, confirmed by `python -m knobs.backends.dials.check`.
INTERCEPTS: list = []  # none: the imports' results, gathered by import's hooks (c.state)
LOG_MESSAGES: list = []


def finish(c, job, rc) -> None:
    """The sweeps, stills and format classes the imports found, as one import's results."""
    got = c.state.get("imports")
    if rc != 0 or not got:
        return
    c.result(
        {
            "results": {
                "sweeps": got["sweeps"],
                "stills": got["stills"],
                "format_class": got["formats"],
            }
        }
    )
