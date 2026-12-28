"""Record what the inbox holds now, which can differ from what was once loaded from it.

`intact`: the folder agrees with its manifest, and with the load if there was one. `missing`: the
folder of a delivery seen before is gone. `invalid`: it no longer passes the manifest checks.
`changed`: it passes them but differs from what was loaded.
"""

from collections.abc import Iterable
from pathlib import Path

import psycopg

from dataflowfoundry.rawstore import DeliveryError, read_delivery

Observation = tuple[str, str | None, str | None]  # state, failure class, detail
INTACT: Observation = ("intact", None, None)


def from_error(error: DeliveryError) -> Observation:
    state = {"not_found": "missing", "conflict": "changed"}.get(error.failure_class, "invalid")
    return state, error.failure_class, error.detail


def record(conn: psycopg.Connection, delivery_id: str, observation: Observation) -> None:
    """Extend the current period, or start a new one when something changed.

    A folder that is absent, was never seen and was never refused is a mistyped name, not a
    missing source.
    """
    state, failure_class, detail = observation
    values = {"id": delivery_id[:60], "state": state, "class": failure_class, "detail": detail}
    conn.execute(
        """
        WITH latest AS (
            SELECT observation_id, state, failure_class, detail FROM ops.source_state
            WHERE delivery_id = %(id)s ORDER BY observation_id DESC LIMIT 1
        ), extended AS (
            UPDATE ops.source_state SET last_checked_at = clock_timestamp()
            WHERE observation_id = (
                SELECT observation_id FROM latest
                WHERE state = %(state)s AND failure_class IS NOT DISTINCT FROM %(class)s::text
                    AND detail IS NOT DISTINCT FROM %(detail)s::text
            )
            RETURNING 1
        )
        INSERT INTO ops.source_state (delivery_id, state, failure_class, detail)
        SELECT %(id)s, %(state)s, %(class)s::text, %(detail)s::text
        WHERE NOT EXISTS (SELECT FROM extended)
            AND (
                %(state)s <> 'missing'
                OR EXISTS (SELECT FROM latest)
                OR EXISTS (SELECT FROM ops.delivery WHERE delivery_id = %(id)s)
                OR EXISTS (
                    SELECT FROM ops.run WHERE delivery_id = %(id)s AND outcome = 'failed'
                        AND failure_class IS DISTINCT FROM 'not_found'
                        AND coalesce(detail, '') NOT LIKE 'no delivery folder %%'
                        AND coalesce(detail, '') NOT LIKE 'delivery name must be %%'
                )
            )
        """,
        values,
    )


def mark_absent(conn: psycopg.Connection, present: Iterable[str]) -> None:
    """Deliveries on record whose folders are not in the inbox."""
    known = conn.execute(
        "SELECT delivery_id FROM ops.delivery UNION SELECT delivery_id FROM ops.source_state"
        " UNION SELECT delivery_id FROM ops.run WHERE outcome = 'failed'"
    ).fetchall()
    here = {name[:60] for name in present}
    for (delivery_id,) in known:
        if delivery_id not in here:
            gone = DeliveryError("not_found", f"no delivery folder {delivery_id}")
            record(conn, delivery_id, from_error(gone))


def sweep(conn: psycopg.Connection, inbox: Path, names: list[str]) -> list[dict[str, str]]:
    """Check every folder, record what was found and return those that fail their manifest."""
    loaded: dict[str, str] = dict(
        conn.execute(
            "SELECT delivery_id, content_sha256 FROM ops.delivery WHERE state = 'loaded'"
        ).fetchall()
    )
    failed = []
    for name in names:
        observation = examine(inbox, name, loaded.get(name))
        record(conn, name, observation)
        if observation[0] in ("missing", "invalid"):
            failed.append(failure(name, observation))
    mark_absent(conn, names)
    return failed


def examine(inbox: Path, delivery_id: str, loaded_sha256: str | None = None) -> Observation:
    try:
        delivery = read_delivery(inbox, delivery_id)
    except DeliveryError as error:
        return from_error(error)
    except OSError as error:
        return "invalid", "storage_error", error.strerror or type(error).__name__
    if loaded_sha256 and delivery.content_sha256 != loaded_sha256:
        return "changed", "conflict", "differs from what was loaded"
    return INTACT


def failure(delivery_id: str, observation: Observation) -> dict[str, str]:
    _, failure_class, detail = observation
    return {"delivery_id": delivery_id, "failure_class": str(failure_class), "detail": str(detail)}
