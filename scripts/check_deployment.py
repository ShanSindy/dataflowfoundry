"""Check the running stack from outside. Run on the host: python scripts/check_deployment.py

Standard library only. Prints one line per check and exits 1 if any fails. Never prints a secret.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "dataflowfoundry")
DOCKER = shutil.which("docker") or "docker"
PUBLISHED = {"gateway": ["8188", "8189"]}
EGRESS_PROBE = (
    "import socket,sys\n"
    "try:\n socket.create_connection(('1.1.1.1', 443), 4).close()\n"
    "except OSError:\n sys.exit(0)\n"
    "sys.exit(1)"
)
failures: list[str] = []


def check(ok: bool, name: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        failures.append(name)


def run(*args: str) -> subprocess.CompletedProcess[str]:
    """Run docker with arguments built from this file and from container names it reported."""
    return subprocess.run(  # noqa: S603
        [DOCKER, *args], capture_output=True, text=True, errors="replace", check=False
    )


def docker(*args: str) -> str:
    result = run(*args)
    result.check_returncode()
    return result.stdout


def status_of(url: str, body: dict | None = None) -> int:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    request = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310 - loopback
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - loopback
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def main() -> int:
    ids = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}").split()
    containers = [
        c
        for c in json.loads(docker("inspect", *ids))
        if c["Config"]["Labels"]["com.docker.compose.service"] not in {"testdb", "dev"}
    ]
    services = {c["Config"]["Labels"]["com.docker.compose.service"]: c for c in containers}
    needed = {"db", "gateway", "superset", "airflow-api", "airflow-scheduler"}
    check(needed <= set(services), "database, gateway, BI and orchestration are running")

    for service, info in sorted(services.items()):
        host, name = info["HostConfig"], info["Name"].lstrip("/")
        process = docker("exec", name, "cat", "/proc/1/status")
        fields = dict(line.split(":", 1) for line in process.splitlines() if ":" in line)
        check(fields["Uid"].split()[0] != "0", f"{service}: main process is not root")
        check(int(fields["CapEff"], 16) == 0, f"{service}: no effective capabilities")
        check(fields["NoNewPrivs"].strip() == "1", f"{service}: cannot gain privileges")
        check(not host["Privileged"], f"{service}: not privileged")
        check(bool(host["Memory"]) and bool(host["NanoCpus"]), f"{service}: memory and CPU limits")
        check(bool(host.get("PidsLimit")), f"{service}: process limit")
        bindings = [b for group in (host["PortBindings"] or {}).values() for b in group]
        ports = PUBLISHED.get(service, [])
        expected = [{"HostIp": "127.0.0.1", "HostPort": port} for port in ports]
        check(
            sorted(bindings, key=lambda b: b["HostPort"]) == expected,
            f"{service}: publishes {'loopback ' + ', '.join(ports) if ports else 'nothing'}",
        )
        if service == "gateway":
            networks = set(info["NetworkSettings"]["Networks"])
            check(f"{PROJECT}_data" not in networks, "gateway: not on the database network")
            mounts = [m["Destination"] for m in info["Mounts"]]
            check(not any("secrets" in m for m in mounts), "gateway: holds no secrets")
        elif service != "db":
            probe = run("exec", name, "python", "-c", EGRESS_PROBE)
            check(probe.returncode == 0, f"{service}: no outbound internet access")

    check(status_of("http://127.0.0.1:8188/api/v1/dashboard/") == 401, "BI API needs a login")
    check(status_of("http://127.0.0.1:8189/api/v2/dags") == 401, "Airflow API needs a login")
    wrong = {"username": "admin", "password": "wrong", "provider": "db"}
    check(
        status_of("http://127.0.0.1:8188/api/v1/security/login", wrong) == 401,
        "BI refuses a wrong password",
    )
    check(
        status_of("http://127.0.0.1:8189/auth/token", {"username": "admin", "password": "x"})
        == 401,
        "Airflow refuses a wrong password",
    )

    secrets = [p.read_text().strip() for p in (ROOT / "secrets").iterdir() if p.is_file()]
    logs = [run("logs", c["Id"]) for c in containers]
    visible = {
        "environment": json.dumps([c["Config"]["Env"] for c in containers]),
        "command lines": json.dumps([c["Config"]["Cmd"] for c in containers]),
        "logs": "".join(result.stdout + result.stderr for result in logs),
    }
    for place, text in visible.items():
        check(not any(s and s in text for s in secrets), f"no secret appears in container {place}")

    print(f"\n{len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
