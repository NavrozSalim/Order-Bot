"""Shared vendor behaviour: selector helpers, challenge detection, stock reading, cart clearing.

The bot never solves captchas or 2FA. When one shows up it waits for the person at the laptop (core.attention);
if nobody clears it in time the line fails and the run goes on.
Selectors in the vendor modules are best-effort starting points and need a supervised dry-run per vendor.
"""
import logging
import random
import re

from core.address import AU_STATES, VALID_STATE_CODES, is_po_box, state_name
from core.price import parse_price
from core.attention import wait_for_human
from core.stock import IN_STOCK_NO_NUMBER, parse_stock
from . import product_id

log = logging.getLogger("orderbot")


class VendorError(Exception):
    pass


class PageBlockedError(VendorError):
    """The shop's blocked page stayed after reloading (or the window closed). Raised only while a product page
    is being opened, before anything is in the cart, so the line may safely be started again in a new Chrome."""


class ChallengeError(VendorError):
    pass


class RefusedLine(VendorError):
    pass


CHALLENGES = [
    ("captcha", ["captcha", "enter the characters you see", "verify you are human", "verify you're human",
                 "are you a robot", "unusual traffic", "press & hold", "robot check", "please verify yourself",
                 "verify yourself to continue", "checking your browser"]),
    ("2fa", ["two-step verification", "2-step verification", "one-time password", "enter the code we sent",
             "enter the verification code", "approve the notification"]),
    # Amazon's "are you a person" page with only a Continue shopping button. The bot never clicks it: the person
    # at the laptop does, like a captcha.
    ("check", ["click the button below to continue shopping"]),
]
# Amazon US sends a visitor it wants to check to one of these addresses, whatever the page then says.
CHECK_URL_RE = re.compile(r"^https?://(?:www\.)?amazon\.com/(?:checkpoint/|errors/validatecaptcha)", re.I)
# What such a page is about: its title and headings (its many menu links say nothing).
_HEADINGS_JS = r"""() => [document.title, ...[...document.querySelectorAll('h1, h2, h3, h4, form button, form [role=button]')]
  .filter(e => e.getBoundingClientRect().height > 0).slice(0, 8).map(e => e.innerText)]
  .map(t => (t || '').replace(/\s+/g, ' ').trim()).filter(Boolean).join(' | ').slice(0, 300)"""
LOGIN_URL_PARTS = ["/ap/signin", "signin.ebay", "/signin", "/sign-in", "/login", "/account/login"]
# A captcha drawn in a frame (hCaptcha, reCAPTCHA, Arkose ...) and big enough to see: the invisible reCAPTCHA badge
# and tiny tracking frames do not count.
_CAPTCHA_FRAME_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const big = f => { const r = f.getBoundingClientRect(); return vis(f) && r.width >= 150 && r.height >= 60; };
  return [...document.querySelectorAll('iframe')].some(f => big(f) && !/size=invisible/i.test(f.src || '')
    && /captcha|challenge|arkose|funcaptcha/i.test((f.src || '') + ' ' + (f.title || '') + ' ' + (f.name || '')));
}"""


# ---- the store's own card -------------------------------------------------------------------------------------
# One purchase account can hold several saved cards, one per store. agent.json on the laptop says which:
#   "store_cards": {"WMS": "5460", "ZAK": "6321", "INHA": "4002"}
# (the store's name as on the web app, case and spaces ignored; the last 4 digits of the card).
def _norm_store(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().lower()


def card_for_store(store_name, root=None):
    """Last 4 digits of the card agent.json "store_cards" sets for this store, or ""."""
    import json

    from core.browser import ROOT

    want = _norm_store(store_name)
    if not want:
        return ""
    try:
        cards = json.loads(((root or ROOT) / "agent.json").read_text(encoding="utf-8-sig")).get("store_cards") or {}
    except Exception:
        return ""
    for name, card in (cards.items() if isinstance(cards, dict) else []):
        if _norm_store(name) == want:
            digits = re.sub(r"\D", "", str(card or ""))
            return digits[-4:] if len(digits) >= 4 else ""
    return ""


# How a page writes a saved card: "ending in 5460", "•••• 5460", "xxxx5460", "Visa 5460".
_CARD_BEFORE = r"(?:ending\s+(?:in|with)\s*|[•·*]+\s*|x{2,}-?\s*|(?:visa|mastercard|master\s*card|amex|american\s+express|discover)\s+)"


def card_shown(text, digits):
    """True when ``text`` shows the saved card ending in ``digits``."""
    return bool(digits) and re.search(_CARD_BEFORE + re.escape(digits) + r"\b", text or "", re.I) is not None


_ONE_CARD = re.compile(r"(?:ending\s+(?:in|with)|visa|master\s*card|amex|american\s+express|discover)[\s•·*x.]*(\d{4})\b", re.I)


def shown_card(text):
    """"Card-5460" when ``text`` shows exactly one saved card, else ""."""
    cards = set(_ONE_CARD.findall(text or ""))
    return f"Card-{cards.pop()}" if len(cards) == 1 else ""


# The saved card ending in the digits, on a payment page: 'checked' (already ticked), 'marked' (its radio, or the
# row around it, marked for a real click), 'tile' (a plain button, marked for a click) or '' (not found).
MARK_CARD_JS = r"""(digits) => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const re = new RegExp('""" + _CARD_BEFORE.replace("\\", "\\\\") + r"""' + digits + '\\b', 'i');
  const label = e => ((e.innerText || '') + ' ' + (e.getAttribute('aria-label') || '')).replace(/\s+/g, ' ');
  const radios = 'input[type=radio], [role=radio]';
  // the row of one radio: its parents up to the one that also holds another radio
  const rowOf = r => { let e = r; for (let i = 0; i < 6 && e.parentElement; i++) {
    if (e.parentElement.querySelectorAll(radios).length > 1) break; e = e.parentElement; } return e; };
  document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  for (const r of document.querySelectorAll(radios)) {
    const box = document.querySelector('label[for="' + r.id + '"]') || r.closest('label') || rowOf(r);
    if (!vis(r) && !(box && vis(box))) continue;   // in a list that is not open
    if (!re.test(label(r) + ' ' + (box ? label(box) : ''))) continue;
    if (r.checked || r.getAttribute('aria-checked') === 'true') return 'checked';
    (vis(r) ? r : box).setAttribute('data-orderbot-click', '1');
    return 'marked';
  }
  const hit = [...document.querySelectorAll('button, [role=button], label')].find(e => vis(e) && re.test(label(e)));
  if (!hit) return '';
  if (hit.getAttribute('aria-pressed') === 'true' || hit.getAttribute('aria-checked') === 'true'
      || /selected/i.test(hit.className)) return 'checked';
  hit.setAttribute('data-orderbot-click', '1');
  return 'tile';
}"""


# The visible radios' own rows, as text: which saved cards a payment page lists.
_CARD_ROWS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const radios = 'input[type=radio], [role=radio]';
  const rowOf = r => { let e = r; for (let i = 0; i < 6 && e.parentElement; i++) {
    if (e.parentElement.querySelectorAll(radios).length > 1) break; e = e.parentElement; } return e; };
  return [...document.querySelectorAll(radios)].map(r => [r, document.querySelector('label[for="' + r.id + '"]')
      || r.closest('label') || rowOf(r)]).filter(([r, box]) => vis(r) || vis(box))
    .map(([r, box]) => ((r.getAttribute('aria-label') || '') + ' ' + (box.innerText || '')).replace(/\s+/g, ' ').slice(0, 300));
}"""
_CARD_RE = re.compile(_CARD_BEFORE + r"(\d{4})\b", re.I)


