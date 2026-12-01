from knobs.commands import Command, Signature

COMMAND = Command(
    name="report",
    summary="an HTML report and its JSON data, meant for the end of processing",
    signature=Signature.PAIR,
    example="knobs report integrated",
)
