"""Measure the pipeline on an empty, disposable stack. Run on the host:

    python scripts/benchmark.py --profile standard --out results.json

Uses its own Compose project (dataflowfoundry-bench) and deletes that project's volumes before and
after. Times are taken inside the container, so container start-up is not included.
"""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "dataflowfoundry-bench"  # never the demo project: its volumes are deleted
DOCKER = shutil.which("docker") or "docker"
sys.path.insert(0, str(ROOT / "bi"))
from dashboards import DASHBOARDS, chart_sql  # noqa: E402

MEASURE = (
    "import json,resource,subprocess,sys,time\n"
    "start=time.perf_counter()\n"
    "done=subprocess.run([sys.executable,*sys.argv[1:]],capture_output=True,text=True)\n"
    "use=resource.getrusage(resource.RUSAGE_CHILDREN)\n"
    "print('BENCH '+json.dumps({'seconds':round(time.perf_counter()-start,2),"
    "'cpu_seconds':round(use.ru_utime+use.ru_stime,2),'peak_rss_mb':round(use.ru_maxrss/1024),"
    "'exit':done.returncode,'stderr':done.stderr[-1500:]}))"
)
VALIDATE_ONLY = (
    "from pathlib import Path\n"
    "from dataflowfoundry.contracts import ENTITIES\n"
    "from dataflowfoundry.rawstore import parse_delivery_id\n"
    "from dataflowfoundry.validation import RowError, check_row, read_rows\n"
    "for folder in sorted(Path('/data/inbox').iterdir()):\n"
    "    if not folder.name[:1].isdigit(): continue\n"
    "    day = parse_delivery_id(folder.name)\n"
    "    for entity in ENTITIES:\n"
    "        path = folder / entity.filename\n"
    "        if not path.exists(): continue\n"
    "        for _, row in read_rows(entity, path):\n"
    "            try:\n"
    "                if not isinstance(row, RowError): check_row(entity, row, day)\n"
    "            except RowError: pass\n"
)