def listed_cards(page):
    """Last 4 digits of the saved cards a payment page lists to choose from ([] when the list is not open)."""
    try:
        rows = page.evaluate(_CARD_ROWS_JS) or []
        return list(dict.fromkeys(d for row in rows for d in _CARD_RE.findall(row)))
    except Exception:
        return []


SHOW_MORE_CARDS = ["button:text-is('Show more')", "a:text-is('Show more')", "a:has-text('Show more payment')",
                   "button:has-text('Show more payment')"]
CARD_LOOK_MS = 1000
CARD_WAIT_MS = 40000         # the saved cards can take this long to be drawn
CARD_LISTED_WAIT_MS = 8000   # other cards are listed and this store's is not: it is not coming
CARD_CLICKS = 3


# Human pace: pages finish loading, then a short random pause; typing is key by key.
PAUSE_MIN_MS, PAUSE_MAX_MS = 400, 900
TYPE_DELAY_MS = (30, 80)
# How long settle() waits for every image and script after the page is usable. Buttons and fields are
# waited for on their own (find_required), so a slow advert or image must not hold up each step.
LOAD_WAIT_MS = 6000
FIND_TRIES = 3          # a required button / field is looked for 3 times
FIND_WAIT_MS = 10000    # each look waits up to 10 s


def pause(page, lo=PAUSE_MIN_MS, hi=PAUSE_MAX_MS):
    try:
        page.wait_for_timeout(random.randint(lo, hi))
    except Exception:
        pass


def settle(page, ms=800):
    try:
        page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    try:
        page.wait_for_load_state("load", timeout=LOAD_WAIT_MS)  # images and scripts, like a person waiting
    except Exception:
        pass
    try:
        page.wait_for_timeout(ms)
    except Exception:
        pass
    pause(page)


NAV_TIMEOUT_MS = 60000


def goto(page, url):
    """Open a page; slow shops (Costway) get 60 s and one retry that only waits for the first response."""
    log.info("      open %s", str(url).split("?")[0][:150])
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    except Exception as first:
        if "timeout" not in str(first).lower():
            raise
        try:
            page.goto(url, wait_until="commit", timeout=NAV_TIMEOUT_MS)
        except Exception:
            raise VendorError(f"page did not load in {NAV_TIMEOUT_MS // 1000}s: {url}") from None
        settle(page, 4000)


def body_text(page):
    try:
        return page.inner_text("body")
    except Exception:
        return ""


def wait_visible(page, selectors, max_ms=2500, step_ms=250):
    """The first visible element of any of ``selectors``, all checked together every ``step_ms`` for up to
    ``max_ms`` (first_visible waits for each selector in turn, so several missing lists add up)."""
    waited = 0
    while True:
        for sel in selectors:
            try:
                loc = page.locator(f"{sel} >> visible=true")
                if loc.count():
                    return loc.first
            except Exception:
                continue
        if waited >= max_ms:
            return None
        try:
            page.wait_for_timeout(step_ms)
        except Exception:
            return None
        waited += step_ms


