import json
import subprocess
import sys
from pathlib import Path

import pytest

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
    assert "image: ghcr.io/mggarofalo/trane-watchdog:0.2" in text
    active = [line for line in text.splitlines() if not line.strip().startswith("#")]
    assert not any("ports:" in line for line in active)
    assert not any(name in line for line in active for name in ("TRANE_MCP_", "TRANE_SCHEDULE_"))


def _spaced_ledger(data_dir):
    """A ledger whose last attempt is 'now', so the guard refuses to sign in."""
    import time

    (data_dir / "logins.json").write_text(
        json.dumps(
            {
                "attempts": [{"t": time.time(), "result": "pending"}],
                "rejected": None,
                "totals": {"ok": 0, "rejected": 0, "error": 0},
            }
        )
    )


def _start(env, tmp_path):
    _spaced_ledger(tmp_path)
    return subprocess.Popen(
        [sys.executable, "-m", "trane_watchdog"],
        cwd=ROOT,
        env={
            "PATH": "/usr/bin:/bin",
            "TRANE_DATA_DIR": str(tmp_path),
            "TRANE_USERNAME": "owner@example.invalid",
            "TRANE_PASSWORD": "not-a-real-password",
            # Nothing listens on the discard port; no real collector is contacted.
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:9",
            "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Basic dGVzdA==",
            **env,
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_for(process, event, timeout=20):
    import select
    import time

    deadline = time.monotonic() + timeout
    seen = []
    while time.monotonic() < deadline:
        ready, _, _ = select.select([process.stdout], [], [], 0.5)
        if ready:
            line = process.stdout.readline()
            if not line:
                break
            seen.append(line)
            if f'"event": "{event}"' in line:
                return seen
    raise AssertionError(f"no {event} line; output: {''.join(seen)[-2000:]}")


def _port_free(port):
    import socket

    probe = socket.socket()
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


@pytest.mark.parametrize("agent_access", [False, True])
def test_sigterm_stops_within_docker_grace(tmp_path, agent_access):
    import signal
    import time

    if agent_access and not _port_free(8787):
        pytest.skip("port 8787 is in use on this machine")
    env = (
        {"TRANE_MCP_TOKEN": "z" * 40, "TRANE_MCP_ALLOWED_HOSTS": "127.0.0.1:8787"}
        if agent_access
        else {}
    )
    process = _start(env, tmp_path)
    try:
        lines = _wait_for(process, "mcp_listening" if agent_access else "poll_failed")
        time.sleep(1)
        start = time.monotonic()
        process.send_signal(signal.SIGTERM)
        out, _ = process.communicate(timeout=10)
        assert time.monotonic() - start < 10
    finally:
        if process.poll() is None:
            process.kill()
    output = "".join(lines) + out
    assert process.returncode == 0, output
    assert '"event": "stop"' in output
    assert ('"event": "mcp_listening"' in output) is agent_access
    assert '"event": "signed_in"' not in output
    assert "z" * 40 not in output
    assert "Traceback" not in output
    assert '"logger": "uvicorn' not in output


def test_busy_port_disables_agent_access_but_keeps_polling(tmp_path):
    import signal
    import socket

    if not _port_free(8787):
        pytest.skip("port 8787 is in use on this machine")
    holder = socket.socket()
    holder.bind(("0.0.0.0", 8787))
    holder.listen()
    try:
        process = _start(
            {"TRANE_MCP_TOKEN": "z" * 40, "TRANE_MCP_ALLOWED_HOSTS": "127.0.0.1:8787"}, tmp_path
        )
        try:
            lines = _wait_for(process, "mcp_failed")
            assert process.poll() is None
            process.send_signal(signal.SIGTERM)
            out, _ = process.communicate(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
    finally:
        holder.close()
    output = "".join(lines) + out
    assert process.returncode == 0, output
    assert '"event": "poll_failed"' in output  # the poller ran (refused by the spacing)
