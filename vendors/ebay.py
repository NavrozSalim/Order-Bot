"""eBay US. The URL is the exact variation; Buy It Now goes straight to checkout (no cart)."""
import re

from core.address import split_name
from .base import (Vendor, VendorError, body_text, choose_state, click_optional, click_required, fill_field,
                   first_visible, settle)


class Ebay(Vendor):
    name = "ebay"
    region = "us"
    # eBay's header shows "Hi! Sign in or register" (a link to signin.ebay.*) only when nobody is signed in.
    signed_out_selectors = ["#gh a[href*='signin.ebay']:visible", "header a[href*='signin.ebay']:visible",
                            "#gh-ug a[href*='signin']:visible", "#gh-ug-flex a[href*='signin']:visible"]
    blocked_page_phrases = ["pardon our interruption", "access denied", "service unavailable", "something went wrong",
                            "temporarily unavailable", "too many requests", "we're experiencing technical",
                            "error page", "http error 5", "this site can't be reached", "err_"]
    stock_selectors = ["#qtySubTxt", ".d-quantity__availability", "[data-testid='x-quantity'] .x-quantity__availability"]
    price_selectors = [".x-price-primary .ux-textspans", "[data-testid='x-price-primary']", "[itemprop='price']",
                       "#prcIsum"]
    qty_selectors = ["#qtyTextBox", "input[name='quantity']", "[data-testid='x-quantity'] input"]
    add_selectors = ["a#binBtn_btn", "a:has-text('Buy It Now')", "button:has-text('Buy It Now')"]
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

    def fill_shipping(self, page, line):
        self.guard(page)
        click_optional(page, ["button:has-text('Add a new address')", "a:has-text('Add a new address')",
                              "button:has-text('Change'):near(:text('Ship to'))"], 4000)
        first, last = split_name(line.ship_name)
        fill_field(page, ["input[name='firstName']", "#firstName"], first, "first name")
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