def first_visible(page, selectors, timeout=2500):
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            n = page.locator(sel).count()
            if n == 0:
                continue
            loc.wait_for(state="visible", timeout=timeout)
        except Exception:
            # The first match may be a hidden copy (Costway has several); take the first visible one.
            if not n or n < 2:
                continue
            try:
                loc = page.locator(f"{sel} >> visible=true").first
                loc.wait_for(state="visible", timeout=1000)
            except Exception:
                continue
        return loc
    return None


CLICK_TRIES = 3


def click_loc(page, loc, tries=CLICK_TRIES):
    """Click with 3 tries. Between tries: close marketing popups, scroll to the element, wait 2 s.
    Last resort: click it from the page's own script (gets past an overlay covering the button)."""
    last = None
    url_before = getattr(page, "url", None)
    for attempt in range(tries):
        scroll_to(loc)
        try:
            loc.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        try:
            loc.hover(timeout=3000)
        except Exception:
            pass
        pause(page, 250, 650)
        try:
            loc.click(timeout=10000)
            return
        except Exception as e:
            last = e
        if url_before is not None and getattr(page, "url", None) not in (None, url_before):
            return  # the click went through: the page moved on and the button is gone
        try:
            page.evaluate(_DISMISS_POPUPS_JS)  # no Escape key: it closes forms like Amazon's address popover
            page.wait_for_timeout(2000)
        except Exception:
            pass
    try:
        loc.evaluate("el => el.click()")
        return
    except Exception:
        pass
    raise last


def click_optional(page, selectors, timeout=2000):
    loc = first_visible(page, selectors, timeout)
    if loc is None:
        return False
    click_loc(page, loc)
    settle(page)
    return True


# Scroll where the user is looking: inside the open pop-up window (Amazon's "Add an address"),
# else the page. The mouse wheel would scroll whatever is under the mouse - often the page behind.
_SCROLL_JS = r"""(dy) => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const dialogs = [...document.querySelectorAll('[role=dialog], .a-popover-modal, .a-modal-scroller, [class*=modal i]')]
    .filter(vis);
  const dlg = dialogs[dialogs.length - 1];
  if (dlg) {
    const boxes = [dlg, ...dlg.querySelectorAll('*')].filter(e =>
      e.scrollHeight > e.clientHeight + 5 && /(auto|scroll)/.test(getComputedStyle(e).overflowY));
    if (boxes.length) { boxes[0].scrollTop += dy; return 'dialog'; }
  }
  window.scrollBy(0, dy);
  return 'page';
}"""


def scroll_down(page, dy=400):
    try:
        return page.evaluate(_SCROLL_JS, dy)
    except Exception:
        return None


def scroll_to(loc):
    """Bring an element to the middle of its own scroll box (a pop-up window or the page)."""
    try:
        loc.evaluate("e => e.scrollIntoView({block: 'center', inline: 'nearest'})")
    except Exception:
        pass


def find_required(page, selectors, tries=FIND_TRIES, timeout=FIND_WAIT_MS):
    """Look for a required button / field 3 times: wait, close popups, scroll, look again."""
    for attempt in range(tries):
        loc = first_visible(page, selectors, timeout)
        if loc is not None:
            return loc
        try:
            page.evaluate(_DISMISS_POPUPS_JS)
        except Exception:
            pass
        scroll_down(page)
        settle(page, 2000)
    return None


