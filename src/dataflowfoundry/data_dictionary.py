"""Render docs/data-dictionary.md from the source contracts."""

from dataflowfoundry.contracts import CONTRACT_VERSION, ENTITIES, SUPPORTED_VERSIONS, Field

HEADER = f"""# Source data dictionary

Generated from `src/dataflowfoundry/contracts.py` (contract version {CONTRACT_VERSION}) with
`python -m dataflowfoundry data-dictionary`. Do not edit by hand.

Each delivery folder is named for a business date and holds the files below plus `manifest.json`
(row count, size and SHA-256 per file). A file is absent when it has no rows that day. Rows are
versions: a changed record is delivered again with a later `updated_at`.

The manifest names the contract version it follows. Versions accepted:
{", ".join(map(str, SUPPORTED_VERSIONS))}. A file marked "from version 2" may not appear in an older
delivery.
"""


def _constraint(field: Field) -> str:
    parts = []
    if field.references:
        parts.append(f"references {field.references}")
    if field.choices:
        parts.append("one of " + ", ".join(field.choices))
    if field.minimum is not None:
        unit = " cents" if field.type == "money" else ""
        parts.append(f"minimum {field.minimum}{unit}")
    if field.nullable:
        parts.append("may be empty")
    if field.description:
        parts.append(field.description)
    return "; ".join(parts)


def render() -> str:
    out = [HEADER]
    for entity in ENTITIES:
        key = ", ".join(entity.key)
        since = f", from version {entity.since}" if entity.since > 1 else ""
        out.append(f"## {entity.filename}\n\nBusiness key: {key}{since}\n")
        rows = [f"| {f.name} | {f.type} | {_constraint(f)} |" for f in entity.fields]
        out.append("| Column | Type | Rules |\n|---|---|---|\n" + "\n".join(rows) + "\n")
    return "\n".join(out)
