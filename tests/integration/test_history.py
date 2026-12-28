"""What operators are told about each delivery and about what dashboards show."""

import shutil

import pytest

from dataflowfoundry import cli
from dataflowfoundry import transform as module
from dataflowfoundry.config import db_settings
from dataflowfoundry.db import connect
from dataflowfoundry.load import process_delivery, process_inbox
from dataflowfoundry.transform import TransformError, transform

from .deliveries import write_delivery
from .test_publication import add_an_order
from .test_warehouse import built_scenario as built_scenario
from .test_warehouse import rows

pytestmark = pytest.mark.integration

STATUS = (
    "SELECT last_publication_id, deliveries_awaiting_publication, unresolved_refusals,"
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
    assert history("2026-01-07", "load_result", "current_status", "attempts", "rejected_rows") == (
        "refused", "refused", 1, None,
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
    result, current, business_date, rejected, run = history(
        "2026-01-08", "load_result", "current_status", "business_date", "rejected_rows",
        "last_run_id",
    )  # fmt: skip
    expected = ("refused", "refused", "2026-01-08", None)
    assert (result, current, str(business_date), rejected) == expected
    assert run is not None
    assert status()[2] == 1


def send(folder, name):
    """A valid delivery of one row, a newer version of the region."""
    write_delivery(folder / "inbox", name, {"regions": [["R1", "North", f"{name[:10]}T00:00:00Z"]]})


def load(folder, name, **options):
    return process_delivery(
        db_settings("ingest"), folder / "inbox", folder / "data", name, **options
    )


def check_source(folder):
    return cli.main(["check-source", "--inbox", str(folder / "inbox")])


def build(folder):
    return cli.main(["transform", "--data", str(folder / "data")])


def reconcile(folder):
    return cli.main(["reconcile", "--data", str(folder / "data")])


def shown(*columns):
    return rows(f"SELECT {', '.join(columns)} FROM marts.mart_data_status", role="bi")[0]


def source(delivery):
    return history(delivery, "load_result", "source_status", "current_status")


@pytest.mark.parametrize("damage", ["missing", "invalid", "changed"])
def test_a_loaded_delivery_whose_folder_is_no_longer_right_is_not_clean(built_scenario, damage):
    name = "2026-01-02"
    folder = built_scenario / "inbox" / name
    kept = built_scenario / "kept"
    assert check_source(built_scenario) == 0
    before = source(name)
    assert before[1] == "intact"
    shutil.copytree(folder, kept)
    if damage == "missing":
        shutil.rmtree(folder)
    elif damage == "invalid":
        next(folder.glob("*.csv")).write_text("tampered")
    else:  # a consistent manifest, but not the files that were loaded
        shutil.rmtree(folder)
        send(built_scenario, name)

    check_source(built_scenario)

    assert source(name) == (before[0], damage, f"source {damage}")
    assert shown("source_problems") == (1,)

    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(kept, folder)
    assert check_source(built_scenario) == 0

    assert source(name) == before
    assert shown("source_problems") == (0,)
    # What was wrong stays on record.
    assert rows(
        "SELECT state FROM ops.source_state WHERE delivery_id = '2026-01-02'"
        " ORDER BY observation_id"
    ) == [("intact",), (damage,), ("intact",)]


def test_ingesting_notices_a_folder_that_has_gone(built_scenario):
    shutil.rmtree(built_scenario / "inbox" / "2026-01-02")

    process_inbox(db_settings("ingest"), built_scenario / "inbox", built_scenario / "data")

    assert source("2026-01-02")[1:] == ("missing", "source missing")


def test_an_unchanged_source_extends_one_observation(built_scenario):
    check_source(built_scenario)
    first = history("2026-01-02", "source_status_since", "source_checked_at")
    check_source(built_scenario)
    again = history("2026-01-02", "source_status_since", "source_checked_at")

    assert again[0] == first[0] and again[1] > first[1]


def test_a_mistyped_name_is_not_a_refused_delivery(built_scenario):
    before = shown("unresolved_refusals")

    for name in ("2026-01-20", "2026-1-5"):
        assert load(built_scenario, name)["failure_class"] == "not_found"

    assert history("2026-01-20", "load_result", "current_status", "refusals") == (
        "never found", "name not found", 0,
    )  # fmt: skip
    assert history("2026-1-5", "current_status") == ("name not found",)
    assert shown("unresolved_refusals") == before
    assert rows("SELECT count(*) FROM ops.source_state WHERE delivery_id LIKE '2026-1-%'") == [(0,)]


def refuse(folder, name):
    at = f"{name[:10]}T09:00:00Z"
    write_delivery(folder / "inbox", name, {
        "order_items": [["NOPE", 1, "P1", 1, "12.00", "0.00", at]],
    })  # fmt: skip
    assert load(folder, name)["outcome"] == "failed"


def test_a_refusal_stays_on_record_after_the_delivery_is_put_right(built_scenario):
    name = "2026-01-07"  # refused before anything of it was kept, so the name can be sent again
    folder = built_scenario / "inbox" / name
    folder.mkdir()
    (folder / "manifest.json").write_text("half written")
    assert load(built_scenario, name)["outcome"] == "failed"
    assert load(built_scenario, name)["outcome"] == "failed"  # tried again, unchanged
    assert shown("unresolved_refusals") == (1,)
    shutil.rmtree(folder)
    send(built_scenario, name)

    assert load(built_scenario, name)["outcome"] == "loaded"

    assert history(name, "load_result", "current_status", "attempts", "refusals") == (
        "loaded", "clean", 3, 2,
    )  # fmt: skip
    assert shown("unresolved_refusals") == (0,)


@pytest.mark.parametrize("resolved_by", ["a correction", "removing the folder"])
def test_a_refusal_is_resolved_by_a_correction_or_a_withdrawal(built_scenario, resolved_by):
    refuse(built_scenario, "2026-01-07")
    if resolved_by == "a correction":
        send(built_scenario, "2026-01-07-fix")
        assert load(built_scenario, "2026-01-07-fix")["outcome"] == "loaded"
        expected = ("refused, correction loaded", "2026-01-07-fix")
    else:
        shutil.rmtree(built_scenario / "inbox" / "2026-01-07")
        check_source(built_scenario)
        expected = ("refused, folder removed", None)

    assert history("2026-01-07", "current_status", "correction_delivery_id") == expected
    assert history("2026-01-07", "load_result", "refusals") == ("refused", 1)
    assert shown("unresolved_refusals") == (0 if resolved_by == "a correction" else 1,)


def test_a_delivery_that_arrives_after_later_ones_is_marked(built_scenario):
    send(built_scenario, "2025-12-30")

    assert load(built_scenario, "2025-12-30")["outcome"] == "loaded"

    assert history("2025-12-30", "arrived_late") == (True,)
    assert history("2026-01-02", "arrived_late") == (False,)


def test_an_attempt_that_was_cut_off_shows_as_unfinished(built_scenario):
    with connect(db_settings("ingest"), autocommit=True) as conn:
        conn.execute("INSERT INTO ops.run (delivery_id) VALUES ('2026-01-09')")

    assert history("2026-01-09", "current_status") == ("unfinished attempt",)


def test_validation_state_follows_the_newest_check_of_the_publication(built_scenario, monkeypatch):
    state = ("last_publication_state", "last_publication_id", "last_validated_publication_id")
    add_an_order(built_scenario)
    assert build(built_scenario) == 0
    first = shown(*state)[1]
    assert shown(*state) == ("validated", first, first)
    assert shown("last_build_result") == ("published",)

    transform()  # without files to hold it against
    assert shown(*state) == ("unchecked", first + 1, first)

    assert reconcile(built_scenario) == 0
    assert shown(*state) == ("validated", first + 1, first + 1)

    with connect(db_settings("transform")) as conn:
        conn.execute("UPDATE marts.fct_order_line SET quantity = quantity + 1")
    assert reconcile(built_scenario) == 1
    assert shown(*state) == ("failed validation", first + 1, first)

    def broken(*args):
        raise TransformError("dbt failed")

    monkeypatch.setattr(module, "_dbt", broken)
    assert build(built_scenario) == 1
    assert shown("last_build_result") == ("build error",)
    assert shown(*state) == ("failed validation", first + 1, first)


def test_a_check_with_loads_waiting_judges_no_publication(built_scenario):
    add_an_order(built_scenario)
    before = shown("last_publication_state", "last_publication_id")

    assert reconcile(built_scenario) == 1  # the new order is not published yet

    assert shown("last_publication_state", "last_publication_id") == before
    last = "SELECT result, publication_id FROM ops.step ORDER BY step_id DESC LIMIT 1"
    assert rows(last) == [("failed", None)]


def test_times_and_numbers_follow_one_another_through_the_pipeline(built_scenario):
    add_an_order(built_scenario)
    assert build(built_scenario) == 0
    assert reconcile(built_scenario) == 0

    seen, processed, published, publication, run = history(
        "2026-01-06",
        "first_seen_at", "processed_at", "published_at", "publication_id", "last_run_id",
    )  # fmt: skip
    [(started, finished)] = rows(
        f"SELECT started_at, finished_at FROM ops.run WHERE run_id = {run}"
    )
    assert seen == started <= processed <= finished <= published
    steps = rows(
        "SELECT step, started_at, finished_at, publication_id FROM ops.step"
        " ORDER BY step_id DESC LIMIT 2"
    )
    (check, check_start, check_end, checked), (built, start, end, made) = steps
    assert (built, check) == ("transform", "reconcile")
    assert made == checked == publication
    assert start <= published <= end <= check_start <= check_end


def test_retrying_a_corrected_refusal_does_not_reopen_it(built_scenario):
    refuse(built_scenario, "2026-01-07-fix1")
    send(built_scenario, "2026-01-07-fix2")
    assert load(built_scenario, "2026-01-07-fix2")["outcome"] == "loaded"

    assert load(built_scenario, "2026-01-07-fix1")["outcome"] == "failed"

    assert history("2026-01-07-fix1", "current_status") == ("refused, correction loaded",)
    assert shown("unresolved_refusals") == (0,)


def test_folders_a_stopped_run_never_tried_are_still_shown(built_scenario):
    broken = built_scenario / "inbox" / "2026-01-07"
    broken.mkdir()
    (broken / "manifest.json").write_text("half written")
    send(built_scenario, "2026-01-08")

    assert check_source(built_scenario) == 1  # the daily run goes no further

    assert source("2026-01-07") == ("not loaded", "invalid", "source invalid")
    assert source("2026-01-08") == ("not loaded", "intact", "waiting to load")
    assert shown("source_problems") == (1,)


def test_what_an_earlier_release_recorded_is_read_correctly(built_scenario):
    """It kept no source state, and called an absent folder an invalid source."""
    with connect(db_settings("ingest")) as conn:
        for name, kind, detail in (
            ("2026-01-30", "invalid_source", "no delivery folder 2026-01-30"),
            ("2026-01-31", "manifest_error", "manifest.json is missing"),
            ("2026-1-5", "invalid_source", "delivery name must be YYYY-MM-DD[-suffix]"),
        ):
            conn.execute(
                "INSERT INTO ops.run (delivery_id, finished_at, outcome, failure_class, detail)"
                " VALUES (%s, now(), 'failed', %s, %s)",
                (name, kind, detail),
            )

    check_source(built_scenario)

    assert history("2026-01-30", "current_status") == ("name not found",)
    assert history("2026-01-31", "current_status") == ("refused, folder removed",)
    assert history("2026-1-5", "current_status") == ("name not found",)
    assert shown("unresolved_refusals") == (1,)


@pytest.mark.parametrize("command", ["check-source", "ingest"])
def test_an_inbox_that_has_gone_leaves_nothing_clean(built_scenario, command):
    check_source(built_scenario)
    (built_scenario / "inbox").rename(built_scenario / "unmounted")
    arguments = [command, "--inbox", str(built_scenario / "inbox")]
    if command == "ingest":
        arguments += ["--data", str(built_scenario / "data")]

    assert cli.main(arguments) != 0

    assert shown("source_problems") == (5,)


def test_a_folder_name_completed_with_a_slash_is_the_same_delivery(built_scenario):
    inbox, data = str(built_scenario / "inbox"), str(built_scenario / "data")

    assert cli.main(["ingest", "--inbox", inbox, "--data", data, "--delivery", "2026-01-02/"]) == 0

    assert rows("SELECT count(*) FROM ops.run WHERE delivery_id LIKE '%/'") == [(0,)]


def test_a_reprocess_without_a_raw_copy_does_not_disown_the_name(built_scenario):
    send(built_scenario, "2026-01-07")
    check_source(built_scenario)

    assert load(built_scenario, "2026-01-07", reprocess=True)["outcome"] == "failed"

    assert source("2026-01-07") == ("not loaded", "intact", "waiting to load")


def test_only_a_delivery_loaded_after_the_refusal_corrects_it(built_scenario):
    assert load(built_scenario, "2026-01-07-fix2")["failure_class"] == "not_found"  # too early
    send(built_scenario, "2026-01-07-fix1")
    assert load(built_scenario, "2026-01-07-fix1")["outcome"] == "loaded"

    refuse(built_scenario, "2026-01-07-fix2")

    assert history("2026-01-07-fix2", "current_status") == ("refused",)
    assert shown("unresolved_refusals") == (1,)


def test_a_folder_that_is_a_link_is_a_refusal(built_scenario):
    (built_scenario / "inbox" / "2026-01-07").symlink_to(built_scenario / "inbox" / "2026-01-02")

    assert load(built_scenario, "2026-01-07")["outcome"] == "failed"

    assert history("2026-01-07", "load_result", "current_status") == ("refused", "refused")
    assert str(history("2026-01-07", "business_date")[0]) == "2026-01-07"


@pytest.mark.parametrize("given", ["./2026-01-20", ".", "./", "..", "/"])
def test_a_path_in_place_of_a_name_records_nothing(built_scenario, given):
    inbox, data = str(built_scenario / "inbox"), str(built_scenario / "data")
    before = rows("SELECT count(*) FROM ops.run")

    command = ["ingest", "--inbox", inbox, "--data", data, "--delivery", given]

    assert cli.main(command) == 2
    assert rows("SELECT count(*) FROM ops.run") == before
