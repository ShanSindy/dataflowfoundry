"""The one-pass comparison must report exactly what `EXCEPT ALL` in each direction reports."""

import random

import pytest

from dataflowfoundry import attribution
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect

pytestmark = pytest.mark.integration

COLUMNS = ["id", "line", "place", "cents", "quantity"]
KEY = ("id", "line")


def except_all(conn):
    """The comparison this replaced, kept as the reference: rows missing and rows unexpected."""
    names = ", ".join(COLUMNS)
    sides = (("recomputed", "published"), ("published", "recomputed"))
    out = []
    for left, right in sides:
        difference = f"SELECT {names} FROM {left} EXCEPT ALL SELECT {names} FROM {right}"
        rows = conn.execute(f"SELECT id, line FROM ({difference}) d ORDER BY id, line").fetchall()
        out.append(rows)
    return out


def check(conn, recomputed, published):
    conn.execute("DROP TABLE IF EXISTS recomputed, published")
    # `cents` is numeric on one side and bigint on the other, as refunds are in the order lines.
    for name, cents in (("recomputed", "bigint"), ("published", "numeric")):
        conn.execute(
            f"CREATE TEMP TABLE {name} (id text, line integer, place text,"
            f" cents {cents}, quantity bigint)"
        )
    for name, rows in (("recomputed", recomputed), ("published", published)):
        with conn.cursor() as cursor:
            cursor.executemany(f"INSERT INTO {name} VALUES (%s, %s, %s, %s, %s)", rows)

    found = attribution._compare(conn, "published", KEY, COLUMNS, "recomputed")

    missing, extra = except_all(conn)
    assert found["warehouse"] == max(len(missing), len(extra))
    expected = []
    for side in (missing, extra):
        for row in list(dict.fromkeys(side))[:5]:
            name = f"{row[0]}/{row[1]}"
            if name not in expected:
                expected.append(name)
    assert found["examples"] == expected[:5]
    return found["warehouse"]


ROWS = [("O1", 1, "W1", 900, 2), ("O1", 2, "W1", 0, 3), ("O2", 1, None, 500, 1)]

WRONG = {
    "totals match, figures swapped": [("O1", 1, "W1", 0, 2), ("O1", 2, "W1", 900, 3), ROWS[2]],
    "refund counted on two lines": [ROWS[0], ("O1", 2, "W1", 900, 3), ROWS[2]],
    "wrong warehouse": [("O1", 1, "W2", 900, 2), *ROWS[1:]],
    "a row missing": ROWS[:2],
    "a row too many": [*ROWS, ("O3", 1, "W1", 0, 1)],
    "a row repeated": [*ROWS, ROWS[0]],
    "one row repeated in place of another": [ROWS[0], ROWS[0], ROWS[2]],
    "null became a value": [*ROWS[:2], ("O2", 1, "W1", 500, 1)],
    "value became null": [("O1", 1, None, 900, 2), *ROWS[1:]],
    "errors that cancel": [("O1", 1, "W1", 901, 2), ("O1", 2, "W1", -1, 3), ROWS[2]],
    "key is null": [(None, 1, "W1", 900, 2), *ROWS[1:]],
    "nothing published": [],
}


@pytest.mark.parametrize("published", WRONG.values(), ids=WRONG.keys())
def test_each_way_of_being_wrong_is_counted_as_before(migrated, published):
    with connect(db_settings("transform"), autocommit=True) as conn:
        assert check(conn, ROWS, published) > 0


def test_the_same_rows_in_any_order_agree(migrated):
    rows = [*ROWS, ROWS[0]]
    with connect(db_settings("transform"), autocommit=True) as conn:
        assert check(conn, rows, list(reversed(rows))) == 0


def test_random_bags_of_rows_are_judged_as_before(migrated):
    """Few distinct values, so that duplicates, nulls and near misses are common."""
    rng = random.Random(7)

    def row():
        return (
            rng.choice(["a", "b", None]),
            rng.choice([1, 2]),
            rng.choice(["x", None]),
            rng.choice([0, 1, None]),
            rng.choice([1, 2]),
        )

    with connect(db_settings("transform"), autocommit=True) as conn:
        for _ in range(200):
            recomputed = [row() for _ in range(rng.randrange(12))]
            published = [r for r in recomputed if rng.random() < 0.8]
            published += [row() for _ in range(rng.randrange(3))]
            check(conn, recomputed, published)
