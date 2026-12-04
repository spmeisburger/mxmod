"""The DIALS backend: patches, the DIALS command line, and the run."""

# DIALS versions the curated phils and owned tables were checked against, major.minor.
CHECKED_VERSIONS = ("3.30",)

# The advisory options every DIALS program honours; a program module adds its own (--nproc where
# the program has a process count; --max-memory for integrate, the one program whose work DIALS's
# memory limit shapes).
HONOURS = {"outdir", "verbose", "phil"}
WHY = {"rflx": "DIALS writes no .rflx"}
