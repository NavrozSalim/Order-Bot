"""eBay US: the same checkout as eBay AU (vendors.ebay_au), on ebay.com.

1. Product page: stock, price and quantity as for every vendor, then **Buy It Now** (eBay's postage calculator
   is AU-only here; eBay refuses an address it does not ship to at checkout). When eBay offers a protection plan
   ("Additional service"), **No, thanks** is chosen and then **Proceed**: a plan is never bought.
2. Checkout, "Ship to": **Change** -> **Add a new address** -> the customer's name, street, city, state, ZIP code;
   the phone box gets the customer's ZIP code (never their phone number); "Save as primary address" unticked.
   When eBay then offers "We recommend" / "You provided", **You provided** (the address as typed) is kept.
3. Review: quantity, the delivery option by the 7-day rule, Order total within Max Total (as eBay AU).
4. Only with --place, paid with the store's own card when agent.json "store_cards" names one for this store
   ({"WMS": "5460", ...}: one eBay account, a different saved card per store); otherwise the way agent.json
   "ebay_us_payment" says:
   * "6321" (the last 4 digits of a card saved on the eBay account): that card is ticked, then **Confirm and pay**.
     When eBay asks for the card's security code, the person at the laptop types it; the bot never types card
     details.
   * "paypal": PayPal with the American Express card, as eBay AU.
   Not set: nothing is paid and the line says so.
"""
import json
import logging
import re

from core.attention import wait_for_human
from core.browser import ROOT
from .base import ChallengeError, VendorError, body_text, click_loc, find_required, first_visible, settle
from .ebay_au import _MARK_IN_SEND_TO_JS, EbayAU, _where

log = logging.getLogger("orderbot")


