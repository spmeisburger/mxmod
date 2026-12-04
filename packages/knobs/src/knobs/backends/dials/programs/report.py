"""dials.report (docs/programs.md, report)."""

from knobs.backends.dials.programs import Plan

PROGRAM = "dials.report"

# Curated DIALS overrides: what users may set.
CURATED = ()

# Owned by knobs: DIALS path (or scope.*) -> the knobs option that sets it.
OWNED = {
    "output.*": "",
    "input.*": "give inputs as positional arguments",
}

# Output and file parameters deliberately left unset: neither curated nor owned.
ABSENT = ()


def plan(job) -> Plan:
    p = Plan(job, PROGRAM)
    p.inputs += p.files()
    p.set("output.html", p.output("dials.report.html"), "knobs")
    p.set("output.json", p.output("dials.report.json"), "knobs default")  # always, with the HTML
    return p
