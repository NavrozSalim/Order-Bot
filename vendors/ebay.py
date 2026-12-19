"""eBay US. The URL is the exact variation; Buy It Now goes straight to checkout (no cart)."""
import logging
import re

from core.address import split_name
from .base import (Vendor, VendorError, body_text, choose_state, click_loc, click_optional, click_required, fill_field,
                   find_required, first_visible, page_buttons, settle)

log = logging.getLogger("orderbot")


class Ebay(Vendor):
    name = "ebay"
    region = "us"
    # eBay's header shows "Hi! Sign in or register" (a link to signin.ebay.*) only when nobody is signed in.
    signed_out_selectors = ["#gh a[href*='signin.ebay']:visible", "header a[href*='signin.ebay']:visible",
                            "#gh-ug a[href*='signin']:visible", "#gh-ug-flex a[href*='signin']:visible"]
    blocked_page_phrases = ["pardon our interruption", "access denied", "service unavailable", "something went wrong",
                            "temporarily unavailable", "too many requests", "we're experiencing technical",
                            "error page", "http error 5", "this site can't be reached", "err_"]
    RELOADS = 10            # eBay's "Something went wrong" page: reload up to 10 times, half a second apart,
    RELOAD_PAUSE_MS = 500   # and stop as soon as the page shows; then Chrome is closed and opened again (as eBay AU)
    stock_selectors = ["#qtySubTxt", ".d-quantity__availability", "[data-testid='x-quantity'] .x-quantity__availability"]
    price_selectors = [".x-price-primary .ux-textspans", "[data-testid='x-price-primary']", "[itemprop='price']",
                       "#prcIsum"]
    qty_selectors = ["#qtyInput", "#qtyTextBox", "input[name='quantity']", "[data-testid='x-quantity'] input",
                     "input.x-quantity__input"]
    # Buy It Now as eBay draws it now (the same item page on eBay US and AU): the x-bin-action box, the old
    # binBtn ids, then the exact words. Exact text only: "Buy now, pay later may be available" sits right above it.
    add_selectors = ["a#binBtn_btn", "a#binBtn_btn_1", "[data-testid='x-bin-action'] a",
                     "[data-testid='x-bin-action'] button", "a:text-is('Buy It Now')", "button:text-is('Buy It Now')",
                     "span:text-is('Buy It Now')", "a:text-is('Buy it now')", "button:text-is('Buy it now')"]

    def set_quantity(self, page, qty):
        """Type the quantity, then leave the box (Tab) the way a person does: eBay only takes the new quantity when
        the box loses focus, and Buy It Now right after a plain fill bought 1. Checkout checks it again (with the
        item price noted here: eBay's "Item (1) $32.00" is one listing of 2 at $16.00)."""
        try:
            self.unit_price = self.read_price(page)
        except Exception:
            self.unit_price = None
        super().set_quantity(page, qty)
        loc = first_visible(page, self.qty_selectors, 1000)
        if loc is None:
            return
        try:
            loc.press("Tab")
        except Exception:
            try:
                loc.evaluate("e => { e.dispatchEvent(new Event('change', {bubbles: true})); e.blur(); }")
            except Exception:
                pass
        settle(page, 1500)  # eBay redraws the price / Buy It Now for the quantity
        try:
            now = str(loc.input_value()).strip()
        except Exception:
            return
        if now != str(qty):
            raise VendorError(f"eBay did not keep quantity {qty} (the box shows {now or 'nothing'}); nothing bought")
        log.info("      quantity %s taken", qty)

    def add_to_cart(self, page):
        """Buy It Now. When it is not found, the error lists the buy box's own buttons (Add to cart, Make offer,
        Place bid ...) and says when the item has no Buy It Now at all, instead of the page header's buttons."""
        self.dismiss_popups(page)
        loc = find_required(page, self.add_selectors)
        if loc is None:
            try:
                box = page.evaluate(_BUY_BOX_JS) or []
            except Exception:
                box = []
            url = (page.url or "").split("?")[0]
            raise VendorError("Buy It Now not found on the eBay item page; nothing bought; "
                              + (f"buy box shows: {', '.join(box)}" if box else "no buy box buttons found")
                              + f"; page {url}")
        log.info("      click Buy It Now")
        click_loc(page, loc)
        settle(page)
        self.guard(page)
    order_re = re.compile(r"\b\d{2}-\d{5}-\d{5}\b")
    place_selectors = ["button[data-test-id='CONFIRM_AND_PAY_BUTTON']", "button:has-text('Confirm and pay')"]

    def signed_out(self, page):
        for sel in self.signed_out_selectors:
            try:
                if page.locator(sel).count():
                    return True
            except Exception:
                continue
        return False

    SIGN_IN_LINKS = ["#gh a[href*='signin.ebay']:visible", "header a[href*='signin.ebay']:visible",
                     "a:has-text('Sign in'):visible"]
    EMAIL_FIELDS = ["#userid", "input[name='userid']"]
    CONTINUE_BUTTONS = ["#signin-continue-btn", "button:has-text('Continue')"]
    PASSWORD_FIELDS = ["#pass", "input[name='pass']", "input[type=password]"]
    SIGN_IN_BUTTONS = ["#sgnBt", "button:has-text('Sign in')"]

    def _pick_saved(self, page, field):
        """Click a field and take Chrome's first saved suggestion (arrow down + Enter). Nothing is typed."""
        field.click()
        page.wait_for_timeout(800)
        if field.input_value():
            return True
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(400)
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)
        return bool(field.input_value())

    @staticmethod
    def _wait_for(page, selectors, ms):
        """first_visible, but keeps looking while the page is still loading."""
        for _ in range(max(1, ms // 500)):
            el = first_visible(page, selectors, 500)
            if el is not None:
                return el
            page.wait_for_timeout(500)
        return None

    def auto_sign_in(self, page):
        if self.signed_out(page) and not page.locator("input[type=password]:visible").count() \
                and first_visible(page, self.EMAIL_FIELDS, 500) is None:
            link = self._wait_for(page, self.SIGN_IN_LINKS, 3000)
            if link is None:
                return False
            link.click()
            settle(page, 2000)
        email = self._wait_for(page, self.EMAIL_FIELDS, 8000)
        if email is not None:
            if not self._pick_saved(page, email):
                return False
            btn = self._wait_for(page, self.CONTINUE_BUTTONS, 3000)
            if btn is None:
                return False
            btn.click()
            settle(page, 2000)
        pw = self._wait_for(page, self.PASSWORD_FIELDS, 8000)
        if pw is None or not self._pick_saved(page, pw):
            return False
        btn = self._wait_for(page, self.SIGN_IN_BUTTONS, 3000)
        if btn is None:
            return False
        btn.click()
        settle(page, 4000)
        return True

    FIRST_NAME = ["input[name='firstName']", "#firstName"]

    def fill_shipping(self, page, line):
        self.guard(page)  # a captcha right after Buy It Now: the person solves it, then the bot goes on
        click_optional(page, ["button:has-text('Add a new address')", "a:has-text('Add a new address')",
                              "button:has-text('Change'):near(:text('Ship to'))"], 4000)
        self.guard(page)
        if find_required(page, self.FIRST_NAME) is None:
            self.guard(page)  # the captcha may have come up while the form was looked for
            if find_required(page, self.FIRST_NAME, tries=1) is None:
                raise VendorError("eBay checkout: the new address form (first name) did not open; nothing bought; "
                                  + page_buttons(page))
        first, last = split_name(line.ship_name)
        fill_field(page, self.FIRST_NAME, first, "first name")
        fill_field(page, ["input[name='lastName']", "#lastName"], last, "last name", required=bool(last))
        fill_field(page, ["input[name='addressLine1']", "#addressLine1"], line.address1, "street")
        fill_field(page, ["input[name='addressLine2']", "#addressLine2"], line.address2, "street 2", required=False)
        fill_field(page, ["input[name='city']", "#city"], line.city, "city")
        choose_state(page, ["select[name='stateOrProvince']", "#stateOrProvince", "input[name='stateOrProvince']"], line)
        fill_field(page, ["input[name='postalCode']", "#postalCode"], line.postcode, "postcode")
        phone = self.phone_for_form(line)  # eBay US: the customer's ZIP code, never their phone number
        fill_field(page, ["input[name='phoneNumber']", "#phoneNumber"], phone, "phone", required=bool(phone))
        click_required(page, ["button:has-text('Done')", "button:has-text('Save')", "button:has-text('Ship to this address')"],
                       "save address")
        settle(page)
        self.guard(page)
        if first_visible(page, self.place_selectors, 5000) is None:
            raise VendorError("checkout page with confirm-and-pay button not reached")
        self.confirm_address_shown(page, line)

    def submit_order(self, page):
        click_required(page, self.place_selectors, "Confirm and pay")
        settle(page, 3000)

    def read_order_number(self, page):
        m = self.order_re.search(body_text(page))
        return m.group(0) if m else None


# The item's buy box buttons for an error message: "Buy It Now [a#binBtn_btn_1]", "Add to cart [...]".
_BUY_BOX_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const words = /buy it now|add to cart|make offer|place bid|see details|sold out|out of stock|ended/i;
  const out = [];
  for (const e of document.querySelectorAll('a, button, [role=button], .x-buybox span, .vim span')) {
    const t = (e.innerText || '').trim().replace(/\s+/g, ' ');
    if (!t || t.length > 40 || !words.test(t) || !vis(e)) continue;
    const id = e.id ? '#' + e.id : (e.closest('[data-testid]') ? e.closest('[data-testid]').getAttribute('data-testid') : '');
    const s = t + (id ? ' [' + e.tagName.toLowerCase() + ' ' + id + ']' : '');
    if (!out.includes(s)) out.push(s);
    if (out.length >= 10) break;
  }
  return out;
}"""
