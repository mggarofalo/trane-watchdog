import json

import pytest

from trane_watchdog.login_guard import (
    LIMIT,
    WINDOW_SECONDS,
    CredentialsRejected,
    LoginBudgetExhausted,
    LoginGuard,
)


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_records_before_returning(tmp_path):
    clock = Clock()
    guard = LoginGuard(tmp_path / "logins.json", clock)
    guard.acquire()
    assert json.loads((tmp_path / "logins.json").read_text()) == [clock.now]
    assert guard.attempts_last_24h() == 1
    assert not guard.blocked()


def test_seventh_sign_in_refused(tmp_path):
    clock = Clock()
    guard = LoginGuard(tmp_path / "logins.json", clock)
    for _ in range(LIMIT):
        clock.now += 60
        guard.acquire()
    assert guard.blocked()
    with pytest.raises(LoginBudgetExhausted):
        guard.acquire()
    assert guard.attempts_last_24h() == LIMIT


def test_budget_survives_restart_and_frees_up(tmp_path):
    clock = Clock()
    first = LoginGuard(tmp_path / "logins.json", clock)
    for _ in range(LIMIT):
        clock.now += 60
        first.acquire()
    second = LoginGuard(tmp_path / "logins.json", clock)  # a new process
    with pytest.raises(LoginBudgetExhausted):
        second.acquire()
    clock.now += WINDOW_SECONDS - 6 * 60 + 61  # the oldest attempt is now > 24 h old
    second.acquire()
    assert second.attempts_last_24h() == LIMIT


def test_corrupt_ledger_blocks_for_a_window(tmp_path):
    clock = Clock()
    (tmp_path / "logins.json").write_text("not json")
    guard = LoginGuard(tmp_path / "logins.json", clock)
    with pytest.raises(LoginBudgetExhausted):
        guard.acquire()
    assert json.loads((tmp_path / "logins.json").read_text()) == [clock.now] * LIMIT
    clock.now += WINDOW_SECONDS
    guard.acquire()


@pytest.mark.parametrize("content", ['{"a": 1}', '["x"]', "[true]"])
def test_wrong_shape_is_corrupt(tmp_path, content):
    (tmp_path / "logins.json").write_text(content)
    assert LoginGuard(tmp_path / "logins.json", Clock()).blocked()


def test_rejection_latches(tmp_path):
    guard = LoginGuard(tmp_path / "logins.json", Clock())
    guard.reject()
    assert guard.rejected and guard.blocked()
    with pytest.raises(CredentialsRejected):
        guard.acquire()
    assert not (tmp_path / "logins.json").exists()


def test_unwritable_ledger_raises(tmp_path):
    directory = tmp_path / "ro"
    directory.mkdir()
    directory.chmod(0o500)
    try:
        with pytest.raises(OSError):
            LoginGuard(directory / "logins.json", Clock()).acquire()
    finally:
        directory.chmod(0o700)
