"""Open a bot profile so you can sign in to a shop once; the sign-in is kept for the bot.

    python open_profile.py "Profile 2" ebay
    python open_profile.py "Default" amazon
    python open_profile.py "Profile 1" costway
    python open_profile.py "Kogan Seller"              (no shop: just opens the profile)
    python open_profile.py "Profile 2" https://www.ebay.com.au/itm/115806720072

The profile is chrome-profiles/<name>, the one the bot uses. The window is the bot's own kind of Chrome (the same one
it buys with), with the sign-in it saved last time put back. While the window is open the sign-in is saved for the
bot every few seconds, and once more when you close it, so it is there on the next order. (A plain Chrome window
forgets a shop's "session" sign-in when it closes; this one does not.)

With a shop name it opens that shop and tells you whether the profile is signed in ("signed in as Afraz"), signed
out, or shows the shop's blocked page. Sign in to the shop only (not to Chrome / Google), tick "Stay signed in" /
"Remember me", then close the window. Leave this command window open until you have closed Chrome.

    python open_profile.py "Profile 2" ebay --plain    the old way: a plain Chrome window, nothing saved
"""
import re
import subprocess
import sys

from core.browser import Account, BrowserSession, _chrome_exe, keep_session_cookies, launch_args

SAVE_EVERY_S = 5
SITES = {
    "amazon": "https://www.amazon.com.au/",
    "ebay": "https://www.ebay.com.au/",
    "costway": "https://au.costway.com/",
    "costco": "https://www.costco.com.au/",
    "vevor": "https://au.vevor.com/",
}
SIGN_IN_URL_PARTS = ("/ap/signin", "signin.ebay", "/signin", "/sign-in", "/login", "/account/login")
BLOCK_PHRASES = ("pardon our interruption", "access denied", "too many requests", "temporarily unavailable",
                 "we're experiencing technical", "this site can't be reached")
EBAY_SIGNED_OUT = ["#gh a[href*='signin.ebay']:visible", "header a[href*='signin.ebay']:visible",
                   "#gh-ug a[href*='signin']:visible", "#gh-ug-flex a[href*='signin']:visible"]


def _text(page):
    try:
        return page.inner_text("body") or ""
    except Exception:
        return ""


def _count(page, sel):
    try:
        return page.locator(sel).count()
    except Exception:
        return 0


def sign_in_state(page, site):
    """('signed in', name) / ('signed out', '') / ('blocked', '') / ('unknown', '') for the page shown."""
    text = _text(page)
    low = text.lower()
    url = (getattr(page, "url", "") or "").lower()
    if any(p in low for p in BLOCK_PHRASES):
        return "blocked", ""
    if any(p in url for p in SIGN_IN_URL_PARTS) or _count(page, "input[type=password]:visible"):
        return "signed out", ""
    if site == "ebay":
        m = re.search(r"\b(?:G'day|G’day|Hi)\s+([^!\n]{1,40})!", text)
        if m:
            return "signed in", m.group(1).strip()
        if any(_count(page, s) for s in EBAY_SIGNED_OUT) or "sign in or register" in low:
            return "signed out", ""
    elif site == "amazon":
        m = re.search(r"Hello,\s*([^\n]{1,40})", text)
        if m:
            name = m.group(1).strip()
            return ("signed out", "") if name.lower().startswith("sign in") else ("signed in", name)
    elif site == "costway":
        if _count(page, "a[href*='customer/account/logout']"):
            return "signed in", ""
        if _count(page, "a[href*='customer/account/login']:visible"):
            return "signed out", ""
    return "unknown", ""


def describe(state, name, site):
    shop = site or "the shop"
    if state == "signed in":
        return f"signed in to {shop}" + (f" as {name}" if name else "") + ". You can close the window."
    if state == "signed out":
        return f"NOT signed in to {shop}: sign in now in the Chrome window (tick 'Stay signed in')."
    if state == "blocked":
        return f"{shop} shows its blocked / error page (not a sign-in problem)."
    return "could not tell whether it is signed in; check the window."


def keep_open(session, site, say=print, sleep_ms=SAVE_EVERY_S * 1000):
    """Until the person closes Chrome: save the sign-in every few seconds and say when the sign-in state changes.
    Returns how many cookies the last save kept."""
    last_state, saved = None, 0
    while True:
        try:
            pages = list(session.context.pages)
        except Exception:
            pages = []
        if not pages:
            break
        current = pages[-1]
        if site:
            state, name = sign_in_state(current, site)
            if state != last_state:
                say("  now: " + describe(state, name, site))
                last_state = state
        try:
            current.wait_for_timeout(sleep_ms)
        except Exception:
            break  # the window was closed while waiting
        n = session.save_cookies()
        if n:
            saved = n
    return saved


def open_plain(acct, url):
    folder = acct.profile_dir()
    folder.mkdir(parents=True, exist_ok=True)
    keep_session_cookies(acct)
    subprocess.Popen([_chrome_exe(acct), f"--user-data-dir={folder}", *launch_args(acct)] + ([url] if url else []))
    print(f"Opened '{acct.name}' ({folder}) in a plain Chrome window. Nothing is saved for the bot from it.")


def main(argv=None, session_cls=BrowserSession, say=print):
    args = list(sys.argv[1:] if argv is None else argv)
    plain = "--plain" in args
    args = [a for a in args if a != "--plain"]
    if not args:
        raise SystemExit(__doc__)
    name = args[0]
    site = (args[1].strip() if len(args) > 1 else "").lower()
    url = site if site.startswith("http") else SITES.get(site, "")
    if site and not url:
        raise SystemExit(f"Unknown shop {site!r}: use {', '.join(SITES)} or a web address.")
    shop = site if site in SITES else next((s for s in SITES if f"{s}." in url), "")
    # debug_port 0: never attach to some other Chrome that happens to be open with a debugging port.
    acct = Account(name=name, vendor="", region="", chrome_profile=name, debug_port=0)
    if plain:
        return open_plain(acct, url)
    say(f"Opening '{name}' ({acct.profile_dir()}) in the bot's Chrome. Sign in to the shop only, tick "
        "'Stay signed in' / 'Remember me', then close the Chrome window. Leave this window open until then.")
    with session_cls(acct) as session:
        page = session.new_page()
        if url:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
            except Exception as e:
                say(f"  the shop page did not load ({type(e).__name__}); open it yourself in the window")
        saved = keep_open(session, shop, say)
    say(f"Chrome closed. Sign-in saved for the bot ({saved} cookies) in {acct.profile_dir()}.")
    return saved


if __name__ == "__main__":
    main()
