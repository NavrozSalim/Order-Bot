import pytest

from core import browser as cb
from core.errors import BrowserStartError


class Boom(Exception):
    pass


def account(tmp_path):
    return cb.Account(name="a", vendor="amazon", region="au", chrome_profile="p", user_data_dir=str(tmp_path), debug_port=0)


def session(monkeypatch, tmp_path, launches):
    """BrowserSession whose Playwright launch is scripted: each item is an exception to raise or a context."""
    calls = []

    class Chromium:
        def launch_persistent_context(self, *a, **k):
            calls.append(1)
            item = launches[len(calls) - 1]
            if isinstance(item, Exception):
                raise item
            return item

    class PW:
        chromium = Chromium()

        def stop(self):
            pass

    class Sync:
        def start(self):
            return PW()
    import playwright.sync_api as api
    monkeypatch.setattr(api, "sync_playwright", lambda: Sync())
    monkeypatch.setattr(cb, "_chrome_exe", lambda a: "chrome.exe")
    monkeypatch.setattr(cb, "keep_session_cookies", lambda a: None)
    monkeypatch.setattr(cb, "restore_session_cookies", lambda c, f: 0)
    monkeypatch.setattr(cb.time, "sleep", lambda s: None)
    return cb.BrowserSession(account(tmp_path)), calls


def test_short_error_is_one_line_without_the_call_log():
    e = Boom("BrowserType.launch_persistent_context: Target closed\nCall log:\n  - <launching> C:\\Program Files\\Chrome")
    assert cb.short_error(e) == "BrowserType.launch_persistent_context: Target closed"
    assert "\n" not in cb.short_error(Boom("a\n\nb   c"))


def test_second_try_succeeds_when_chrome_was_only_slow_to_close(monkeypatch, tmp_path):
    ctx = object()
    s, calls = session(monkeypatch, tmp_path, [Boom("closed\nCall log:\n - x"), ctx])
    assert s.__enter__().context is ctx and len(calls) == 2


def test_failure_message_is_one_line_and_says_which_chrome(monkeypatch, tmp_path):
    s, calls = session(monkeypatch, tmp_path, [Boom("closed\nCall log:\n - <launching> C:\\Program"), Boom("closed\nCall log:\n - x")])
    monkeypatch.setattr(cb, "chrome_on_profile", lambda f: 3)
    with pytest.raises(BrowserStartError) as err:
        s.__enter__()
    text = str(err.value)
    assert len(calls) == 2 and "\n" not in text and "Call log" not in text
    assert "3 Chrome process(es) are already open on this profile" in text


def test_failure_without_another_chrome_says_so(monkeypatch, tmp_path):
    s, _ = session(monkeypatch, tmp_path, [Boom("x"), Boom("x")])
    monkeypatch.setattr(cb, "chrome_on_profile", lambda f: 0)
    with pytest.raises(BrowserStartError) as err:
        s.__enter__()
    assert "No other Chrome is using the profile" in str(err.value)
