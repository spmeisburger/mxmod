from knobs.commands import Command, Signature, d_min_max, report_param, resolution

COMMAND = Command(
    name="merge",
    summary="merge scaled data into merged.mtz",
    signature=Signature.PAIR,
    example="knobs merge scaled",
    params=(
        *d_min_max("of the merged data"),
        report_param("write the HTML report and its JSON data"),
    ),
    check=resolution,
)
