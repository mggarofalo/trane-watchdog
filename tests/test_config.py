from pathlib import Path

import pytest

from trane_watchdog.config import ConfigError, load

VALID = {
    "TRANE_USERNAME": "owner@example.invalid",
    "TRANE_PASSWORD": "s3cret-pass",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318",
    "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Basic dGVzdDp0ZXN0",
}


def env(**overrides):
    merged = {**VALID, **overrides}
    return {k: v for k, v in merged.items() if v is not None}


def test_defaults():
    config = load(env())
    assert config.poll_interval == 120
    assert config.ledger_path == Path("/data/logins.json")
    assert config.state_file == Path("/data/nexia.conf")
    assert config.salt_path == Path("/data/login.salt")


def test_no_configuration():
    with pytest.raises(ConfigError, match="^TRANE_USERNAME is required$"):
        load({})


@pytest.mark.parametrize("name", list(VALID))
def test_each_required(name):
    with pytest.raises(ConfigError, match=f"^{name} is required$"):
        load(env(**{name: None}))
    with pytest.raises(ConfigError, match=f"^{name} is required$"):
        load(env(**{name: "  "}))


@pytest.mark.parametrize("name", list(VALID))
def test_placeholder_rejected(name):
    with pytest.raises(ConfigError) as err:
        load(env(**{name: "Authorization=Basic CHANGE_ME"}))
    assert str(err.value) == f"{name} still holds the CHANGE_ME placeholder"


@pytest.mark.parametrize("raw", ["30", "59", "abc", "120.5", "-1"])
def test_bad_interval(raw):
    with pytest.raises(ConfigError, match="at least 60"):
        load(env(TRANE_POLL_INTERVAL=raw))


def test_interval_and_data_dir_set():
    config = load(env(TRANE_POLL_INTERVAL="300", TRANE_DATA_DIR="/srv/trane"))
    assert config.poll_interval == 300
    assert config.ledger_path == Path("/srv/trane/logins.json")


def test_secrets_never_in_messages_or_repr():
    config = load(env())
    assert "s3cret-pass" not in repr(config)
    for bad in (env(TRANE_POLL_INTERVAL="x"), env(OTEL_EXPORTER_OTLP_HEADERS="CHANGE_ME")):
        with pytest.raises(ConfigError) as err:
            load(bad)
        assert "s3cret-pass" not in str(err.value)
        assert "dGVzdDp0ZXN0" not in str(err.value)


TOKEN = "t" * 32
AGENT = {"TRANE_MCP_TOKEN": TOKEN, "TRANE_MCP_ALLOWED_HOSTS": "192.168.1.74:8787"}


def test_agent_access_off_by_default():
    config = load(env())
    assert config.mcp_token is None
    assert config.write_zones == frozenset()
    assert (str(config.heat_range), str(config.cool_range)) == ("60-74", "72-85")


def test_agent_access_defaults():
    config = load(env(**AGENT))
    assert config.mcp_token == TOKEN
    assert config.mcp_allowed_hosts == ("192.168.1.74:8787",)
    assert config.write_zones == frozenset()
    assert TOKEN not in repr(config)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"TRANE_MCP_TOKEN": "abc"}, "TRANE_MCP_TOKEN must be at least 32 characters"),
        (
            {"TRANE_MCP_TOKEN": "CHANGE_ME" + "x" * 30},
            "TRANE_MCP_TOKEN still holds the CHANGE_ME placeholder",
        ),
        (
            {"TRANE_MCP_ALLOWED_HOSTS": None},
            "TRANE_MCP_ALLOWED_HOSTS is required with TRANE_MCP_TOKEN",
        ),
        (
            {"TRANE_SCHEDULE_WRITE_ZONES": "Basement"},
            "TRANE_NTFY_URL is required with TRANE_SCHEDULE_WRITE_ZONES",
        ),
        (
            {"TRANE_SCHEDULE_WRITE_ZONES": "Basement", "TRANE_MCP_TOKEN": None},
            "TRANE_MCP_TOKEN is required with TRANE_SCHEDULE_WRITE_ZONES",
        ),
        ({"TRANE_SCHEDULE_HEAT_RANGE": "74-60"}, "TRANE_SCHEDULE_HEAT_RANGE must be"),
        ({"TRANE_SCHEDULE_COOL_RANGE": "72"}, "TRANE_SCHEDULE_COOL_RANGE must be"),
        ({"TRANE_SCHEDULE_COOL_RANGE": "72.5-80"}, "TRANE_SCHEDULE_COOL_RANGE must be"),
        ({"TRANE_NTFY_URL": "ftp://ntfy.invalid/topic"}, "TRANE_NTFY_URL must be an http"),
    ],
)
def test_agent_settings_rejected(overrides, message):
    with pytest.raises(ConfigError) as info:
        load(env(**{**AGENT, **overrides}))
    assert str(info.value).startswith(message)


def test_short_token_never_in_message():
    with pytest.raises(ConfigError) as info:
        load(env(**{**AGENT, "TRANE_MCP_TOKEN": "short-secret-value"}))
    assert "short-secret-value" not in str(info.value)


def test_write_settings():
    config = load(
        env(
            **AGENT,
            TRANE_SCHEDULE_WRITE_ZONES="Basement, Living Room",
            TRANE_SCHEDULE_HEAT_RANGE="58-72",
            TRANE_NTFY_URL="https://ntfy.sh/secret-topic",
        )
    )
    assert config.write_zones == frozenset({"Basement", "Living Room"})
    assert str(config.heat_range) == "58-72"
    assert "secret-topic" not in repr(config)
