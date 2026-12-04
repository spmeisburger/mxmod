"""The mxi runner, a prototype: knobs commands run by mxi's programs.

mxi is a binary, so its programs run as subprocesses of the runner; nothing here imports DIALS.
What mxi prints drives the live display, so the versions it was checked against are listed.
"""

# mxi releases whose options and printed output knobs was checked against: exact releases, as mxi
# changes options within a minor version (1.3.5 renamed index's)
CHECKED_VERSIONS = ("1.3.5",)

# The advisory options every mxi program honours; a program module adds its own (HONOURS).
HONOURS = {"nproc", "outdir"}
WHY = {"phil": "mxi takes no backend parameters yet"}
