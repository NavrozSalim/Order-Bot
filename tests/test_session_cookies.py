import json

from core.browser import SESSION_FILE, restore_session_cookies, save_session_cookies


class Ctx:
    def __init__(self, cookies=()):
        self._c, self.added = list(cookies), []

    def cookies(self):
        return self._c

    def add_cookies(self, c):
        self.added.extend(c)


SESSION = {"name": "s", "value": "1", "domain": ".ebay.com.au", "path": "/", "expires": -1, "httpOnly": True,
           "secure": True, "sameSite": "Lax", "partitionKey": "x"}
KEPT_BY_CHROME = {**SESSION, "name": "p", "expires": 1900000000}


def test_all_cookies_are_saved_and_restored(tmp_path):
    assert save_session_cookies(Ctx([SESSION, KEPT_BY_CHROME]), tmp_path) == 2
    saved = {c["name"]: c for c in json.loads((tmp_path / SESSION_FILE).read_text())}
    assert set(saved) == {"s", "p"} and "partitionKey" not in saved["s"]
    ctx = Ctx()
    assert restore_session_cookies(ctx, tmp_path) == 2
    got = {c["name"]: c["expires"] for c in ctx.added}
    assert got["s"] > 1_700_000_000 and got["p"] == 1900000000


def test_a_signed_out_run_does_not_wipe_the_sign_in(tmp_path):
    save_session_cookies(Ctx([SESSION]), tmp_path)
    save_session_cookies(Ctx([]), tmp_path)
    assert [c["name"] for c in json.loads((tmp_path / SESSION_FILE).read_text())] == ["s"]


def test_expired_cookies_are_dropped(tmp_path):
    save_session_cookies(Ctx([{**SESSION, "name": "old", "expires": 1000}]), tmp_path)
    assert restore_session_cookies(Ctx(), tmp_path) == 0


def test_nothing_saved_yet_is_fine(tmp_path):
    ctx = Ctx()
    assert restore_session_cookies(ctx, tmp_path) == 0 and ctx.added == []
