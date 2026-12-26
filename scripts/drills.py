"""Break the pipeline on purpose and check that it recovers. Run on the host:

    python scripts/drills.py --out drills.json

Uses the disposable project dataflowfoundry-drills and deletes its volumes before and after.
Each drill states what must be true; the script stops at the first one that is not.
"""

import argparse
import json
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path

from stack import DOCKER, ROOT, Stack

stack = Stack("dataflowfoundry-drills")
results: list[dict[str, object]] = []
LAKE = "/data/lake"  # the root the DAG uses
INGEST = ("ingest", "--inbox", "/data/inbox", "--data", LAKE)


def expect(condition: bool, drill: str, observed: str) -> None:
    print(f"{'PASS' if condition else 'FAIL'}  {drill}: {observed}", flush=True)
    results.append({"drill": drill, "passed": condition, "observed": observed})
    if not condition:
        raise SystemExit(f"drill failed: {drill}")


def pipeline(*args: str) -> tuple[int, dict, str]:
    done = stack.pipeline(*args)
    lines = done.stdout.decode(errors="replace").strip().splitlines()
    body = json.loads(lines[-1]) if lines and lines[-1].startswith("{") else {}
    return done.returncode, body, done.stderr.decode(errors="replace").strip()


def must(*args: str) -> dict:
    code, body, error = pipeline(*args)
    if code:
        raise SystemExit(f"{args[0]} failed with {code}: {body or error[-800:]}")
    return body


def shell(script: str) -> str:
    return stack.tool("sh", "-c", script).decode().strip()