def payment_setting():
    """agent.json "ebay_us_payment": "paypal", the last 4 digits of a saved card, or "" (not set)."""
    try:
        data = json.loads((ROOT / "agent.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return ""
    return str(data.get("ebay_us_payment", "") or "").strip().lower()


CHECKOUT_LOAD_S = 40   # checkout is open, but its Ship to section may still be loading: how long to wait for Change
CHANGE_ANYWHERE_S = 5  # until then only the Change of Ship to counts, not another section's that loaded first
ADDRESS_LIST_S = 20    # after Change, how long "Add a new address" may take
CHANGE_AGAIN_S = 8     # Change did nothing (the page was not ready for it): click it once more

OFFER_CLICKS = 8   # clicks in offer windows per item, so a window that will not close cannot hold the bot forever

# Shared by the two scripts below: the page with every open shadow root in it (querySelectorAll does not look inside
# those), and an element's visible text.
_DEEP_JS = r"""
  const roots = [document];
  for (let i = 0; i < roots.length; i++)
    for (const e of roots[i].querySelectorAll('*')) if (e.shadowRoot) roots.push(e.shadowRoot);
  const all = sel => roots.flatMap(r => [...r.querySelectorAll(sel)]);
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const clean = t => ((t || '') + '').replace(/\s+/g, ' ').trim();
  const text = e => e instanceof ShadowRoot ? clean([...e.children].map(c => c.innerText || '').join(' ')) : clean(e.innerText || e.value);
  const buttons = 'button, a, [role=button], input[type=submit], input[type=button]';
"""
# The protection plan window: marks what to click next and returns its name: a "No, thanks" that is not chosen yet, then
# Proceed; or, in a window without choices, its own "No thanks" button. '' = no such window (or it is still loading).
_MARK_OFFER_JS = "() => {" + _DEEP_JS + r"""
  const radios = 'input[type=radio], [role=radio]';
  const offer = /protection plan|protect your (purchase|item)|additional service|allstate/i, no = /^no,? ?thanks?\b/i;
  const on = r => r.checked || r.getAttribute('aria-checked') === 'true';
  const boxOf = r => { let e = (r.id && r.getRootNode().querySelector('label[for="' + CSS.escape(r.id) + '"]')) || r.closest('label');
    if (e) return e; e = r; for (let i = 0; i < 6 && e.parentElement; i++) {
      if (e.parentElement.querySelectorAll(radios).length > 1) break; e = e.parentElement; } return e; };
  const usable = b => vis(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
  const mark = (e, name) => { e.setAttribute('data-orderbot-click', '1'); return name; };
  all('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  const isNo = r => no.test(text(boxOf(r)) || r.getAttribute('aria-label') || '') && (vis(r) || vis(boxOf(r)));
  // in the whole item page (no window around both) only the word Proceed counts: Continue can be anything there
  const goOf = win => [...win.querySelectorAll(buttons)].find(b => vis(b)
    && (win === document.body && window === window.top ? /^proceed( to checkout)?$/i : /^(proceed|continue)( to checkout)?$/i).test(text(b)));
  for (const first of all(radios).filter(isNo)) {
    let win = first, go = null;    // the window: the parents up to the one that also holds Proceed
    for (let i = 0; i < 30 && !go; i++) {
      const up = win.parentElement || (win.parentNode instanceof ShadowRoot ? win.parentNode : null);
      if (!up || up === document.documentElement) break;
      win = up;
      go = goOf(win);
    }
    if (!go || !offer.test(text(win))) continue;
    const mine = [...win.querySelectorAll(radios)], nos = mine.filter(isNo), open = nos.find(r => !on(r));
    if (open) return mark(vis(open) ? open : boxOf(open), 'No, thanks');
    if (mine.some(r => on(r) && !isNo(r) && offer.test(text(boxOf(r))))) return '';   // a plan is still chosen
    return usable(go) ? mark(go, text(go)) : '';
  }
  for (const win of all('[role=dialog], [aria-modal=true], dialog[open], .lightbox-dialog').filter(vis)) {
    if (!offer.test(text(win)) || win.querySelector(radios)) continue;
    const b = [...win.querySelectorAll(buttons)].find(b => usable(b) && /^no,? ?thanks?$/i.test(text(b)));
    if (b) return mark(b, 'No thanks');
  }
  return '';
}"""
# For the error message when checkout did not open: where a visible Proceed / No thanks is, as "button.btn < div.x < ...".
_OFFER_CLUE_JS = "() => {" + _DEEP_JS + r"""
  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].slice(0, 2).map(c => '.' + c).join('');
  return all(buttons + ', label, [role=radio]').filter(e => vis(e) && /^(proceed|no,? ?thanks?)\b/i.test(text(e))).slice(0, 3)
    .map(e => { const path = []; for (let p = e; p && path.length < 5; p = p.parentElement) path.push(name(p));
      return text(e).slice(0, 25) + ' [' + path.join(' < ') + (e.getRootNode() === document ? '' : ' in a shadow root') + ']'; }).join('; ');
}"""


def _shown_frames(page):
    """The page itself, then every frame in it that can be seen."""
    frames = list(getattr(page, "frames", None) or [page])
    out = frames[:1]
    for frame in frames[1:]:
        try:
            if frame.frame_element().is_visible():
                out.append(frame)
        except Exception:
            continue
    return out


class EbayUS(EbayAU):
    name = "ebay"
    region = "us"
    SITE = "ebay.com"
    COUNTRY_WORD = "states"  # "United States" once per address
    KEEP_PROVIDED = True     # eBay's address check: "You provided" (the customer's address), never "We recommend"

    def set_delivery_postcode(self, page, line):
        """eBay's postage calculator the bot knows is the AU one; on eBay US the address is checked at checkout."""
        self.postage = None

    offer_clicks = 0

    def add_to_cart(self, page):
        self.offer_clicks = 0
        super().add_to_cart(page)

    def decline_offer(self, page):
        """eBay's "Additional service" window after Buy It Now ("Protect your purchase from Allstate"): "No, thanks",
        then Proceed. Proceed is only clicked while "No, thanks" is the choice, so no plan is ever added."""
        if self.offer_clicks >= OFFER_CLICKS:
            return False
        for frame in _shown_frames(page):   # eBay may draw the window in a frame of its own
            try:
                found = frame.evaluate(_MARK_OFFER_JS) or ""
            except Exception:
                continue   # the frame is loading or gone
            if found:
                self.offer_clicks += 1
                log.info("      eBay offers a protection plan: click %s", found)
                click_loc(page, frame.locator("[data-orderbot-click]").first)
                settle(page, 1000)
                return True
        return False

    def wait_for_checkout(self, page):
        return super().wait_for_checkout(page) and self.wait_for_send_to(page)

    def wait_for_send_to(self, page):
        """Live 2026-12-23: checkout showed its headings before any button, and the bot looked for Change at once.
        Waits for the Change button of Ship to; the address there is only read after that."""
        for second in range(CHECKOUT_LOAD_S + 1):
            if self._in_send_to(page, "Change", True) or (second >= CHANGE_ANYWHERE_S and self._in_send_to(page, "Change")):
                if second:
                    log.info("      Ship to loaded after %d s", second)
                return True
            if not second:
                log.info("      checkout is open, Ship to is still loading: wait up to %d s", CHECKOUT_LOAD_S)
            self.guard(page)
            page.wait_for_timeout(1000)
        try:
            shows = re.sub(r"\s+", " ", body_text(page) or "").strip()[:200]
        except Exception:
            shows = ""
        raise VendorError(f"eBay checkout opened but showed no 'Change' under Ship to within {CHECKOUT_LOAD_S} s; "
                          f"not ordered; page shows: {shows or 'nothing'}; " + _where(page))

    def _in_send_to(self, page, text, strict=False):
        """Is that button there? (Nothing is clicked.)"""
        try:
            return bool(page.evaluate(_MARK_IN_SEND_TO_JS, [text, strict]))
        except Exception:
            return False   # the page is still changing

    def _click_in_send_to(self, page, text, strict=False):
        """As eBay AU, but the list of addresses gets time to open after Change."""
        if text == "Add a new address":
            for second in range(ADDRESS_LIST_S):
                if self._in_send_to(page, text, strict):
                    break
                if second == CHANGE_AGAIN_S and self._in_send_to(page, "Change", True):
                    log.info("      the list of addresses did not open: click Change again")
                    super()._click_in_send_to(page, "Change", True)
                page.wait_for_timeout(1000)
        return super()._click_in_send_to(page, text, strict)

    def checkout_clue(self, page):
        parts = []
        for frame in _shown_frames(page):
            try:
                seen = frame.evaluate(_OFFER_CLUE_JS) or ""
            except Exception:
                continue
            if seen:
                where = (getattr(frame, "url", "") or "").split("?")[0]
                parts.append(f"{seen} on {where}"[:300])
        return "; offer window: " + " | ".join(parts) if parts else ""

    def submit_order(self, page):
        digits = self.store_card()      # the store's own card comes first
        if digits:
            log.info("      store %s pays with its card ending in %s (agent.json \"store_cards\")", self.store_name, digits)
        else:
            how = payment_setting()
            if how == "paypal":
                return super().submit_order(page)
            digits = re.sub(r"\D", "", how)
        if len(digits) != 4:
            raise VendorError(f'eBay US payment is not set for store {self.store_name or "?"}: add it to "store_cards" '
                              '(e.g. "store_cards": {"WMS": "5460"}) or set "ebay_us_payment": "<last 4 digits of the '
                              'saved card>" (or "paypal") in agent.json on the laptop; nothing paid')
        self._done_page = page
        self.choose_saved_card(page, digits)
        self.security_code(page)
        pay = find_required(page, self.place_selectors)
        if pay is None:
            raise VendorError("'Confirm and pay' not found after choosing the card; nothing paid; " + _where(page))
        log.info("      click Confirm and pay")
        click_loc(page, pay)  # ---- money moves from here on: never raise below this line
        try:
            settle(page, 3000)
            self._done_page = self.wait_for_success(page.context, page) or page
        except Exception as e:
            log.info("      after Confirm and pay: %s: %s", type(e).__name__, str(e)[:150])

    def security_code(self, page):
        """eBay may ask for the saved card's security code: the person at the laptop types it."""
        if first_visible(page, SECURITY_CODE, 1500) is None:
            return

        def empty():
            loc = first_visible(page, SECURITY_CODE, 500)
            try:
                return loc is not None and not (loc.input_value() or "").strip()
            except Exception:
                return False
        if empty() and not wait_for_human(page, f"eBay asks for the card's security code ({self.account.chrome_profile} "
                                                "profile): type it in the window, the bot does not", empty):
            raise ChallengeError("eBay asked for the card's security code; nobody typed it in time (nothing paid)")


SECURITY_CODE = ["input[name*='securityCode' i]", "input[id*='securityCode' i]", "input[name*='cvv' i]",
                 "input[id*='cvv' i]", "input[autocomplete='cc-csc']"]
