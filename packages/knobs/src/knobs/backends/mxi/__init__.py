"""The mxi runner, a prototype: knobs commands run by mxi's programs.

mxi is a binary, so its programs run as subprocesses of the runner; nothing here imports DIALS.
What mxi prints drives the live display, so the versions it was checked against are listed.
"""

# mxi versions whose printed output the parsers were checked against. major.minor.
CHECKED_VERSIONS = ("1.3",)

# The advisory options every mxi program honours; a program module adds its own (HONOURS).
HONOURS = {"nproc"}
WHY = {"phil": "mxi takes no backend parameters yet", "outdir": "mxi doesn't rewrite relative image paths"}
