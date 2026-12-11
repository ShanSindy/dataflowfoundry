"""Shared helpers for the host scripts that drive a Compose project. Standard library only."""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKER = shutil.which("docker") or "docker"


class Stack:
    def __init__(self, project: str) -> None:
        self.project = project

    def run(self, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(  # noqa: S603 - arguments come from these scripts
            [DOCKER, "compose", "-p", self.project, *args],
            cwd=ROOT,
            input=stdin,
            capture_output=True,
            check=False,
        )

    def compose(self, *args: str, stdin: bytes | None = None) -> bytes:
        result = self.run(*args, stdin=stdin)
        if result.returncode:
            detail = result.stderr.decode(errors="replace")[-2000:]
            raise SystemExit(f"docker compose {' '.join(args[:3])} failed:\n{detail}")
        return result.stdout

    def pipeline(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        """One pipeline command. The caller reads the exit code."""
        return self.run("run", "--rm", "--no-deps", "-T", "pipeline", *args)

    def tool(self, program: str, *args: str, stdin: bytes | None = None) -> bytes:
        """Another program in the pipeline image, with the data volume mounted."""
        return self.compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            program,
            "pipeline",
            *args,
            stdin=stdin,
        )

    def query(self, sql: str) -> str:
        psql = 'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At'
        output = self.compose("exec", "-T", "db", "sh", "-c", psql, stdin=sql.encode())
        return output.decode().strip()

    def facts(self) -> dict[str, str]:
        """What a restored or recovered copy must reproduce exactly."""
        staging = self.query(
            "select string_agg(format('select count(*) c from %I.%I', schemaname, tablename),"
            " ' union all ') from pg_tables where schemaname = 'staging'"
        )
        return {
            "loaded_deliveries": self.query(
                "select count(*) from ops.delivery where state = 'loaded'"
            ),
            "staging_rows": self.query(f"select sum(c) from ({staging}) t"),  # noqa: S608
            "rejected_rows": self.query("select count(*) from ops.rejection"),
            "order_lines": self.query("select count(*) from marts.fct_order_line"),
            "net_sales_cents": self.query(
                "select sum(net_cents) from marts.fct_order_line where not is_cancelled"
            ),
            "units_on_hand": self.query("select sum(on_hand) from marts.fct_inventory_snapshot"),
        }

    def fresh(self) -> None:
        """An empty database with the schema applied. Deletes this project's volumes."""
        self.destroy()
        self.compose("up", "-d", "--wait", "db")
        self.compose("run", "--rm", "migrate")

    def destroy(self) -> None:
        if self.project == "dataflowfoundry":
            raise SystemExit("refusing to delete the demo project's volumes")
        self.compose("--profile", "tools", "down", "-v", "--remove-orphans")
