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


def test_only_session_cookies_are_saved_and_restored_with_an_expiry(tmp_path):
    assert save_session_cookies(Ctx([SESSION, KEPT_BY_CHROME]), tmp_path) == 1
    saved = json.loads((tmp_path / SESSION_FILE).read_text())
    assert [c["name"] for c in saved] == ["s"] and "partitionKey" not in saved[0] and "expires" not in saved[0]
    ctx = Ctx()
    assert restore_session_cookies(ctx, tmp_path) == 1
    assert ctx.added[0]["name"] == "s" and ctx.added[0]["expires"] > 1_700_000_000   # no longer a session cookie


def test_nothing_saved_yet_is_fine(tmp_path):
    ctx = Ctx()
    assert restore_session_cookies(ctx, tmp_path) == 0 and ctx.added == []
