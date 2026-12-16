import threading

from security import ratelimit as rl


def test_allows_up_to_limit_then_blocks():
    results = [rl.check_and_consume("k1", 5, 60, now=1000.0).allowed for _ in range(7)]
    assert results == [True] * 5 + [False] * 2


def test_blocked_decision_reports_retry_after():
    for _ in range(3):
        rl.check_and_consume("k2", 3, 60, now=1000.0)
    d = rl.check_and_consume("k2", 3, 60, now=1000.0)
    assert not d.allowed and 1 <= d.retry_after <= 60


def test_window_slides_instead_of_resetting_at_the_boundary():
    # 10 requests at the very end of one window ...
    for _ in range(10):
        assert rl.check_and_consume("k3", 10, 60, now=1199.0).allowed
    # ... a fixed window would grant a fresh 10 one second later; the sliding window must not.
    assert not rl.check_and_consume("k3", 10, 60, now=1201.0).allowed
    # Halfway through the next window about half the weight has decayed.
    allowed = sum(rl.check_and_consume("k3", 10, 60, now=1230.0).allowed for _ in range(10))
    assert 3 <= allowed <= 7
    # A full window later everything has decayed.
    assert rl.check_and_consume("k3", 10, 60, now=1330.0).allowed


def test_retry_after_is_honest():
    for _ in range(10):
        rl.check_and_consume("k4", 10, 60, now=1199.0)
    d = rl.check_and_consume("k4", 10, 60, now=1201.0)
    assert not d.allowed
    assert rl.check_and_consume("k4", 10, 60, now=1201.0 + d.retry_after + 1).allowed


def test_keys_are_independent():
    assert rl.check_and_consume("a", 1, 60, now=5.0).allowed
    assert not rl.check_and_consume("a", 1, 60, now=5.0).allowed
    assert rl.check_and_consume("b", 1, 60, now=5.0).allowed


def test_concurrent_requests_never_exceed_limit():
    granted = []

    def hit():
        granted.append(rl.check_and_consume("race", 8, 600).allowed)

    threads = [threading.Thread(target=hit) for _ in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(granted) == 8


def test_acquire_blocking_gives_up_when_wait_is_too_long():
    for _ in range(2):
        rl.check_and_consume("budget", 2, 60)
    slept = []
    assert rl.acquire_blocking("budget", 2, 60, max_wait=3, sleep=slept.append) is False
    assert sum(slept) <= 3