def interrupted(label: str, args: tuple[str, ...], wait_for: str) -> None:
    """Start a pipeline command, kill its container once `wait_for` is true, report."""
    name = f"{stack.project}-victim"
    process = subprocess.Popen(  # noqa: S603 - arguments come from this file
        [
            DOCKER,
            "compose",
            "-p",
            stack.project,
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--name",
            name,
            "pipeline",
            *args,
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 120
    while stack.query(wait_for) != "t":
        if process.poll() is not None or time.monotonic() > deadline:
            raise SystemExit(f"{label}: finished before it could be interrupted")
        time.sleep(0.2)
    subprocess.run([DOCKER, "kill", name], capture_output=True, check=True)  # noqa: S603
    process.wait(60)
    expect(process.returncode != 0, label, f"container killed, exit {process.returncode}")


def run() -> None:
    stack.fresh()
    must("generate", "--profile", "standard", "--seed", "42", "--defects", "--out", "/data/inbox")
    days = sorted(d for d in shell("ls /data/inbox").split() if d[:1].isdigit())
    first, second = days[:100], days[100:]

    # Interrupted ingestion: killed part way, then simply run again.
    interrupted(
        "interrupted ingestion is stopped mid-run",
        (*INGEST, "--through", first[-1]),
        "select count(*) >= 20 from ops.delivery where state = 'loaded'",
    )
    partial = int(stack.query("select count(*) from ops.delivery where state = 'loaded'"))
    half = stack.query(
        "select count(*) from ops.delivery_file f left join ops.delivery d using (delivery_id)"
        " where d.state is distinct from 'loaded'"
    )
    expect(
        0 < partial < len(first) and half == "0",
        "no delivery is half loaded",
        f"{partial} of {len(first)} complete, {half} partial",
    )
    started = time.perf_counter()
    body = must(*INGEST, "--through", first[-1])
    expect(
        body["loaded"] == len(first) - partial and body["already_loaded"] == partial,
        "rerun loads exactly the rest",
        f"{body['loaded']} loaded in {time.perf_counter() - started:.1f} s",
    )
    must("transform", "--data", LAKE)
    must("reconcile", "--data", LAKE)

    # Duplicate run.
    before = stack.facts()
    body = must(*INGEST, "--through", first[-1])
    expect(
        body["loaded"] == 0 and stack.facts() == before,
        "repeating a load changes nothing",
        f"{body['already_loaded']} already loaded",
    )

    # Database unavailable.
    stack.compose("stop", "db")
    code, _, error = pipeline(*INGEST)
    stack.compose("up", "-d", "--wait", "db")
    expect(code == 75, "database down is reported as retryable", f"exit {code}")
    expect(stack.facts() == before, "and changed nothing", "facts unchanged")

    # A malformed batch and a missing file stop the run at that delivery.
    target = second[0]
    shell(
        f"cp -r /data/inbox/{target} /data/keep"
        f" && sed -i '1s/^/oops,/' /data/inbox/{target}/orders.csv"
    )
    code, body, _ = pipeline(*INGEST)
    failure = body["failed"][0]["failure_class"] if body.get("failed") else None
    expect(
        code == 1 and failure == "integrity_error" and stack.facts() == before,
        "an altered file is refused",
        f"{failure} on {target}",
    )
    shell(
        f"rm -r /data/inbox/{target} && cp -r /data/keep /data/inbox/{target}"
        f" && rm /data/inbox/{target}/shipments.csv"
    )
    code, body, _ = pipeline(*INGEST)
    failure = body["failed"][0]["failure_class"] if body.get("failed") else None
    expect(
        code == 1 and failure == "integrity_error" and stack.facts() == before,
        "a missing file is refused",
        f"{failure} on {target}",
    )
    shell(f"rm -r /data/inbox/{target} && mv /data/keep /data/inbox/{target}")

    # Insufficient storage, on a 1 MB filesystem so no real disk is filled.
    small = subprocess.run(  # noqa: S603
        [
            DOCKER,
            "run",
            "--rm",
            "--tmpfs",
            "/small:size=1m,uid=50000",
            "--entrypoint",
            "sh",
            "dataflowfoundry-pipeline",
            "-c",
            "python -c \"open('/small/x','wb').write(b'0'*2_000_000)\"",
        ],
        capture_output=True,
        check=False,
    )
    expect(b"No space left" in small.stderr, "the small filesystem does run out", "ENOSPC raised")
    command = [
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "pipeline",
        "ingest",
        "--inbox",
        "/data/inbox",
        "--data",
        "/small",
        "--delivery",
        target,
    ]
    full = stack.run(*_with_tmpfs(command))
    lines = full.stdout.decode().strip().splitlines()
    body = json.loads(lines[-1]) if lines else {}
    failure = body["failed"][0]["failure_class"] if body.get("failed") else None
    unfinished = stack.query(
        "select count(*) from ops.run where finished_at is null and delivery_id = '" + target + "'"  # noqa: S608 - values from this script and its own database
    )
    expect(
        full.returncode == 1
        and failure == "storage_error"
        and stack.facts() == before
        and unfinished == "0",
        "running out of space fails cleanly",
        f"{failure}, nothing loaded",
    )

    # Two ingestions at once, over the remaining deliveries.
    workers = [
        subprocess.Popen(  # noqa: S603
            [
                DOCKER,
                "compose",
                "-p",
                stack.project,
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "pipeline",
                *INGEST,
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(2)
    ]
    bodies = [
        json.loads(w.communicate(timeout=600)[0].decode().strip().splitlines()[-1]) for w in workers
    ]
    loaded = sum(b["loaded"] for b in bodies)
    expect(
        all(w.returncode == 0 for w in workers) and loaded == len(second),
        "concurrent runs load each delivery once",
        f"{' + '.join(str(b['loaded']) for b in bodies)} = {loaded}",
    )

    # Interrupted warehouse build.
    interrupted(
        "interrupted build is stopped mid-run",
        ("transform", "--data", LAKE),
        "select count(*) > 0 from pg_stat_activity where usename = 'dff_transform'"
        " and state = 'active' and query not like '%pg_advisory%'",
    )
    must("transform", "--data", LAKE)
    body = must("reconcile", "--data", LAKE)
    expect(
        not body["failed"],
        "rebuild after interruption reconciles",
        f"{len(body['checks'])} checks equal",
    )

    # A failed data test stops the build; a correction delivery repairs it.
    day = days[-1]
    later = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    row = stack.query(
        "select warehouse_id, product_id, on_hand from marts.fct_inventory_snapshot"  # noqa: S608 - values from this script and its own database
        f" where snapshot_date = '{day}' order by 1, 2 limit 1"
    ).split("|")
    warehouse, product, on_hand = row[0], row[1], int(row[2])
    current = (
        "select on_hand from warehouse.stg_inventory_snapshots where snapshot_date = "  # noqa: S608 - values from this script and its own database
        f"'{day}' and warehouse_id = '{warehouse}' and product_id = '{product}'"
    )
    shown = (
        "select on_hand from marts.fct_inventory_snapshot where snapshot_date = "  # noqa: S608 - values from this script and its own database
        f"'{day}' and warehouse_id = '{warehouse}' and product_id = '{product}'"
    )
    # A correction is a later delivery with a later version; an older one would be ignored.
    for suffix, value, minute in (("bad", on_hand + 7, 15), ("fix", on_hand, 45)):
        delivery_id = f"{later}-{suffix}"
        _write_snapshot(delivery_id, day, warehouse, product, value, f"{later}T00:{minute}:00Z")
        must(*INGEST, "--delivery", delivery_id)
        code, _, error = pipeline("transform", "--data", LAKE)
        if stack.query(current) != str(value):
            raise SystemExit(f"the {suffix} value did not become the current version")
        if suffix == "bad":
            expect(
                code == 1 and "assert_snapshot_matches_movements" in error,
                "a wrong stock figure fails the build by name",
                f"exit {code}",
            )
            published = stack.query(shown)
            expect(published == str(on_hand), "and dashboards keep the last good figure", published)
        else:
            expect(code == 0, "a correction delivery repairs it", f"exit {code}")
    body = must("reconcile", "--data", LAKE)
    expect(not body["failed"], "final reconciliation", f"{len(body['checks'])} checks equal")


def _with_tmpfs(command: list[str]) -> list[str]:
    """Give `compose run` a tiny writable filesystem at /small."""
    override = ROOT / ".drill-small.yaml"
    override.write_text(
        "services:\n  pipeline:\n    tmpfs: ['/small:size=64k,uid=50000']\n", encoding="utf-8"
    )
    return ["-f", "compose.yaml", "-f", override.name, *command]


def _write_snapshot(
    delivery_id: str, day: str, warehouse: str, product: str, on_hand: int, updated: str
) -> None:
    script = (
        "import hashlib, json, pathlib\n"
        f"folder = pathlib.Path('/data/inbox/{delivery_id}'); folder.mkdir()\n"
        "text = 'snapshot_date,warehouse_id,product_id,on_hand,updated_at\\n'\n"
        f"text += '{day},{warehouse},{product},{on_hand},{updated}\\n'\n"
        "(folder / 'inventory_snapshots.csv').write_bytes(text.encode())\n"
        "item = {'name': 'inventory_snapshots.csv', 'rows': 1, 'bytes': len(text.encode()),"
        " 'sha256': hashlib.sha256(text.encode()).hexdigest()}\n"
        f"manifest = {{'delivery_id': '{delivery_id}', 'contract_version': 1, 'files': [item]}}\n"
        "(folder / 'manifest.json').write_text(json.dumps(manifest))\n"
    )
    stack.tool("python", "-c", script)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        run()
    finally:
        (ROOT / ".drill-small.yaml").unlink(missing_ok=True)
        args.out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        stack.destroy()
    print(f"\n{len(results)} checks passed")


if __name__ == "__main__":
    main()
