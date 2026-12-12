import json
import stat

import pytest

from trane_watchdog.login_guard import (
    SALT_BYTES,
    SPACING_SECONDS,
    CredentialsRejected,
    LoginGuard,
    LoginTooSoon,
    SignInResult,
)


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def guard(tmp_path, clock, password="right", username="owner@example.invalid"):
    """A guard as a fresh process would build it, over the same data directory."""
    return LoginGuard(tmp_path / "logins.json", tmp_path / "login.salt", username, password, clock)


def ledger(tmp_path):
    return json.loads((tmp_path / "logins.json").read_text())


def test_attempt_recorded_before_and_after(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock)
    g.acquire()
    assert ledger(tmp_path)["attempts"] == [{"t": clock.now, "result": "pending"}]
    g.record(SignInResult.OK)
    assert ledger(tmp_path)["attempts"] == [{"t": clock.now, "result": "ok"}]
    assert g.totals() == {"ok": 1, "rejected": 0, "error": 0}
    assert not g.blocked()


def test_spacing_enforced_across_restart(tmp_path):
    clock = Clock()
    first = guard(tmp_path, clock)
    first.acquire()
    first.record(SignInResult.OK)
    clock.now += 30
    restarted = guard(tmp_path, clock)
    with pytest.raises(LoginTooSoon):
        restarted.acquire()
    assert not restarted.blocked()  # spacing is not a latch
    clock.now += SPACING_SECONDS - 30
    restarted.acquire()


def test_crash_mid_sign_in_still_counts_for_spacing(tmp_path):
    clock = Clock()
    guard(tmp_path, clock).acquire()  # never recorded: the process died
    clock.now += 10
    with pytest.raises(LoginTooSoon):
        guard(tmp_path, clock).acquire()


def test_no_daily_cap_on_successes(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock)
    for _ in range(30):
        g.acquire()
        g.record(SignInResult.OK)
        clock.now += SPACING_SECONDS
    g.acquire()
    assert g.totals()["ok"] == 30


def test_rejection_latch_survives_restart(tmp_path):
    clock = Clock()
    first = guard(tmp_path, clock, password="wrong")
    first.acquire()
    first.record(SignInResult.REJECTED)
    assert first.blocked()
    clock.now += 10 * SPACING_SECONDS
    restarted = guard(tmp_path, clock, password="wrong")
    assert restarted.blocked()
    with pytest.raises(CredentialsRejected):
        restarted.acquire()
    assert len(ledger(tmp_path)["attempts"]) == 1


def test_changed_credentials_get_exactly_one_attempt(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock, password="wrong")
    g.acquire()
    g.record(SignInResult.REJECTED)
    clock.now += SPACING_SECONDS
    fixed = guard(tmp_path, clock, password="also-wrong")
    assert not fixed.blocked()
    fixed.acquire()
    fixed.record(SignInResult.REJECTED)
    clock.now += SPACING_SECONDS
    with pytest.raises(CredentialsRejected):
        guard(tmp_path, clock, password="also-wrong").acquire()
    assert ledger(tmp_path)["totals"]["rejected"] == 2


def test_success_clears_the_latch(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock, password="wrong")
    g.acquire()
    g.record(SignInResult.REJECTED)
    clock.now += SPACING_SECONDS
    right = guard(tmp_path, clock, password="right")
    right.acquire()
    right.record(SignInResult.OK)
    assert ledger(tmp_path)["rejected"] is None
    # Even the old credentials would now get one try again.
    assert not guard(tmp_path, clock, password="wrong").blocked()


def test_error_does_not_latch(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock)
    g.acquire()
    g.record(SignInResult.ERROR)
    assert not g.blocked()
    assert g.totals() == {"ok": 0, "rejected": 0, "error": 1}
    clock.now += SPACING_SECONDS
    g.acquire()


def test_salt_created_once_with_mode_600(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock)
    g.acquire()
    salt = tmp_path / "login.salt"
    assert stat.S_IMODE(salt.stat().st_mode) == 0o600
    assert len(salt.read_bytes()) == SALT_BYTES
    before = salt.read_bytes()
    guard(tmp_path, clock).blocked()
    assert salt.read_bytes() == before


def test_ledger_never_holds_the_password(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock, password="hunter2-secret")
    g.acquire()
    g.record(SignInResult.REJECTED)
    text = (tmp_path / "logins.json").read_text()
    assert "hunter2-secret" not in text
    assert "owner@example.invalid" not in text


def test_damaged_salt_refuses_sign_in(tmp_path):
    (tmp_path / "login.salt").write_bytes(b"short")
    with pytest.raises(OSError, match="damaged"):
        guard(tmp_path, Clock()).acquire()


@pytest.mark.parametrize(
    "content",
    ["not json", "[1800000000]", '{"attempts": [], "rejected": null}', '{"attempts": "x"}'],
)
def test_unreadable_ledger_resets_and_waits(tmp_path, content):
    clock = Clock()
    (tmp_path / "logins.json").write_text(content)
    g = guard(tmp_path, clock)
    with pytest.raises(LoginTooSoon):
        g.acquire()
    assert ledger(tmp_path)["attempts"] == [{"t": clock.now, "result": "pending"}]
    clock.now += SPACING_SECONDS
    g.acquire()


def test_old_attempts_pruned_but_totals_kept(tmp_path):
    clock = Clock()
    g = guard(tmp_path, clock)
    g.acquire()
    g.record(SignInResult.OK)
    clock.now += 25 * 60 * 60
    g.acquire()
    assert len(ledger(tmp_path)["attempts"]) == 1
    assert g.totals()["ok"] == 1


def test_unwritable_ledger_raises(tmp_path):
    directory = tmp_path / "ro"
    directory.mkdir()
    directory.chmod(0o500)
    try:
        with pytest.raises(OSError):
            guard(directory, Clock()).acquire()
    finally:
        directory.chmod(0o700)
