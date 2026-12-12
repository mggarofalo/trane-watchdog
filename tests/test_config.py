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