_BUTTONS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const out = [];
  for (const e of document.querySelectorAll('button, input[type=submit], input[type=button], a.a-button-text, span.a-button-text, [role=button]')) {
    if (!vis(e)) continue;
    let t = (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    if (!t && e.getAttribute('aria-labelledby')) {
      const l = document.getElementById(e.getAttribute('aria-labelledby').split(' ')[0]);
      t = l ? l.innerText.trim() : '';
    }
    if (!t || t.length > 40) continue;
    out.push(t + (e.id ? ' #' + e.id : ''));
  }
  return [...new Set(out)].slice(0, 20);
}"""


def page_buttons(page):
    """'buttons on the page: Use this address #..., Edit, ...' for error messages."""
    try:
        btns = page.evaluate(_BUTTONS_JS) or []
    except Exception:
        btns = []
    url = (getattr(page, "url", "") or "").split("?")[0]
    return (f"page {url}; buttons on the page: " + (", ".join(btns) or "none"))[:700]


def click_required(page, selectors, what, timeout=4000):
    log.info("      click %s", what)
    loc = find_required(page, selectors, timeout=max(timeout, FIND_WAIT_MS))
    if loc is None:
        raise VendorError(f"could not find: {what} (looked {FIND_TRIES} times); {page_buttons(page)}")
    click_loc(page, loc)
    settle(page)


def editable(page, loc):
    """The box you can type into: ``loc`` itself, or the input inside / named by / right after a label."""
    try:
        tag = loc.evaluate("e => e.isContentEditable ? 'ce' : e.tagName.toLowerCase()")
    except Exception:
        return loc
    if tag in ("input", "textarea", "select", "ce"):
        return loc
    def by_label_for():
        target = loc.evaluate("e => e.getAttribute('for') || ''")
        return page.locator(f"[id='{target}']").first if target else None

    for find in (lambda: loc.locator("input:not([type=hidden]), textarea").first,
                 by_label_for,
                 lambda: loc.locator("xpath=following::input[not(@type='hidden')][1]").first):
        try:
            cand = find()
            if cand.count() and cand.is_visible():
                return cand
        except Exception:
            continue
    return loc


def type_into(page, loc, value):
    """Click the field, clear it and type the value key by key (falls back to fill)."""
    value = str(value)
    loc = editable(page, loc)
    try:
        loc.click(timeout=5000)
    except Exception:
        pass
    pause(page, 200, 500)
    try:
        loc.fill("")
        loc.press_sequentially(value, delay=random.randint(*TYPE_DELAY_MS))
    except Exception:
        loc.fill(value)
    try:
        if (loc.input_value() or "").strip() != value.strip():
            loc.fill(value)  # autocomplete changed it: set it exactly
    except Exception:
        pass
    pause(page, 300, 800)


def fill_field(page, selectors, value, what, required=True):
    if value in ("", None) and not required:
        return
    log.info("      fill %s", what)
    loc = find_required(page, selectors) if required else first_visible(page, selectors)
    if loc is None:
        if required:
            raise VendorError(f"field not found: {what} (looked {FIND_TRIES} times)")
        return
    type_into(page, loc, value)


def choose_state(page, selectors, line):
    loc = find_required(page, selectors)
    if loc is None:
        raise VendorError("field not found: state")
    full = state_name(line.state_code, line.country)
    for kw in ({"value": line.state_code}, {"label": full}, {"label": line.state_code}):
        try:
            loc.select_option(timeout=2500, **kw)
            return
        except Exception:
            continue
    try:
        loc.fill(line.state_code)  # free-text state box
    except Exception:
        raise VendorError("could not set state") from None


_AVAILABILITY_RE = re.compile(r'"availability"\s*:\s*"(?:https?://schema\.org/)?(\w+)"', re.I)


# Finds visible popups about subscribing, coupons or picking a country/region and clicks their close (X).
# Never touches checkout / address dialogs.
_DISMISS_POPUPS_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  // Marketing / site-switch wording only. Country names are NOT used: address forms list countries.
  const words = /subscribe|newsletter|coupon|sign up for|% off|\$\d+ off|select your (country|region|location)|choose your (country|region|location)|change (country|region)|stay on|go to .* site/i;
  // A window you type an address or details into is never closed (Amazon's "Add an address" is a popover).
  const formField = 'input[id*=address i], input[name*=address i], input[id*=postal i], input[name*=postcode i], '
    + 'input[name^=street], input[name=telephone], input[type=tel], select[id*=address i], select[name*=country i], '
    + 'select[id*=country i], textarea';
  const typing = el => el.querySelector(formField) ||
    [...el.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]), select')]
      .filter(vis).length >= 2;
  const skip = /checkout|address|shipping|payment|minicart|cart/i;
  let n = 0;
  const done = new Set();
  const boxes = document.querySelectorAll('[class*=modal i],[class*=popup i],[class*=dialog i],[role=dialog],[id*=modal i],[id*=popup i]');
  for (const el of boxes) {
    if (!vis(el) || skip.test(String(el.className) + ' ' + el.id)) continue;
    if (typing(el)) continue;
    if (!words.test(el.innerText || '')) continue;
    const c = [...el.querySelectorAll('[class*=close i],[aria-label*=close i],[data-role=closeBtn],.gtm-pop-x,[class*=dismiss i]')]
      .find(x => vis(x) && x.getBoundingClientRect().width < 80);
    if (c && !done.has(c)) { done.add(c); c.click(); n++; }
  }
  return n;
}"""


