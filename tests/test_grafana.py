"""The Grafana files may only query what the telemetry contract exports."""

import json
import re
from pathlib import Path

from tests.test_telemetry import ALL_METRICS, ALLOWED_LABELS

GRAFANA = Path(__file__).resolve().parents[1] / "grafana"
SELECTOR = re.compile(r"\b(trane_[a-z0-9_]+)(\{[^}]*\})?")
LABEL = re.compile(r"(\w+)\s*(?:=~|!=|!~|=)")


def queries() -> list[str]:
    dashboard = json.loads((GRAFANA / "trane.json").read_text())
    exprs = [t["expr"] for panel in dashboard["panels"] for t in panel["targets"]]
    rules = (GRAFANA / "trane.yaml").read_text()
    exprs += re.findall(r"expr: (.+)", rules)
    exprs += re.findall(r"expr: \|\n((?:\s{16}.*\n)+)", rules)
    return exprs


def test_every_query_uses_contract_metrics_with_job():
    found = set()
    for expr in queries():
        for name, labels in SELECTOR.findall(expr):
            found.add(name)
            assert name in ALL_METRICS, f"{name} is not exported"
            assert labels and 'job="trane-watchdog"' in labels, f"{name} without job in {expr}"
            assert set(LABEL.findall(labels)) <= ALLOWED_LABELS | {"job"}, expr
    assert "trane_zone_temperature_fahrenheit" in found
    assert "trane_login_blocked" in found


def test_dashboard_identity_matches_alert_links():
    dashboard = json.loads((GRAFANA / "trane.json").read_text())
    assert dashboard["uid"] == "trane-watchdog"
    rules = (GRAFANA / "trane.yaml").read_text()
    assert set(re.findall(r"dashboard_url: (\S+)", rules)) == {"/d/trane-watchdog"}


def test_alert_rule_uids():
    rules = (GRAFANA / "trane.yaml").read_text()
    assert re.findall(r"- uid: (\S+)", rules) == [
        "trane-telemetry-missing",
        "trane-polls-failing",
        "trane-signin-blocked",
        "trane-excess-signins",
        "trane-thermostat-offline",
        "trane-zone-cold",
        "trane-heating-behind",
    ]
    assert "folder: Trane" in rules
