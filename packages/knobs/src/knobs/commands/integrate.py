from knobs.commands import Command, Signature, d_min_max, report_param, resolution

COMMAND = Command(
    name="integrate",
    summary="integrate reflections",
    signature=Signature.PAIR_OR_EXPT,
    example="knobs integrate refined",
    params=(*d_min_max("for prediction"), report_param("write the integration report")),
    check=resolution,
    notes=("With experiments only, the profile model already in the .expt is used.",),
)