class Vendor:
    name = ""
    region = ""                 # "us" / "au"
    allow_guest = False         # login wall is not an error
    require_email = False
    refuse_po_box = False
    verify_sku_on_page = False  # vendor SKU must appear on the product page
    cart_url = ""
    cart_remove = []
    stock_selectors = []
    price_selectors = []        # first element whose text holds a money amount is the unit price
    qty_selectors = []
    add_selectors = []

    def __init__(self, account):
        self.account = account
        self.email = account.email

    # ---- checks that need no browser -------------------------------------------------
    def precheck(self, line):
        if line.country != self.region.upper():
            raise RefusedLine(f"delivery country {line.country!r} is not {self.region.upper()}")
        if not (line.ship_name and line.address1 and line.city and line.postcode):
            raise RefusedLine("ship-to is incomplete")
        if line.state_code not in VALID_STATE_CODES[line.country]:
            raise RefusedLine(f"unrecognised state {line.state_raw!r}")
        if self.refuse_po_box and is_po_box(line.address1, line.address2):
            raise RefusedLine("PO Box / Parcel Locker address refused for this vendor")
        if self.require_email and not self.email:
            raise RefusedLine("account email is blank in accounts.json")

    def fill_email(self, page, selectors, what="email"):
        """Type the account email when there is one; a signed-in profile usually has it filled already.

        Only an empty, visible email box with no account email stops the line.
        """
        loc = first_visible(page, selectors)
        if loc is None:
            return
        if self.email:
            loc.fill(self.email)
            return
        try:
            current = (loc.input_value() or "").strip()
        except Exception:
            current = ""
        if not current:
            raise VendorError(f"checkout asks for an {what} and the purchase account has none; "
                              "sign in to the vendor in this Chrome profile or add the email to the account")

    # ---- page steps ------------------------------------------------------------------
    popup_close_selectors = []  # vendor-specific popup close buttons, clicked when visible

    def dismiss_popups(self, page):
        """Close marketing popups (subscribe / coupon / choose-your-country) so they do not block clicks."""
        closed = 0
        for sel in self.popup_close_selectors:
            try:
                loc = page.locator(sel)
                for i in range(min(loc.count(), 3)):
                    if loc.nth(i).is_visible():
                        loc.nth(i).click(timeout=1500)
                        closed += 1
            except Exception:
                continue
        try:
            closed += int(page.evaluate(_DISMISS_POPUPS_JS) or 0)
        except Exception:
            pass
        if closed:
            try:
                page.wait_for_timeout(500)
            except Exception:
                pass
        return closed

    def blocked(self, page):
        """'captcha' / '2fa' / 'blocked' / 'sign-in' when the page needs a person, else None.

        The shop's own error / "try again later" page is 'blocked', checked before signing in: that page often has a
        "Sign in" link in its header, which is not the account being signed out (signing in again does not help).
        """
        url = (page.url or "").lower()
        kind = self.challenge(page)
        if kind:
            return kind
        if self.page_blocked(page):
            return "blocked"
        if not self.allow_guest:
            try:
                pw = page.locator("input[type=password]:visible").count()  # hidden sign-in popups do not count
            except Exception:
                pw = 0
            if pw or any(u in url for u in LOGIN_URL_PARTS) or self.signed_out(page):
                return "sign-in"
        return None

    @staticmethod
    def challenge(page):
        """'captcha' / '2fa' / 'check' when the page asks a person to prove something, else None: by the page's
        words, or (eBay, PayPal) by a captcha frame big enough to see, whose page text has no captcha words."""
        text = body_text(page).lower()
        for kind, pats in CHALLENGES:
            if any(p in text for p in pats):
                return kind
        if CHECK_URL_RE.search(getattr(page, "url", "") or ""):
            return "check"
        try:
            if page.evaluate(_CAPTCHA_FRAME_JS):
                return "captcha"
        except Exception:
            pass
        return None

    store_name = ""             # the web app store this run buys for (--store-name): picks the store's card
    paid_with = ""              # this order: "Card-1234" or "PayPal", for the web app's Excel export

    def store_card(self):
        """Last 4 digits of the card this store pays with (agent.json "store_cards"), or "" when none is set."""
        return card_for_store(self.store_name)

    def choose_saved_card(self, page, digits):
        """Tick the saved card ending in ``digits`` on the payment page (a real click) and check it took. A card drawn
        as a plain button (no radio, no selected state to read) counts as chosen once it was clicked.

        The shop draws its list of saved cards a while after the page or panel opens, so the card is looked for until
        CARD_WAIT_MS is over; once other cards are listed, CARD_LISTED_WAIT_MS more is enough."""
        clicks = opened = waited = listed_ms = 0
        while True:
            try:
                state = page.evaluate(MARK_CARD_JS, digits)
            except Exception:
                state = ""   # the page is just loading
            if state == "checked" or state == "tile" and clicks:
                log.info("      pay with the card ending in %s", digits)
                self.paid_with = f"Card-{digits}"
                return
            if state in ("marked", "tile"):
                if clicks >= CARD_CLICKS:
                    break
                clicks += 1
                click_loc(page, page.locator("[data-orderbot-click]").first)
                settle(page, 1500)
                continue
            more = first_visible(page, SHOW_MORE_CARDS, 1500) if opened < CARD_CLICKS else None
            if more is not None:
                opened += 1
                click_loc(page, more)
                settle(page, 1000)
                continue
            listed_ms = listed_ms + CARD_LOOK_MS if listed_cards(page) else 0
            if waited >= CARD_WAIT_MS or listed_ms > CARD_LISTED_WAIT_MS:
                break
            if not waited:
                log.info("      wait for the saved cards")
            page.wait_for_timeout(CARD_LOOK_MS)
            waited += CARD_LOOK_MS
        cards = listed_cards(page)
        seen = f"saved cards on the page: {', '.join(cards)}" if cards else "no saved cards were shown"
        why = f"could not be ticked in {clicks} clicks" if clicks else "is not on the payment page"
        raise VendorError(f"the saved card ending in {digits} {why} ({seen}); nothing paid; " + page_buttons(page))

    def phone_for_form(self, line):
        """What goes in the address form's phone box. US shops: the customer's ZIP code (5 digits), never the
        customer's phone number. Other shops: the customer's phone (blank stays blank)."""
        if self.region == "us":
            digits = re.sub(r"\D", "", line.postcode or "")
            return digits[:5] or (line.postcode or "")
        return line.phone or ""

    def signed_out(self, page):
        """True when this page shows the account is signed out (e.g. a "Sign in" link in the header)."""
        return False

    def auto_sign_in(self, page):
        """Sign in with the email and password Chrome has saved for this shop. False = not supported here.

        The bot never knows or types the password: it only picks Chrome's own suggestion.
        """
        return False

    def _after_sign_in(self, page):
        self.human_waited = True  # the page may have moved off the product; open_product goes back to it
        try:
            from core.browser import save_cookies_now
            save_cookies_now(page.context)  # keep the new sign-in even if Chrome is closed next
        except Exception:
            pass

    def guard(self, page):
        """Captcha, 2-step code or sign-in page: wait for the person at the laptop to solve it, then go on."""
        self.dismiss_popups(page)
        kind = self.blocked(page)
        if kind is None:
            return
        if kind == "sign-in":
            try:
                signed_in = self.auto_sign_in(page) and self.blocked(page) is None
            except Exception as e:
                print(f"      sign-in with the saved login did not work ({type(e).__name__}); asking a person",
                      flush=True)
                signed_in = False
            if signed_in:
                print("      signed in with Chrome's saved login", flush=True)
                self._after_sign_in(page)
                return
        what = {"captcha": "Captcha", "2fa": "2-step verification code", "sign-in": "Sign-in needed",
                "check": "Check page (do what it asks in the window, e.g. click 'Continue shopping')",
                "blocked": "The shop blocked the page (its error page, not a sign-in problem)"}.get(kind, kind)
        vendor = self.name.replace("_", " ").upper()
        if kind == "check":
            try:
                log.info("      check page %s: %s", (page.url or "").split("?")[0], page.evaluate(_HEADINGS_JS) or "-")
            except Exception:
                pass
        if wait_for_human(page, f"{what} on {vendor} ({self.account.chrome_profile} profile)",
                          lambda: self.blocked(page) is not None):
            settle(page, 2000)
            self._after_sign_in(page)
            return
        if kind == "sign-in":
            raise ChallengeError("login wall; profile is not logged in (nobody signed in on the laptop in time)")
        if kind == "blocked":
            raise ChallengeError(f"{vendor} blocked the page (its error / 'try again later' page, not a sign-in "
                                 "problem); nobody cleared it on the laptop in time")
        raise ChallengeError(f"{kind} challenge on page; nobody solved it on the laptop in time")

    # Phrases (lower case) of a shop's "blocked / try again later" error page. Empty = the shop has none.
    blocked_page_phrases = []
    human_waited = False
    RELOADS = 3  # how many times a blocked page is reloaded, with a longer pause each time
    RELOAD_PAUSE_MS = 0  # > 0: the same short pause before every reload instead of a longer one each time

    def page_blocked(self, page):
        """True when the page is the shop's error / blocked page instead of the product."""
        if not self.blocked_page_phrases:
            return False
        try:
            title = page.title() or ""
        except Exception:
            title = ""
        text = (title + " " + body_text(page)).lower()
        return any(p in text for p in self.blocked_page_phrases)

    block_restarts_left = 0  # set by the pipeline: how many times Chrome may still be closed and reopened

    def reload_if_blocked(self, page, url=None):
        """Reload a blocked page a few times, waiting longer each time, like a person pressing refresh.

        Still blocked afterwards: while the pipeline may restart Chrome, raise PageBlockedError so it closes Chrome
        and opens it again; on the last try the person at the laptop gets the usual time (core.attention) to clear
        it in the window, else the line fails. Nothing is disguised and no check is solved by the bot.
        """
        failed_load = False  # the last reload did not load (net::ERR_ABORTED ...): still blocked, not a new error
        for attempt in range(1, self.RELOADS + 1):
            if not failed_load and self.challenge(page):
                # A captcha (eBay's "Pardon our interruption" with a puzzle): reloading throws it away and brings a
                # new one, so the person at the laptop solves it instead (guard waits, then the bot carries on).
                self.guard(page)
                return
            if not failed_load and not self.page_blocked(page):
                return
            failed_load = False
            log.info("      %s blocked the page; reload %d of %d", self.name, attempt, self.RELOADS)
            if self.RELOAD_PAUSE_MS:
                try:
                    page.wait_for_timeout(self.RELOAD_PAUSE_MS)
                except Exception:
                    pass
            else:
                pause(page, 6000 * attempt, 10000 * attempt)
            try:
                page.reload(wait_until="domcontentloaded")
            except Exception as first:
                try:
                    if not url:
                        raise first
                    goto(page, url)
                except Exception as e:
                    if "closed" in str(e).lower():  # the window went away while blocked
                        raise PageBlockedError(f"the browser window closed while {self.name} blocked the page") from None
                    if "net::err_" not in str(e).lower():
                        raise
                    # The shop refused the load itself (ERR_ABORTED, ERR_CONNECTION_RESET ...): one more blocked
                    # page, so the reloads and the Chrome restart go on as for the error page.
                    log.info("      the page did not load (%s); counted as blocked",
                             str(e).splitlines()[0][:80])
                    failed_load = True
                    continue
            if not self.RELOAD_PAUSE_MS:  # quick reloads: the page is looked at again right after the short pause
                settle(page)
        if not failed_load and not self.page_blocked(page):
            return
        vendor = self.name.replace("_", " ").upper()
        if self.block_restarts_left > 0:
            raise PageBlockedError(f"{vendor} blocked the page after {self.RELOADS} reloads")
        if wait_for_human(page, f"{vendor} blocked the page after {self.RELOADS} reloads ({self.account.chrome_profile} profile)",
                          lambda: self.page_blocked(page)):
            settle(page, 2000)
            return
        raise VendorError(f"{vendor} blocked the page; reloaded {self.RELOADS} times and nobody cleared it")

    def open_product(self, page, url):
        goto(page, url)
        settle(page)
        self.human_waited = False
        self.reload_if_blocked(page, url)  # a captcha met here is left to the person too (human_waited)
        self.guard(page)
        if self.human_waited:  # signed in (or solved a check) in the window: open the product again
            goto(page, url)
            settle(page)
            self.reload_if_blocked(page, url)
            self.guard(page)

    sets_postcode = True  # False: the product page is left as it is, and checkout checks the customer's address

    # ---- is it the ordered product? (US only, see vendors.product_id) ----
    checks_product_id = False   # True: the page must show the same ASIN / item number as the order's product link
    SHOP = ID_NAME = ID_JS = ""

    @staticmethod
    def link_id(url):
        """The product's ID in a product link ('' when it has none)."""
        return ""

    @staticmethod
    def own_id(text):
        """The vendor SKU when it is such an ID itself, for a product link without one."""
        return ""

    def open_product_again(self, page, url, wanted_id):
        """Another product opened: open the ordered one again."""
        self.open_product(page, url)

    def check_product(self, page, url, vendor_sku=""):
        """Is the open page the product of ``url``? Returns a product_id.IdCheck."""
        return product_id.check(self, page, url, vendor_sku) if self.checks_product_id else product_id.RIGHT

    def set_delivery_postcode(self, page, line):
        """Make the product page show stock and price for the customer's postcode (line.postcode).

        Called right after the product page opens, before stock and price are read. Raise VendorError when
        the vendor does not deliver there. Default: the page has no postcode to set (Costco AU prices
        include delivery; the address is entered at checkout).
        """

    reads_checkout_total = False  # True when read_checkout_total() works, so Max Total is enforced

    late_ok = False  # set per order: the user accepted a late delivery (Force process), see core.delivery.choose

    def choose_delivery(self, page, line):
        """At checkout (after fill_shipping): pick the delivery option by the day rules (core.delivery).

        Returns {"date", "days", "fee", "text"} for the option picked, or {"too_late": True, "reason"} when no
        option arrives within 15 days. Default: the vendor offers no choice (None).
        """
        return None

    def read_checkout_total(self, page):
        """Order Total on the checkout page (items + delivery) as a Decimal, or None."""
        return None

    def select_variant(self, page, vendor_sku):
        """Pick the colour / size that is this vendor SKU (pages with variants). Default: nothing to pick."""

    def read_stock(self, page):
        for sel in self.stock_selectors:
            try:
                if page.locator(sel).count() == 0:
                    continue
                n = parse_stock(page.locator(sel).first.inner_text())
            except Exception:
                continue
            if n is not None:
                return n
        return self.stock_from_page_data(page)

    def stock_from_page_data(self, page):
        """No stock text: use the page's product data (schema.org availability), else None."""
        try:
            html = page.content()
        except Exception:
            return None
        m = _AVAILABILITY_RE.search(html or "")
        if not m:
            return None
        state = m.group(1).lower()
        if state in ("instock", "limitedavailability", "onlineonly", "instoreonly"):
            return IN_STOCK_NO_NUMBER
        if state in ("outofstock", "soldout", "discontinued"):
            return 0
        return None

    def read_price(self, page):
        """Unit price shown on the product page, or None when no selector shows one."""
        for sel in self.price_selectors:
            try:
                if page.locator(sel).count() == 0:
                    continue
                p = parse_price(page.locator(sel).first.inner_text())
            except Exception:
                continue
            if p is not None and p > 0:
                return p
        return None

    def check_sku(self, page, vendor_sku):
        if self.verify_sku_on_page and vendor_sku and vendor_sku.casefold() not in body_text(page).casefold():
            raise VendorError(f"vendor SKU {vendor_sku!r} not found on product page")

    # "Remove this item?" box, only when one is open (Magento modal); never a page's other Confirm buttons.
    cart_confirm = [".modal-popup._show button.action-accept", ".modal-popup._show button.action-primary"]

    def clear_cart(self, page):
        """Empty the purchase account's cart first, so only this order's product is bought.

        Stops the line when items are still in the cart afterwards.
        """
        if not self.cart_url:
            return
        try:
            page.on("dialog", lambda d: d.accept())  # "Remove this item?" browser confirm
        except Exception:
            pass
        for _ in range(3):
            goto(page, self.cart_url)
            settle(page)
            self.guard(page)
            for _ in range(25):
                if not click_optional(page, self.cart_remove, 1200):
                    break
                if self.cart_confirm:
                    try:
                        click_optional(page, self.cart_confirm, 1200)
                    except Exception:
                        pass  # optional: the removal itself is checked by reloading the cart
                settle(page, 1500)
            goto(page, self.cart_url)  # reload: removals made with ajax may still show
            settle(page, 1500)
            if first_visible(page, self.cart_remove, 2000) is None:
                return
        raise VendorError("the cart could not be emptied; nothing was added or bought")

    def set_quantity(self, page, qty):
        loc = first_visible(page, self.qty_selectors)
        if loc is None:
            if qty == 1:
                return
            raise VendorError("quantity control not found")
        try:
            loc.fill(str(qty))
        except Exception:
            loc.select_option(str(qty), timeout=3000)
        try:
            if str(loc.input_value()).strip() != str(qty):
                raise VendorError(f"quantity did not take (wanted {qty})")
        except VendorError:
            raise
        except Exception:
            pass

    def add_to_cart(self, page):
        self.dismiss_popups(page)  # popups often appear a few seconds after the page loads
        click_required(page, self.add_selectors, "add to cart / buy button")
        self.guard(page)

    def fill_shipping(self, page, line):
        raise NotImplementedError

    def submit_order(self, page):
        """Click the final place-order control. Called ONLY when --place is given."""
        raise NotImplementedError

    def find_order_number(self, page, line):
        """Recheck order ID: the vendor's order number for this line, from its order list. Per vendor."""
        raise NotImplementedError

    def read_order_number(self, page):
        return None

    # True: the items of one marketplace order are bought in one cart and one checkout (core.pipeline).
    multi_item_cart = False

    def read_order_numbers(self, page, entries):
        """After one checkout of several items: (order number or None, note) for each mapping entry, in order.
        Default: the vendor gives one order number for the whole cart."""
        number = self.read_order_number(page)
        return [(number, "")] * len(entries)

    # ---- helpers ---------------------------------------------------------------------
    def confirm_address_shown(self, page, line):
        """Before ordering: the page must show the customer's postcode, house number and street name.

        Case, punctuation, line breaks and street-type spelling (Grove / Gr / Grv) do not matter. For a US ZIP code with
        another ending see address_choices.
        """
        keys, *others = address_choices(line)
        text, missing = "", [label for label, _ in keys]
        for _ in range(ADDRESS_WAIT_SECONDS // 2):  # the address section loads after the order button
            text = " " + _norm(full_page_text(page)) + " "
            missing = [label for label, part in keys if f" {part} " not in text]
            if not missing:
                return
            if any(shows_all(text, other) for other in others):
                log.info("      the shop shows another ending of the ZIP code than the order (%s); the name, street and "
                         "5-digit ZIP code are the customer's", line.postcode)
                return
            try:
                page.wait_for_timeout(2000)
            except Exception:
                break
        raise VendorError("address not confirmed on the checkout page (missing " + ", ".join(missing)
                          + "); page shows: " + _address_snippet(text, line))


_STREET_TYPES = {"STREET", "ST", "ROAD", "RD", "AVENUE", "AVE", "AV", "GROVE", "GR", "GRV", "DRIVE", "DR", "COURT", "CT",
                 "CRT", "PLACE", "PL", "LANE", "LN", "CRESCENT", "CRES", "CR", "CL", "CLOSE", "PARADE", "PDE", "TERRACE",
                 "TCE", "HIGHWAY", "HWY", "BOULEVARD", "BLVD", "WAY", "CIRCUIT", "CCT", "UNIT", "APT", "LEVEL", "LVL",
                 "SHOP", "SUITE", "NORTH", "SOUTH", "EAST", "WEST", "THE", "LOT", "PO", "BOX"}


def _norm(text):
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", (text or "").upper()).split())


def address_keys(line):
    """(label, word) pairs that must appear on the order page: postcode, house number, street name."""
    keys = [("postcode", _norm(line.postcode))] if _norm(line.postcode) else []
    words = _norm(line.address1).split()
    numbers = [w for w in words if re.fullmatch(r"\d+[A-Z]?", w)]
    if numbers:
        keys.append(("house number", numbers[-1]))  # "3/12 Foo St" -> 12; "Unit 3, 12 Foo St" -> 12
    names = [w for w in words if w.isalpha() and len(w) > 1 and w not in _STREET_TYPES]
    if names:
        keys.append(("street name", names[0]))
    return keys


def address_choices(line):
    """The lists of (label, word) pairs of which one must be shown completely: address_keys, and for a US ZIP code with 9
    digits also its first 5 with the customer's name. Shops put their own last 4 digits on an address ("06400-1111"
    becomes "06400-2222"). The name is asked then, because a neighbour can have the same street and 5 digits."""
    keys = address_keys(line)
    name, postcode = _norm(getattr(line, "ship_name", "")), _norm(line.postcode)
    if not name or not re.fullmatch(r"\d{5} \d{4}", postcode):
        return [keys]
    return [keys, [("name", name), ("postcode", postcode[:5])] + [k for k in keys if k[0] != "postcode"]]


def shows_all(text, keys):
    """``text``: the page's words as _norm writes them, with a space before and after."""
    return bool(keys) and all(f" {part} " in text for _, part in keys)


ADDRESS_WAIT_SECONDS = 20

# Text of the page including open shadow roots (custom elements) and same-site frames.
_FULL_TEXT_JS = r"""() => {
  const out = [];
  const walk = root => {
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) { out.push([...el.shadowRoot.children].map(c => c.innerText || c.textContent || '').join(' ')); walk(el.shadowRoot); }
    }
  };
  out.push(document.body ? document.body.innerText : '');
  walk(document);
  for (const f of document.querySelectorAll('iframe')) {
    try { out.push(f.contentDocument.body.innerText); } catch (e) {}
  }
  return out.join(' ');
}"""


def full_page_text(page):
    parts = []
    try:
        parts.append(page.evaluate(_FULL_TEXT_JS) or "")
    except Exception:
        parts.append(body_text(page))
    for frame in getattr(page, "frames", [])[1:]:
        try:
            parts.append(frame.inner_text("body", timeout=2000))
        except Exception:
            continue
    return " ".join(parts)


def _address_snippet(text, line):
    """The page text around the postcode, else around "deliver", else the start of the page."""
    pc = _norm(line.postcode)
    i = text.find(f" {pc} ") if pc else -1
    if i < 0:
        i = text.find(" DELIVER")
    start = max(0, i - 120) if i >= 0 else 0
    return text[start:start + 260].strip()
