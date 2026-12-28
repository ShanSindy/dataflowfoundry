"""What operators are told about each delivery and about what dashboards show."""

import pytest

from dataflowfoundry import transform as module
from dataflowfoundry.config import db_settings
from dataflowfoundry.load import process_delivery
from dataflowfoundry.transform import TransformError, transform

from .deliveries import write_delivery
from .test_publication import add_an_order
from .test_warehouse import built_scenario as built_scenario
from .test_warehouse import rows

pytestmark = pytest.mark.integration

STATUS = (
    "SELECT last_publication_id, deliveries_awaiting_publication, failed_deliveries,"
    " published_business_date::text FROM marts.mart_data_status"
)


def status():
    return rows(STATUS, role="bi")[0]


def history(delivery, *columns):
    found = rows(
        f"SELECT {', '.join(columns)} FROM marts.mart_data_history"
        f" WHERE delivery_id = '{delivery}'",
        role="bi",
    )
    return found[0]


def test_a_delivery_is_published_only_when_a_build_has_shown_it(built_scenario):
    before = status()
    add_an_order(built_scenario)

    assert status() == (before[0], 1, before[2], before[3])
    assert history("2026-01-06", "publication_id", "published_at") == (None, None)

    result = transform(built_scenario / "data")

    assert result["publication_id"] == before[0] + 1
    assert status() == (before[0] + 1, 0, before[2], "2026-01-06")
    seen, processed, published, number = history(
        "2026-01-06", "first_seen_at", "processed_at", "published_at", "publication_id"
    )
    assert seen <= processed <= published
    assert number == before[0] + 1
    # What was already visible keeps the publication that first showed it.
    assert history("2026-01-02", "publication_id")[0] <= before[0]


def test_a_build_that_is_held_back_records_no_publication(built_scenario, monkeypatch):
    before = status()
    add_an_order(built_scenario)

    def broken(*args):
        raise TransformError("dbt failed")

    monkeypatch.setattr(module, "_dbt", broken)
    with pytest.raises(TransformError):
        transform(built_scenario / "data")

    assert status() == (before[0], 1, before[2], before[3])
    assert history("2026-01-06", "publication_id")[0] is None
    assert rows("SELECT count(*) FROM ops.publication") == [(before[0],)]


def test_a_refused_delivery_and_each_source_are_reported(built_scenario):
    at = "2026-01-07T09:00:00Z"
    write_delivery(built_scenario / "inbox", "2026-01-07", {
        "order_items": [["NOPE", 1, "P1", 1, "12.00", "0.00", at]],
    })  # fmt: skip
    refused = process_delivery(
        db_settings("ingest"), built_scenario / "inbox", built_scenario / "data", "2026-01-07"
    )

    assert refused["outcome"] == "failed"
    assert history("2026-01-07", "state", "quality_status", "attempts", "rejected_rows") == (
        "failed", "refused", 1, None,
    )  # fmt: skip
    assert status()[2] == 1
    behind = dict(rows("SELECT entity, days_behind FROM marts.mart_data_sources", role="bi"))
    assert behind["orders"] >= 0
    assert min(behind.values()) == 0


def test_a_delivery_refused_before_it_was_recorded_still_shows(built_scenario):
    folder = built_scenario / "inbox" / "2026-01-08"
    folder.mkdir()
    (folder / "manifest.json").write_text("not a manifest")
    settings = db_settings("ingest")

    refused = process_delivery(
        settings, built_scenario / "inbox", built_scenario / "data", "2026-01-08"
    )

    assert refused["outcome"] == "failed"
    state, quality, business_date, rejected, run = history(
        "2026-01-08", "state", "quality_status", "business_date", "rejected_rows", "last_run_id"
    )
    assert (state, quality, business_date, rejected) == ("failed", "refused", None, None)
    assert run is not None
    assert status()[2] == 1