def compose(*args: str, stdin: str | None = None) -> str:
    result = subprocess.run(  # noqa: S603 - arguments come from this file
        [DOCKER, "compose", "-p", PROJECT, *args],
        cwd=ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if result.returncode:
        raise SystemExit(f"docker compose {args[0]} failed:\n{result.stderr[-2000:]}")
    return result.stdout


def in_pipeline(*command: str) -> str:
    return compose("run", "--rm", "--no-deps", "--entrypoint", command[0], "pipeline", *command[1:])


def measure(label: str, *python_args: str) -> dict:
    output = in_pipeline("python", "-c", MEASURE, *python_args)
    result = json.loads(output.split("BENCH ", 1)[1])
    stderr = result.pop("stderr")
    if result.pop("exit"):
        raise SystemExit(f"{label} failed:\n{stderr}")
    print(
        f"{label:32} {result['seconds']:8.2f} s  cpu {result['cpu_seconds']:7.2f} s  "
        f"peak {result['peak_rss_mb']} MB",
        flush=True,
    )
    return result


def cli(label: str, *args: str) -> dict:
    return measure(label, "-m", "dataflowfoundry", *args)


def query(sql: str, database: str = "dff") -> str:
    psql = f'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d {database} -At'
    return compose("exec", "-T", "db", "sh", "-c", psql, stdin=sql).strip()


def storage() -> dict:
    data = in_pipeline("du", "-sk", "/data").split()[0]
    return {
        "database_mb": round(int(query("select pg_database_size('dff')")) / 1_048_576),
        "data_volume_mb": round(int(data) / 1024),
        "run_log_rows": int(query("select count(*) from ops.run")),
    }


def query_latency() -> dict:
    """Run every dashboard aggregate five times as the BI role; keep the median of each."""
    timings = {}
    for dashboard in DASHBOARDS:
        for chart in dashboard["charts"]:
            statement = f"EXPLAIN (ANALYZE, FORMAT JSON) {chart_sql(chart)};"
            samples = sorted(
                json.loads(query(f"SET ROLE dff_bi;\n{statement}"))[0]["Execution Time"]
                for _ in range(5)
            )
            timings[f"{dashboard['slug']}: {chart['name']}"] = round(samples[2], 1)
    ordered = sorted(timings.values())
    return {
        "queries": len(ordered),
        "median_ms": ordered[len(ordered) // 2],
        "slowest_ms": ordered[-1],
        "slowest": max(timings, key=timings.get),
    }


def environment() -> dict:
    info = json.loads(
        subprocess.run(  # noqa: S603
            [DOCKER, "info", "--format", "{{json .}}"], capture_output=True, text=True, check=True
        ).stdout
    )
    return {
        "host": f"{platform.system()} {platform.release()}",
        "engine": f"{info['OperatingSystem']} {info['ServerVersion']}",
        "engine_cpus": info["NCPU"],
        "engine_memory_gb": round(info["MemTotal"] / 1_073_741_824, 1),
        "container_limits": "2 CPUs and 2 GB each (compose.yaml)",
        "postgres": query("show server_version"),
        "shared_buffers": query("show shared_buffers"),
    }


def run(profile: str, seed: int) -> dict:
    compose("--profile", "tools", "down", "-v", "--remove-orphans")
    compose("up", "-d", "--wait", "db")
    compose("run", "--rm", "migrate")
    inbox, data = "/data/inbox", "/data/lake"  # the roots the DAG uses
    stages = {}
    stages["generate"] = cli(
        "generate",
        "generate",
        "--profile",
        profile,
        "--seed",
        str(seed),
        "--defects",
        "--out",
        inbox,
    )
    stages["check_source"] = cli("check source manifests", "check-source", "--inbox", inbox)
    stages["validate_only"] = measure("parse and validate (no load)", "-c", VALIDATE_ONLY)
    days = sorted(d for d in in_pipeline("ls", inbox).split() if d[:1].isdigit())
    stages["initial_ingest"] = cli(
        "ingest all but the last day",
        "ingest",
        "--inbox",
        inbox,
        "--data",
        data,
        "--through",
        days[-2],
    )
    stages["initial_transform"] = cli(
        "first warehouse build", "transform", "--data", data, "--full-refresh"
    )
    stages["incremental_ingest"] = cli(
        "ingest one more day", "ingest", "--inbox", inbox, "--data", data
    )
    stages["incremental_transform"] = cli("incremental build", "transform", "--data", data)
    stages["reconcile"] = cli("reconcile", "reconcile", "--data", data)
    before = storage()
    for number in range(1, 4):
        again = ("ingest", "--inbox", inbox, "--data", data)
        stages[f"repeat_{number}_ingest"] = cli(f"repeat {number}: ingest (no new data)", *again)
        cli(f"repeat {number}: build", "transform", "--data", data)
    after = storage()
    stages["full_rebuild"] = cli(
        "full rebuild of all data", "transform", "--data", data, "--full-refresh"
    )
    cli("reconcile after rebuild", "reconcile", "--data", data)
    counts = query(
        "select sum(source_rows), sum(accepted_rows), sum(rejected_rows), sum(late_rows)"
        " from marts.mart_data_deliveries"
    ).split("|")
    peak = compose("exec", "-T", "db", "cat", "/sys/fs/cgroup/memory.peak")
    return {
        "profile": profile,
        "seed": seed,
        "measured_at": time.strftime("%Y-%m-%d %H:%M"),
        "environment": environment(),
        "deliveries": len(days),
        "rows": dict(
            zip(("source", "accepted", "rejected", "late"), map(int, counts), strict=True)
        ),
        "stages": stages,
        "storage_after_first_load": before,
        "storage_after_three_repeats": after,
        "database_container_peak_memory_mb": round(int(peak) / 1_048_576),
        "dashboard_queries": query_latency(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile", default="small", choices=["fixture", "small", "standard", "extended"]
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = run(args.profile, args.seed)
    finally:
        compose("--profile", "tools", "down", "-v", "--remove-orphans")
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "stages"}, indent=2))


if __name__ == "__main__":
    main()
