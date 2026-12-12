import json
import subprocess
import sys
from pathlib import Path

from trane_watchdog import telemetry

ROOT = Path(__file__).resolve().parents[1]


def run(env, tmp_path):
    return subprocess.run(
        [sys.executable, "-m", "trane_watchdog"],
        cwd=ROOT,
        env={"TRANE_DATA_DIR": str(tmp_path), **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_no_configuration_exits_2(tmp_path):
    result = run({}, tmp_path)
    assert result.returncode == 2
    entry = json.loads(result.stdout.strip())
    assert entry["msg"] == "TRANE_USERNAME is required"
    assert not (tmp_path / "logins.json").exists()


def test_unedited_template_exits_before_sign_in(tmp_path):
    result = run(
        {
            "TRANE_USERNAME": "owner@example.invalid",
            "TRANE_PASSWORD": "CHANGE_ME",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://CHANGE_ME:4318",
            "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Basic CHANGE_ME",
        },
        tmp_path,
    )
    assert result.returncode == 2
    assert "TRANE_PASSWORD still holds the CHANGE_ME placeholder" in result.stdout
    assert not (tmp_path / "logins.json").exists()


def test_otlp_reader_exports_every_60_seconds(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.invalid:4318")
    reader = telemetry.otlp_reader()
    try:
        assert reader._export_interval_millis == 60_000
        assert reader._exporter._endpoint == "http://collector.invalid:4318/v1/metrics"
    finally:
        reader.shutdown()


def test_compose_template_holds_only_placeholders():
    text = (ROOT / "compose.yaml").read_text()
    for name in (
        "TRANE_USERNAME",
        "TRANE_PASSWORD",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_HEADERS",
    ):
        [line] = [line for line in text.splitlines() if line.strip().startswith(f"{name}:")]
        assert "CHANGE_ME" in line, name
    assert "image: ghcr.io/mggarofalo/trane-watchdog:0.1" in text
    assert "ports:" not in text
