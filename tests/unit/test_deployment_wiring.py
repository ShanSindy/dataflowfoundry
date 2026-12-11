"""Compose must create the warehouse before BI setup reads its columns."""

from pathlib import Path

import yaml

from dataflowfoundry.cli import _parser

SERVICES = yaml.safe_load((Path(__file__).resolve().parents[2] / "compose.yaml").read_text())[
    "services"
]
COMPLETED = {"condition": "service_completed_successfully"}


def test_bi_setup_waits_for_the_warehouse_to_exist():
    step = SERVICES["warehouse-init"]
    assert SERVICES["superset-init"]["depends_on"]["warehouse-init"] == COMPLETED
    assert step["depends_on"]["migrate"] == COMPLETED
    assert step["secrets"] == ["db_transform_password"]
    assert _parser().parse_args(step["command"]).command == "init-warehouse"
