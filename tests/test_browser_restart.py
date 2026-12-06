from types import SimpleNamespace

import pytest

from core import pipeline
from core import results as R


class Lazy:
    def __init__(self):
        self.restarts = 0

    def restart(self):
        self.restarts += 1


def run(monkeypatch, outcomes):
    """_process with scripted per-attempt results; returns (result, lazy, vendor, attempts)."""
    seen, lazy, vendor = [], Lazy(), SimpleNamespace(block_restarts_left=0)

    def once(*a, **k):
        seen.append(vendor.block_restarts_left)
        return outcomes[len(seen) - 1]
    monkeypatch.setattr(pipeline, "_process_once", once)
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    res = pipeline._process(None, None, None, vendor, None, False, lazy)
    return res, lazy, vendor, seen


def fail(msg):
    return R.LineResult(status=R.FAILED, error=msg)


def test_blocked_page_closes_chrome_and_tries_again(monkeypatch):
    ok = R.LineResult(status=R.READY)
    res, lazy, vendor, seen = run(monkeypatch, [fail("PageBlockedError: EBAY AU blocked"), ok])
    assert res.status == R.READY and lazy.restarts == 1
    assert seen == [2, 1]            # restarts still allowed on each try
    assert vendor.block_restarts_left == 0


def test_gives_up_after_two_restarts_and_the_last_try_may_wait_for_a_person(monkeypatch):
    blocked = fail("PageBlockedError: still blocked")
    res, lazy, _, seen = run(monkeypatch, [blocked, blocked, blocked])
    assert res.status == R.FAILED and lazy.restarts == 2
    assert seen == [2, 1, 0]          # 0 on the last try: the vendor then waits for a person instead of raising


@pytest.mark.parametrize("error", ["VendorError: checkout did not open", "TargetClosedError: Page.click closed",
                                   "ChallengeError: login wall"])
def test_other_failures_never_restart_chrome(monkeypatch, error):
    res, lazy, _, seen = run(monkeypatch, [fail(error)])
    assert lazy.restarts == 0 and len(seen) == 1   # a failure late in checkout must not be run twice


def test_lazy_session_restart_closes_and_reopens():
    opened = []

    class S:
        def __enter__(self):
            opened.append("open")
            return self

        def __exit__(self, *a):
            opened.append("close")

    lazy = pipeline._LazySession(lambda acct: S(), None)
    lazy.get()
    lazy.restart()
    lazy.get()
    assert opened == ["open", "close", "open"]


def test_recheck_order_id_also_closes_chrome_and_tries_again(monkeypatch):
    """Recheck order ID: three cycles in all (two restarts); the last one may wait for a person."""
    seen, lazy, vendor = [], Lazy(), SimpleNamespace(block_restarts_left=0)
    blocked = R.LineResult(status=R.ORDER_NOT_FOUND, error="PageBlockedError: EBAY AU blocked the page after 10 reloads")

    def once(*a, **k):
        seen.append(vendor.block_restarts_left)
        return blocked
    monkeypatch.setattr(pipeline, "_lookup", once)
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    res = pipeline._lookup_with_restarts(None, None, vendor, lazy)
    assert res.status == R.ORDER_NOT_FOUND and lazy.restarts == 2 and seen == [2, 1, 0]
    assert vendor.block_restarts_left == 0


def test_recheck_order_id_other_failures_do_not_restart(monkeypatch):
    lazy, vendor = Lazy(), SimpleNamespace(block_restarts_left=0)
    monkeypatch.setattr(pipeline, "_lookup", lambda *a: R.LineResult(status=R.ORDER_NOT_FOUND, error="no matching order"))
    pipeline._lookup_with_restarts(None, None, vendor, lazy)
    assert lazy.restarts == 0
