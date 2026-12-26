"""The current version of each record, read from the validated Parquet files."""

from collections.abc import Iterable
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from dataflowfoundry.contracts import BY_NAME
from dataflowfoundry.validation import column_name

_ARROW = {
    "int": pa.int64(),
    "money": pa.int64(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("s", tz="UTC"),
}


def latest(
    data: Path, deliveries: Iterable[str], entity: str, columns: tuple[str, ...]
) -> pa.Table:
    """The current version of every record: newest `updated_at`, first delivery on a tie.

    Stays columnar and reads only what is asked for, so memory grows slowly with the data.
    """
    keys = list(BY_NAME[entity].key)
    wanted = [*keys, "updated_at", *columns]
    tables = []
    for number, delivery_id in enumerate(deliveries):
        path = data / "validated" / delivery_id / f"{entity}.parquet"
        if path.exists():
            table = pq.read_table(path, columns=wanted)
            tables.append(table.append_column("_delivery", pa.repeat(number, table.num_rows)))
    if not tables:
        types = {column_name(f): _ARROW.get(f.type, pa.string()) for f in BY_NAME[entity].fields}
        return pa.schema([(name, types[name]) for name in wanted]).empty_table()
    versions = pa.concat_tables(tables, promote_options="permissive")
    order = [(key, "ascending") for key in keys]
    order += [("updated_at", "descending"), ("_delivery", "ascending")]
    versions = versions.sort_by(order)
    versions = versions.append_column("_row", pa.array(range(versions.num_rows), pa.int64()))
    first = versions.group_by(keys).aggregate([("_row", "min")])["_row_min"]
    return versions.take(first).drop_columns(["_row", "_delivery"])
