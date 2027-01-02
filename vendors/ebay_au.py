"""eBay AU: Buy It Now, the customer's address, postage within 7 days, PayPal with the American Express card.

1. Product page: the item's postage calculator is asked about the customer's postcode (it must post there), stock,
   price and quantity are read / set as for every vendor, then **Buy It Now**.
2. Checkout, "Send to": **Change** -> **Add a new address** -> the customer's name, street, suburb, state,
   postcode and phone; "Save as primary address" is unticked (the account's own address stays primary; the
   billing address is the one saved on the account) -> **Add**.
3. "Review order": the quantity must be the order's ("Item (N)"); postage: the free option arriving within
   ``DELIVERY_DAYS`` days, else the cheapest one within them; none within them: not bought (delivery too late).
   The last day of a range counts ("Get it by 9 - 11 Dec" -> 11 Dec).
4. "Order total" (item + postage) must be within the order's Max Total, or nothing is bought (core.pipeline).
5. Only with --place: **PayPal** -> **Pay with PayPal** -> in PayPal the **American Express** card -> **Pay**; the
   order number is read from eBay's success page. A PayPal sign-in or security check waits for the person at the
   laptop ("Action needed"); the bot never types a password.

Human pace: the page helpers wait for every page, pause between steps, move to a button before clicking and type
key by key; there is a longer pause before Pay. Nothing here hides that the browser is automated.
"""
import logging
import re
import time
from datetime import date

from core import delivery as dl
from core import ebay_rates
from core.address import split_name
from core.attention import wait_for_human
from core.price import parse_price
from .base import (ChallengeError, VendorError, address_choices, body_text, choose_state, click_loc, click_optional,
                   fill_field, first_visible, pause, settle, shows_all, wait_visible)
from .ebay import Ebay

log = logging.getLogger("orderbot")

DELIVERY_DAYS = 7
CHECKOUT_WAIT_MS = 40000   # after Buy It Now, how long eBay may take to open checkout
CHECKOUT_RETRY_S = 12      # still on the item page after this: Buy It Now once more
SEND_TO_WAIT_S = 20     # after adding the address, how long the Send to box may take to show it
SEND_TO_TRIES = 15
PAYPAL_WAIT_SECONDS = 90
SUCCESS_WAIT_SECONDS = 150
CARD_WANTED = r"american\s*express|\bamex\b"


class EbayAU(Ebay):
    name = "ebay_au"
    region = "au"
    reads_checkout_total = True
    qty_selectors = ["#qtyInput", "#qtyTextBox", "input[name='quantity']", "[data-testid='x-quantity'] input",
                     "input.x-quantity__input"]
    # Exact "Buy It Now" only: "Buy now, pay later may be available" sits right above it.
    add_selectors = ["a#binBtn_btn", "a#binBtn_btn_1", "[data-testid='x-bin-action'] a",
                     "[data-testid='x-bin-action'] button", "a:text-is('Buy It Now')", "button:text-is('Buy It Now')",
                     "span:text-is('Buy It Now')"]
    order_re = re.compile(r"\b\d{2}-\d{5}-\d{5}\b")
    SITE = "ebay.com.au"        # the success page is looked for on this site
    KEEP_PROVIDED = False       # eBay's address check: False = "We recommend", True = "You provided" (eBay US)
    COUNTRY_WORD = "australia"  # said once per address: twice in the Send to box = the list of addresses is open
    typed_over = None           # eBay US: the earlier customer's address this order was typed over

    def set_delivery_postcode(self, page, line):
        """Ask the item's postage calculator about the customer's postcode; stop when it doesn't post there.

        Stock and price on eBay do not change with the postcode. When eBay gives no answer the line goes on:
        checkout uses the customer's address and eBay refuses an address it does not post to.
        """
        self.postage = None
        path = ebay_rates.rates_path(page.url, line.postcode, line.buy_qty)
        if not path:
            return
        try:
            data = page.evaluate(ebay_rates.FETCH_JSON_JS, path)
        except Exception:
            data = None
        self.postage = ebay_rates.parse_rates(data) if data else None
        if self.postage and self.postage["status"] == ebay_rates.NO_DELIVERY:
            raise VendorError(f"eBay item does not post to {line.postcode}: {self.postage['text'][:160]}")

    # ---- checkout: Send to ---------------------------------------------------------------------------------
    def fill_shipping(self, page, line):
        if not self.wait_for_checkout(page):
            again = " (Buy It Now was clicked twice)" if getattr(self, "bin_clicked_again", False) else ""
            raise VendorError(f"eBay checkout did not open within {CHECKOUT_WAIT_MS // 1000} s of Buy It Now{again}; "
                              "nothing bought" + self.checkout_clue(page) + "; " + _where(page) + _open_panel(page))
        self.guard(page)
        if self.send_to_is_customer(page, line):
            log.info("      Send to already shows the customer's address")
        else:
            self.add_customer_address(page, line)
        if not self.wait_for_customer_send_to(page, line):
            raise VendorError("the customer's address is not the Send to address; not ordered; Send to shows: "
                              + self.send_to_text(page)[:120]
                              + ("; the list of addresses was open but the customer's address was not in it"
                                 if getattr(self, "address_list_seen", False) else "")
                              + "; Send to section: " + self.address_list_text(page)[:400]
                              + "; " + _where(page))

    def wait_for_checkout(self, page):
        """After Buy It Now: up to CHECKOUT_WAIT_MS for eBay's checkout page, looked for every second (eBay can take
        a while to open it, and the item page stays on screen meanwhile). Still on the item page after
        CHECKOUT_RETRY_S seconds: Buy It Now is clicked once more (it only opens checkout; nothing is paid)."""
        start = time.monotonic()
        deadline = start + CHECKOUT_WAIT_MS / 1000
        clicked_again = self.bin_clicked_again = False
        while True:
            # The item page can show "Ships to"; checkout counts only once the item page is gone.
            if "/itm/" not in (page.url or "") and wait_visible(page, CHECKOUT_READY, 500) is not None:
                return True
            if self.decline_offer(page):   # answered: eBay opens checkout from here, so the wait starts again
                start = time.monotonic()
                deadline = start + CHECKOUT_WAIT_MS / 1000
                continue
            if time.monotonic() >= deadline:
                return False
            self.guard(page)
            if not clicked_again and "/itm/" in (page.url or "") and time.monotonic() - start >= CHECKOUT_RETRY_S:
                clicked_again = True
                loc = first_visible(page, self.add_selectors, 1500)
                if loc is not None:
                    self.bin_clicked_again = True
                    log.info("      checkout not open after %d s: click Buy It Now again", CHECKOUT_RETRY_S)
                    click_loc(page, loc)
                    settle(page)
                    continue
            try:
                page.wait_for_timeout(1000)
            except Exception:
                return False

    def decline_offer(self, page):
        """An offer window eBay puts between Buy It Now and checkout (eBay US: protection plans). True when a button in
        it was clicked. Nothing to answer on eBay AU."""
        return False

    def checkout_clue(self, page):
        """What kept checkout from opening, for the error message ('' when nothing is known)."""
        return ""

    def wait_for_customer_send_to(self, page, line):
        """After the address is added eBay may leave Send to on "Select a delivery address": open the list with
        the Change under Send to and choose the customer's address (its "Select" link, or its radio button and a
        confirm button), with a real click. Up to SEND_TO_WAIT_S seconds; the order is only bought when Send to
        shows the customer's address."""
        choices = [[part.lower() for _, part in keys] for keys in address_choices(line)]
        deadline = time.monotonic() + SEND_TO_WAIT_S
        opened = 0
        self.address_list_seen = False
        for _ in range(SEND_TO_TRIES):
            if self.keep_provided_address(page):   # the address check window can open after the form closed
                continue
            if self.send_to_is_customer(page, line):
                return True
            picked = ""
            for keys in choices:
                try:
                    picked = page.evaluate(_MARK_CUSTOMER_JS, keys) or ""
                except Exception:
                    picked = ""
                if picked in ("select", "radio", "chosen"):
                    break
            if picked in ("select", "radio", "chosen"):
                log.info("      Send to: choose the customer's address (%s)", picked)
                if picked != "chosen":
                    click_loc(page, page.locator("[data-orderbot-click]").first)
                settle(page, 1000)
                if picked != "select":
                    click_optional(page, CONFIRM_ADDRESS, 1500)
                settle(page, 1500)
            elif picked == "list":  # the list is open but the customer's address is not (yet) in it
                self.address_list_seen = True
                settle(page, 1000)
            elif opened < 2 and (self.typed_over or re.search(r"select an? (delivery|shipping) address",
                                                              self.send_to_text(page).lower())) \
                    and self._click_in_send_to(page, "Change", strict=True):
                opened += 1
                log.info("      Send to: Change (open the list of addresses)")
                settle(page, 1500)
            else:
                settle(page, 1000)
            if time.monotonic() > deadline:
                break
        return self.send_to_is_customer(page, line)

    def address_list_text(self, page):
        try:
            return page.evaluate(_ADDRESS_LIST_TEXT_JS) or ""
        except Exception:
            return ""

    def send_to_text(self, page):
        try:
            return page.evaluate(_SEND_TO_JS) or ""
        except Exception:
            return ""

    def send_to_is_customer(self, page, line):
        """The Send to box (closed, one address) shows the customer's postcode, house number and street."""
        # eBay may leave "Select a delivery address" (eBay US: "Select a shipping address") above the chosen
        # address: that line is not the list.
        shown = re.sub(r"select an? (delivery|shipping) address", " ", self.send_to_text(page).lower())
        words = re.findall(r"[a-z0-9]+", shown)
        if "select" in words or words.count("edit") > 1 or words.count(self.COUNTRY_WORD) > 1:
            return False  # the list of addresses is open (Select / Edit links, several addresses): not decided yet
        text = " " + " ".join(words).upper() + " "
        return any(shows_all(text, keys) for keys in address_choices(line))

    def add_customer_address(self, page, line):
        log.info("      Send to: Change")
        if not self._click_in_send_to(page, "Change"):
            raise VendorError("'Change' not found under Send to; not ordered; " + _where(page))
        settle(page, 1200)
        self.open_address_form(page)
        self.type_address(page, line)
        self.save_address(page)

    def open_address_form(self, page):
        log.info("      Send to: Add a new address")
        if not self._click_in_send_to(page, "Add a new address"):
            raise VendorError("'Add a new address' not found; not ordered; " + _where(page))
        settle(page, 1200)
        if first_visible(page, FIRST_NAME, 10000) is None:
            raise VendorError("the new address form did not open; not ordered; " + _where(page))

    def type_address(self, page, line):
        first, last = split_name(line.ship_name)
        fill_field(page, FIRST_NAME, first, "first name")
        fill_field(page, LAST_NAME, last or first, "last name")
        fill_field(page, STREET_1, line.address1, "street address")
        fill_field(page, STREET_2, line.address2, "street address 2", required=False)
        fill_field(page, SUBURB, line.city, "suburb")
        choose_state(page, STATE, line)
        fill_field(page, POSTCODE, line.postcode, "postcode")
        fill_field(page, PHONE, _phone(self.phone_for_form(line)), "phone")  # eBay US: the ZIP code
        try:
            state = page.evaluate(_UNTICK_PRIMARY_JS)
        except Exception:
            state = ""
        if state == "stuck":
            raise VendorError("could not untick 'Save as primary address'; not ordered")
        log.info("      Save as primary address: %s", "unticked" if state in ("unticked", "already") else "not shown")
        pause(page)

    def save_address(self, page, buttons=None):
        add = first_visible(page, buttons or ADD_ADDRESS, 5000)
        if add is None:
            raise VendorError("'Add' button of the address form not found; not ordered; " + _where(page))
        log.info("      click %s", "Save" if buttons else "Add")
        click_loc(page, add)
        for _ in range(20):
            settle(page, 800)
            if self.keep_provided_address(page):
                continue
            if first_visible(page, FIRST_NAME, 300) is None:
                break
            if not self.KEEP_PROVIDED and click_optional(page, RECOMMENDED_ADDRESS, 500):
                log.info("      eBay suggests a corrected address: use it")  # eBay AU: the postal-checked version
            if not click_optional(page, USE_THIS_ADDRESS, 800):
                click_optional(page, KEEP_ENTERED, 500)
        else:
            problems = _form_alerts(page)
            raise VendorError("the address was not added" + (f"; eBay says: {problems}" if problems else "")
                              + "; not ordered")

    def keep_provided_address(self, page):
        """eBay US: after Add eBay may offer "We recommend" (its corrected address) or "You provided" (the address as
        typed). With KEEP_PROVIDED the customer's own address is kept: "You provided" is ticked, then the window's
        button. True when that window was handled."""
        if not self.KEEP_PROVIDED:
            return False
        try:
            state = page.evaluate(_MARK_PROVIDED_JS)
        except Exception:
            state = ""
        if not state:
            return False
        log.info("      eBay offers 'We recommend' / 'You provided': keep 'You provided' (the customer's address)")
        if state == "marked":
            click_loc(page, page.locator("[data-orderbot-click]").first)
            settle(page, 600)
            try:
                state = page.evaluate(_MARK_PROVIDED_JS)
            except Exception:
                state = ""
            if state == "marked":
                raise VendorError("could not tick 'You provided' in eBay's address window; not ordered; " + _where(page))
        if not click_optional(page, USE_THIS_ADDRESS + PROVIDED_CONFIRM, 3000):
            raise VendorError("'You provided' is ticked but the address window has no button to confirm it; "
                              "not ordered; " + _where(page))
        settle(page, 1500)
        return True

    def _click_in_send_to(self, page, text, strict=False):
        """Click the button / link ``text`` of the Send to section; strict: never one elsewhere on the page."""
        try:
            found = page.evaluate(_MARK_IN_SEND_TO_JS, [text, strict])
        except Exception:
            found = False
        if not found:
            return False
        click_loc(page, page.locator("[data-orderbot-click]").first)
        return True

    # ---- Review order: quantity, postage ------------------------------------------------------------------
    def choose_delivery(self, page, line, today=None):
        """Quantity check, then the postage option by the 7-day rule (free first, else the cheapest)."""
        today = today or date.today()
        self.check_item_count(page, line)
        options = dl.parse_options(self.postage_rows(page), today)
        if not options:
            text = self.review_text(page)
            when = dl.arrival_date(text, today)
            if when is None:
                raise VendorError("no delivery date found at eBay checkout; not bought (the 7-day limit could not "
                                  "be checked); " + _where(page))
            options = [dl.Option(-1, text[:200], when, dl.option_fee(text), True)]
        choice = dl.choose(options, today, limits=(DELIVERY_DAYS,), late_ok=self.late_ok)
        if choice.option is None:
            return {"too_late": True, "reason": choice.reason, "text": options[0].text}
        opt = choice.option
        if not opt.checked and opt.index >= 0:
            log.info("      postage: pick %s", opt.text[:80])
            radio = page.locator("input[type=radio]").nth(opt.index)
            try:
                radio.check(timeout=4000)
            except Exception:
                radio.evaluate("r => r.click()")
            settle(page, 2000)
            again = dl.parse_options(self.postage_rows(page), today)
            now = next((o for o in again if o.text == opt.text), None)
            if now is None or not now.checked:
                raise VendorError(f"could not select the postage option {opt.text[:80]!r}; not bought")
        log.info("      postage: %s", opt.text[:100])
        fee = opt.fee if opt.fee is not None else 0
        return {"date": opt.date, "days": opt.days(today), "fee": fee, "text": opt.text}

    def postage_rows(self, page):
        try:
            return page.evaluate(_POSTAGE_ROWS_JS) or []
        except Exception:
            return []

    def review_text(self, page):
        try:
            return page.evaluate(_REVIEW_TEXT_JS) or ""
        except Exception:
            return ""

    def check_item_count(self, page, line):
        """The order summary's "Item (N)" must be the order's quantity. When it is not, the Quantity dropdown of
        the checkout's item is set to the order's quantity and the summary read again; still wrong: not bought."""
        want = int(getattr(line, "buy_qty", 0) or 0)
        m = ITEM_COUNT_RE.search(body_text(page))
        if want <= 0 or not m:
            return
        got = int(m.group(1))
        log.info("      order summary: %d item(s), order quantity %d", got, want)
        if got == want or self.quantity_shown(page, want):
            return
        if self.set_checkout_quantity(page, want):
            settle(page, 2500)
            m = ITEM_COUNT_RE.search(body_text(page))
            got = int(m.group(1)) if m else got
            log.info("      order summary after setting the quantity: %d item(s)", got)
            if got == want or self.quantity_shown(page, want):
                return
        text = body_text(page)
        said = "; ".join(x.group(0) for x in [ITEM_LINE_RE.search(text), QTY_TEXT_RE.search(text)] if x)
        raise VendorError(f"eBay checkout has {got} item(s) but this order is for {want}; not bought"
                          + (f"; checkout shows: {' '.join(said.split())}" if said else "")
                          + (f"; item price {self.unit_price}" if getattr(self, "unit_price", None) else "")
                          + (f"; Quantity control: {self.qty_control}" if getattr(self, "qty_control", "") else ""))

    def quantity_shown(self, page, want):
        """True when checkout shows the order's quantity another way than "Item (N)" (which counts listings on
        eBay US): the item's own "Qty 2" / "Quantity: 2", or the amount next to "Item (1)" being ``want`` times
        the item price read on the product page ("Item (1) US $32.00" for 2 at $16.00)."""
        text = body_text(page)
        q = QTY_TEXT_RE.search(text)
        if q and int(q.group(1)) == want:
            log.info("      checkout shows %r: quantity %d", q.group(0), want)
            return True
        unit = getattr(self, "unit_price", None)
        a = ITEM_LINE_RE.search(text)
        if unit and a:
            amount = parse_price(a.group(2))
            if amount and abs(float(amount) - float(unit) * want) < 0.01:
                log.info("      checkout shows %r = %d x %s: quantity %d", a.group(0), want, unit, want)
                return True
        return False

    def set_checkout_quantity(self, page, want):
        """The item's Quantity control in checkout: choose ``want``. It is found by its "Quantity" label and may be
        a dropdown, eBay's own list button (click it, then the option) or a text box. True when something was set;
        the caller reads the page again to see that it took."""
        try:
            kind = page.evaluate(_MARK_QTY_CONTROL_JS, str(want)) or ""
        except Exception:
            kind = ""
        self.qty_control = kind or "none"
        if not kind:
            log.info("      checkout shows no Quantity control")
            return False
        loc = page.locator("[data-orderbot-qty]").first
        log.info("      checkout Quantity control (%s): set %d", kind, want)
        try:
            if kind == "select":
                try:
                    loc.select_option(str(want), timeout=4000)
                except Exception:
                    try:
                        loc.select_option(label=str(want), timeout=2000)
                    except Exception:  # a dropdown eBay draws over with its own button: choose it on the element
                        loc.evaluate("""(s, want) => { const o = [...s.options].find(o => o.value.trim() === want
                            || o.text.trim() === want); s.value = o.value;
                            s.dispatchEvent(new Event('input', {bubbles: true}));
                            s.dispatchEvent(new Event('change', {bubbles: true})); }""", str(want))
            elif kind == "input":
                loc.fill(str(want))
                loc.press("Tab")
            else:  # a button that opens a list of quantities
                click_loc(page, loc)
                settle(page, 800)
                opt = first_visible(page, [f"[role=option]:text-is('{want}')", f"li:text-is('{want}')",
                                           f"[role=menuitemradio]:text-is('{want}')", f"button:text-is('{want}')"], 3000)
                if opt is None:
                    self.qty_control = kind + " (no option " + str(want) + " in its list)"
                    page.keyboard.press("Escape")
                    return False
                click_loc(page, opt)
        except Exception as e:
            self.qty_control = f"{kind} ({type(e).__name__})"
            return False
        return True

    def read_checkout_total(self, page):
        m = ORDER_TOTAL_RE.search(body_text(page))
        return parse_price(m.group(1)) if m else None

    # ---- payment: PayPal, American Express, Pay -------------------------------------------------------------
    def submit_order(self, page):
        """Only with --place: PayPal -> Pay with PayPal -> American Express -> Pay -> eBay's success page.

        Anything wrong before the Pay click stops the line with nothing paid. After the Pay click nothing is
        raised: the line is recorded as purchased (with the number, or UNREAD) so it can never be bought twice.
        """
        self._done_page = page
        log.info("      payment: PayPal")
        go = None
        for attempt in range(2):  # a real click on the PayPal option; once more when the button does not change
            try:
                picked = page.evaluate(_MARK_PAYPAL_JS)
            except Exception:
                picked = ""
            if not picked:
                raise VendorError("payment option 'PayPal' not found; nothing paid; " + _where(page))
            if picked == "marked":
                click_loc(page, page.locator("[data-orderbot-click]").first)
            settle(page, 1500)
            go = first_visible(page, PAY_WITH_PAYPAL, 10000)
            if go is not None:
                break
            log.info("      'Pay with PayPal' not shown yet: choose PayPal again")
        if go is None:
            raise VendorError("'Pay with PayPal' not shown after choosing PayPal; nothing paid; " + _where(page))
        pause(page, 800, 1800)
        ctx = page.context
        before = list(ctx.pages)
        log.info("      click Pay with PayPal")
        click_loc(page, go)
        pp = _wait_for_page(ctx, before, page, lambda u: "paypal.com" in u, 60)
        if pp is None:
            raise VendorError("PayPal did not open after 'Pay with PayPal'; nothing paid; " + _where(page))
        settle(pp, 2500)
        self.paypal_signed_in(pp)
        self.choose_card(pp)
        pay = _wait_for_pay_button(pp, PAYPAL_WAIT_SECONDS)
        if pay is None:
            raise VendorError(f"PayPal 'Pay' button not shown within {PAYPAL_WAIT_SECONDS}s; nothing paid; "
                              + _where(pp))
        pause(pp, 1500, 3500)  # a person reads the amount before paying
        log.info("      click Pay (PayPal)")
        click_loc(pp, pay)  # ---- money moves from here on: never raise below this line
        try:
            self._done_page = self.wait_for_success(ctx, page) or page
        except Exception as e:
            log.info("      after Pay: %s: %s", type(e).__name__, str(e)[:150])

    def paypal_check(self, pp):
        """What PayPal asks of a person right now: 'password', 'code', 'sign-in' (email / mobile step), 'captcha',
        'security check', or '' when nothing. Captchas inside a frame count; tiny invisible ones do not."""
        try:
            kind = pp.evaluate(_PAYPAL_CHECK_JS) or ""
        except Exception:
            kind = ""
        if kind:
            return kind
        texts = [body_text(pp)]
        for frame in (getattr(pp, "frames", None) or [])[1:]:
            try:
                texts.append(frame.inner_text("body"))
            except Exception:
                pass
        m = PAYPAL_CHECK_RE.search(" ".join(texts))
        return "security check" if m else ""

    def paypal_signed_in(self, pp):
        """A PayPal sign-in, code or captcha: the person at the laptop does it; the bot never types into PayPal and
        never solves a captcha. They get the usual time (core.attention), then the bot carries on by itself."""
        def blocked():
            return bool(self.paypal_check(pp))
        kind = ""
        for _ in range(3):  # PayPal may show its login form for a moment while it loads
            kind = self.paypal_check(pp)
            if not kind:
                return
            pp.wait_for_timeout(2000)
        what = {"password": "a password", "code": "a one-time code", "sign-in": "to sign in (email or mobile)",
                "captcha": "a captcha"}.get(kind, "a security check")
        log.info("      PayPal asks for %s: waiting for the person at the laptop", what)
        if wait_for_human(pp, f"PayPal asks for {what} ({self.account.chrome_profile} profile)", blocked):
            settle(pp, 2000)
            return
        raise ChallengeError(f"PayPal asked for {what}; nobody did it on the laptop in time (nothing paid)")

    def choose_card(self, pp):
        """Tick the American Express card in PayPal's "Pay with" list (opening the full list when it is folded).
        A sign-in or captcha that shows up meanwhile is left to the person first."""
        for _ in range(3):
            self.paypal_signed_in(pp)
            for frame in (getattr(pp, "frames", None) or [pp]):
                try:
                    state = frame.evaluate(_PICK_CARD_JS, CARD_WANTED)
                except Exception:
                    state = ""
                if state == "marked":
                    click_loc(pp, frame.locator("[data-orderbot-click]").first)
                    settle(pp, 1500)
                    try:
                        state = frame.evaluate(_PICK_CARD_JS, CARD_WANTED)
                    except Exception:
                        state = ""
                if state == "checked":
                    log.info("      PayPal: American Express")
                    return
            if not click_optional(pp, SHOW_ALL_METHODS, 2000):
                pp.wait_for_timeout(2000)
        shown = " ".join(body_text(pp).split())[:250]
        raise VendorError("the American Express card is not in PayPal's 'Pay with' list (or could not be ticked); "
                          f"nothing paid; PayPal shows: {shown}; " + _where(pp))

    def wait_for_success(self, ctx, page):
        """After Pay: back on eBay, its success page (the PayPal window closes)."""
        end = time.monotonic() + SUCCESS_WAIT_SECONDS
        while time.monotonic() < end:
            for p in [page] + [x for x in getattr(ctx, "pages", []) if x is not page]:
                try:
                    url = (p.url or "").lower()
                except Exception:
                    continue
                if self.SITE not in url:
                    continue
                text = body_text(p)
                if SUCCESS_RE.search(text) and self.order_re.search(text):
                    settle(p, 1000)
                    log.info("      eBay success page")
                    return p
            try:
                page.wait_for_timeout(2000)
            except Exception:
                break
        log.info("      eBay success page not seen within %ds", SUCCESS_WAIT_SECONDS)
        return None

    def read_order_number(self, page):
        target = getattr(self, "_done_page", None) or page
        m = self.order_re.search(body_text(target))
        return m.group(0) if m else None


def _phone(phone):
    """eBay has the +61 country code in its own box: the number without it (0 in front)."""
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("61") and len(digits) == 11:
        digits = "0" + digits[2:]
    return digits or (phone or "")


def _form_alerts(page):
    try:
        return page.evaluate(r"""() => [...document.querySelectorAll('[role=alert], [class*=error i]')]
          .filter(e => e.offsetParent && e.innerText.trim()).map(e => e.innerText.trim().slice(0, 100))
          .slice(0, 4).join(' / ')""")
    except Exception:
        return ""


_WHERE_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  return [...new Set([...document.querySelectorAll('button, a, [role=button], input[type=submit]')].filter(vis)
    .map(b => (b.innerText || b.value || '').trim().replace(/\s+/g, ' ')).filter(t => t && t.length < 40))].slice(0, 14);
}"""


def _open_panel(page):
    """What else is open after Buy It Now: a window over the item page, or checkout in another tab."""
    parts = []
    try:
        text = page.evaluate(_OPEN_PANEL_JS) or ""
    except Exception:
        text = ""
    if text:
        parts.append("window on the page: " + text[:250])
    try:
        others = [p.url.split("?")[0] for p in page.context.pages if p is not page and "pay.ebay" in (p.url or "")]
    except Exception:
        others = []
    if others:
        parts.append("checkout opened in another tab: " + ", ".join(others))
    return "".join("; " + p for p in parts)


# A visible window drawn over the item page (eBay's dialogs / lightboxes): its text.
_OPEN_PANEL_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const box = [...document.querySelectorAll('[role=dialog], [aria-modal=true], .lightbox-dialog, .x-overlay, .drawer-dialog')]
    .find(vis);
  return box ? (box.innerText || '').replace(/\s+/g, ' ').trim() : '';
}"""


def _where(page):
    try:
        btns = page.evaluate(_WHERE_JS) or []
    except Exception:
        btns = []
    url = (getattr(page, "url", "") or "").split("?")[0]
    return (f"page {url}; buttons: " + ", ".join(btns))[:500]


def _wait_for_page(ctx, before, page, match, seconds):
    """The first tab (a new PayPal window, or ``page`` itself) whose address matches, polling each second."""
    for _ in range(max(1, int(seconds))):
        pages = [p for p in getattr(ctx, "pages", []) if p not in before] + [page]
        for p in pages:
            try:
                if match((p.url or "").lower()):
                    return p
            except Exception:
                continue
        try:
            page.wait_for_timeout(1000)
        except Exception:
            pass
    return None


def _wait_for_pay_button(pp, seconds):
    """PayPal loads and reloads before its Pay button shows: keep looking (also in its frames) until the button is
    visible, enabled and still there a moment later. Never while a login form is on screen."""
    for _ in range(max(1, seconds // 2)):
        try:
            if pp.locator("input[type=password]:visible").count():
                pp.wait_for_timeout(2000)
                continue
        except Exception:
            pass
        for frame in (getattr(pp, "frames", None) or [pp]):
            try:
                loc = first_visible(frame, PAYPAL_PAY, 500)
            except Exception:
                loc = None
            if loc is None:
                continue
            try:
                pp.wait_for_timeout(1200)
                if not (loc.is_visible() and loc.is_enabled()):
                    continue
            except Exception:
                continue
            return loc
        try:
            pp.wait_for_timeout(2000)
        except Exception:
            pass
    return None


CHECKOUT_READY = ["text=Order total", "text=Send to", "text=Ship to", "text=Review order"]
FIRST_NAME = ["input[name='firstName']", "#firstName", "input[id*='firstName' i]", "label:text-is('First name')"]
LAST_NAME = ["input[name='lastName']", "#lastName", "input[id*='lastName' i]", "label:text-is('Last name')"]
STREET_1 = ["input[name='addressLine1']", "#addressLine1", "input[id*='addressLine1' i]",
            "label:text-is('Street address')"]
STREET_2 = ["input[name='addressLine2']", "#addressLine2", "input[id*='addressLine2' i]",
            "label:has-text('Street address 2')"]
SUBURB = ["input[name='city']", "#city", "input[id*='city' i]", "label:text-is('Suburb')"]
STATE = ["select[name='stateOrProvince']", "#stateOrProvince", "select[id*='stateOrProvince' i]",
         "input[name='stateOrProvince']"]
POSTCODE = ["input[name='postalCode']", "#postalCode", "input[id*='postalCode' i]", "label:text-is('Postcode')"]
PHONE = ["input[name='phoneNumber']", "#phoneNumber", "input[id*='phone' i]", "input[type=tel]",
         "label:has-text('Phone number')"]
ADD_ADDRESS = ["button:text-is('Add')", "button[type=submit]:text-is('Add')"]
RECOMMENDED_ADDRESS = ["label:has-text('We recommend')", "[role=radio]:has-text('We recommend')"]
USE_THIS_ADDRESS = ["button:has-text('Use this address')"]
PROVIDED_CONFIRM = ["button:text-is('Confirm')", "button:has-text('Confirm address')", "button:text-is('Continue')",
                    "button:text-is('Done')", "button:text-is('Save')", "button:text-is('Use selected address')"]

# eBay's address check window: the "You provided" choice. 'checked' (already ticked), 'marked' (marked for a real
# click) or '' (no such window on screen).
_MARK_PROVIDED_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const re = /\byou\s+(provided|entered)\b/i;
  const radios = 'input[type=radio], [role=radio]';
  const rowOf = r => { let e = r; for (let i = 0; i < 6 && e.parentElement; i++) {
    if (e.parentElement.querySelectorAll(radios).length > 1) break; e = e.parentElement; } return e; };
  document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  for (const r of document.querySelectorAll(radios)) {
    const box = (r.id && document.querySelector('label[for="' + r.id + '"]')) || r.closest('label') || rowOf(r);
    const text = (r.innerText || '') + ' ' + (r.getAttribute('aria-label') || '') + ' ' + (box ? box.innerText || '' : '');
    if (!re.test(text) || !(vis(r) || (box && vis(box)))) continue;
    if (r.checked || r.getAttribute('aria-checked') === 'true') return 'checked';
    (vis(r) ? r : box).setAttribute('data-orderbot-click', '1');
    return 'marked';
  }
  return '';
}"""
CONFIRM_ADDRESS = ["button:text-is('Done')", "button:text-is('Confirm')", "button:text-is('Save')",
                   "button:text-is('Use this address')", "button:text-is('Apply')", "button:text-is('Select')"]
KEEP_ENTERED = ["button:has-text('Use the address I entered')", "button:has-text('as entered')",
                "button:has-text('Keep the address')", "button:has-text('Use original')"]
PAY_WITH_PAYPAL = ["button:has-text('Pay with PayPal')", "[role=button]:has-text('Pay with PayPal')",
                   # "PayPal" may be a logo: the button's own text is then just "Pay with"
                   r"button:text-matches('^\s*Pay with', 'i')", r"[role=button]:text-matches('^\s*Pay with', 'i')",
                   "button[aria-label*='Pay with PayPal' i]"]
PAYPAL_PAY = ["#payment-submit-btn", "[data-id='payment-submit-btn']", "button[data-testid='submit-button-initial']",
              "button:text-is('Pay')", "button:text-is('Pay Now')", "button:has-text('Complete Purchase')",
              "button:has-text('Agree and Pay')", "button:has-text('Pay AU$')", "button:has-text('Pay $')"]
SHOW_ALL_METHODS = ["a:has-text('Show all payment methods')", "button:has-text('Show all payment methods')"]
PAYPAL_CHECK_RE = re.compile(
    r"(security check|security challenge|verify it.s you|confirm it.s you|verify (that )?you.re (a )?human|"
    r"i.m not a robot|enter the code|we sent (you )?a (security )?code|one.time code|log in to your paypal|"
    r"email or mobile number|email address or mobile number|solve (this|the) puzzle)", re.I)  # captchas: by their frame
ITEM_COUNT_RE = re.compile(r"\bItems?\s*\((\d+)\)", re.I)
# "Item (1)  US $32.00": the summary's item line with its amount.
ITEM_LINE_RE = re.compile(r"\bItems?\s*\((\d+)\)\s*(?:AU|US)?\s*\$\s*([0-9][0-9,]*\.[0-9]{2})", re.I)
# The item's own quantity in checkout: "Qty 2", "Qty: 2", "Quantity 2", "Quantity: 2".
QTY_TEXT_RE = re.compile(r"\b(?:Qty|Quantity)\s*:?\s*(\d+)\b", re.I)
ORDER_TOTAL_RE = re.compile(r"Order total\s*(?:AU|US)?\s*\$\s*([0-9][0-9,]*\.[0-9]{2})", re.I)
SUCCESS_RE = re.compile(r"(order (?:is )?confirmed|thanks for your (?:order|purchase)|you.ve paid|order number)", re.I)

# The "Send to" box: its heading's section text.
_SEND_TO_JS = r"""() => {
  const h = [...document.querySelectorAll('h1,h2,h3,h4,div,span')].find(e => /^(send|ship) to$/i.test((e.innerText || '').trim()));
  if (!h) return '';
  // Climb to the box that holds the address; the "Select a delivery address" line does not count as one.
  const rest = e => (e.innerText || '').replace(/(send|ship) to|select an? (delivery|shipping) address/gi, '').trim().length;
  let box = h.parentElement;
  for (let k = 0; k < 4 && box && rest(box) < 25; k++) {
    if (box.parentElement && box.parentElement.querySelectorAll('h1,h2,h3').length > 1) break;  // next section
    box = box.parentElement;
  }
  return (box ? box.innerText : '').replace(/\s+/g, ' ').trim();
}"""
# Mark the button / link with exactly ``text`` in the Send to section (or anywhere, when the section has none).
_MARK_IN_SEND_TO_JS = r"""([text, strict]) => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  const own = b => vis(b) && (b.innerText || '').trim() === text;
  const h = [...document.querySelectorAll('h1,h2,h3,h4,div,span')].find(e => /^(send|ship) to$/i.test((e.innerText || '').trim()));
  let scope = document;
  if (h) { let box = h.parentElement;
    for (let k = 0; k < 5 && box; k++) {
      if (box.querySelectorAll('h1,h2,h3').length > 1) break;  // reached the next section (Pay with, Review order)
      if ([...box.querySelectorAll('a,button,[role=button]')].some(own)) { scope = box; break; }
      box = box.parentElement; } }
  if (strict && scope === document) return false;
  const hit = [...scope.querySelectorAll('a, button, [role=button]')].find(own);
  if (!hit) return false;
  hit.setAttribute('data-orderbot-click', '1');
  return true;
}"""
# The checkout item's Quantity control, marked with data-orderbot-qty: 'select' (a dropdown with ``want`` in it),
# 'input' (a text box) or 'button' (eBay's list button / combobox that opens the quantities); '' when none.
# Found by name / aria-label (qty, quantity), else next to an element whose own text is "Quantity" or "Qty".
_MARK_QTY_CONTROL_JS = r"""(want) => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-orderbot-qty]').forEach(e => e.removeAttribute('data-orderbot-qty'));
  const CONTROLS = 'select, input:not([type=hidden]):not([type=checkbox]):not([type=radio]), '
    + 'button[aria-haspopup], [role=combobox], [aria-haspopup=listbox], button.listbox-button__control';
  const kind = c => c.tagName === 'SELECT' ? 'select' : c.tagName === 'INPUT' ? 'input' : 'button';
  const usable = c => {
    if (c.tagName === 'SELECT') return [...c.options].some(o => o.value.trim() === want || o.text.trim() === want);
    return vis(c) && !c.disabled;
  };
  const pick = c => { c.setAttribute('data-orderbot-qty', '1'); return kind(c); };
  const named = [...document.querySelectorAll(CONTROLS)].filter(c => /\b(qty|quantity)\b/i.test(
    (c.id || '') + ' ' + (c.name || '') + ' ' + (c.getAttribute('aria-label') || '')));
  for (const c of named) if (usable(c) && (vis(c) || c.tagName === 'SELECT')) return pick(c);
  const labels = [...document.querySelectorAll('label, span, div, p, dt, h3, h4')]
    .filter(e => vis(e) && /^(quantity|qty)\s*:?$/i.test((e.innerText || '').trim()));
  for (const l of labels) {
    const target = l.htmlFor ? document.getElementById(l.htmlFor) : null;
    if (target && target.matches(CONTROLS) && usable(target)) return pick(target);
    let box = l;
    for (let k = 0; k < 4 && box; k++) {
      const c = [...box.querySelectorAll(CONTROLS)].find(usable);
      if (c) return pick(c);
      box = box.parentElement;
    }
  }
  return '';
}"""
# Untick "Save as primary address": 'unticked' / 'already' / 'missing' / 'stuck'.
_UNTICK_PRIMARY_JS = r"""() => {
  const box = [...document.querySelectorAll('input[type=checkbox]')].find(b => {
    const l = (document.querySelector('label[for="' + b.id + '"]') || b.closest('label') || b.parentElement || {}).innerText || '';
    return /save as primary address/i.test(l); });
  if (!box) return 'missing';
  if (!box.checked) return 'already';
  box.click();
  return box.checked ? 'stuck' : 'unticked';
}"""
# On the list of addresses: click "Select" of the one with the customer's postcode, number and street.
_MARK_CUSTOMER_JS = r"""(keys) => {
  const norm = t => ' ' + (t || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim() + ' ';
  const has = box => !!box && keys.every(p => norm(box.innerText || box.textContent).includes(' ' + p + ' '));
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  const mark = e => { e.setAttribute('data-orderbot-click', '1'); };
  // "Select" links of the list (their text may carry hidden screen-reader words: "Select John Hare, 69 ...").
  const label = e => ((e.innerText || e.textContent || '') + ' ' + (e.getAttribute('aria-label') || '')).trim();
  const selects = [...document.querySelectorAll('a, button, [role=button], [role=link]')].filter(e =>
    vis(e) && label(e).length < 160 && /^select\b/i.test(label(e)) && !/^select a /i.test(label(e)));
  for (const b of selects) {
    let box = b.parentElement;
    for (let k = 0; k < 6 && box; k++) {
      if (selects.filter(o => box.contains(o)).length > 1) { box = null; break; }  // two rows: too far up
      if (has(box)) break;
      box = box.parentElement;
    }
    if (has(box)) { mark(b); return 'select'; }
  }
  // A list with a radio button per address: the radio whose own row holds the customer's postcode, number and street.
  for (const r of document.querySelectorAll('input[type=radio], [role=radio]')) {
    let box = r.parentElement;
    for (let k = 0; k < 6 && box; k++) {
      if (box.querySelectorAll('input[type=radio], [role=radio]').length > 1) { box = null; break; }
      if (has(box)) break;
      box = box.parentElement;
    }
    if (!has(box) || !vis(r) && !vis(box)) continue;
    if (r.checked || r.getAttribute('aria-checked') === 'true') return 'chosen';
    mark(vis(r) ? r : box);
    return 'radio';
  }
  return selects.length ? 'list' : '';
}"""
# What the open list of addresses (a pop-up, else the Send to box) says, for the failure message.
_ADDRESS_LIST_TEXT_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const d = [...document.querySelectorAll('[role=dialog], [aria-modal=true]')].find(e => vis(e) && clean(e.innerText));
  if (d) return 'pop-up: ' + clean(d.innerText);
  const h = [...document.querySelectorAll('h1,h2,h3,h4,div,span')].find(e => /^(send|ship) to$/i.test((e.innerText || '').trim()));
  if (!h) return '';
  let box = h.parentElement;
  for (let k = 0; k < 5 && box && !/\b(edit|select)\b.*\d{4}|\d{4}.*\b(edit|select)\b/is.test(box.innerText || ''); k++)
    box = box.parentElement;
  return clean(box ? box.innerText : '');
}"""
# Postage options: each radio with its own row's text (payment methods have no date and are dropped later).
_POSTAGE_ROWS_JS = r"""() => [...document.querySelectorAll('input[type=radio]')].map((r, index) => {
  let el = r, text = '';
  for (let k = 0; k < 6 && el.parentElement; k++) {
    const up = el.parentElement;
    if (up.querySelectorAll('input[type=radio]').length > 1) break;
    el = up; text = el.innerText || '';
  }
  return {index, text: text.replace(/\s+/g, ' ').trim(), checked: r.checked};
})"""
_REVIEW_TEXT_JS = r"""() => {
  const h = [...document.querySelectorAll('h1,h2,h3,div,span')].find(e => /^(Postage|Review order)$/.test((e.innerText || '').trim()));
  return h && h.parentElement ? h.parentElement.innerText.replace(/\s+/g, ' ') : '';
}"""
# "Pay with": choose PayPal (its radio when there is one, else the innermost box that says just "PayPal").
# "Pay with": mark the PayPal option for a real click ('marked'); 'chosen' when it is already selected; '' if none.
_MARK_PAYPAL_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const label = e => (e.innerText || e.getAttribute('aria-label') || '').trim();
  const on = e => e.checked || ['true'].includes(e.getAttribute('aria-checked')) || e.getAttribute('aria-pressed') === 'true';
  document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  const radio = [...document.querySelectorAll('input[type=radio], [role=radio]')].find(r =>
    /^paypal$/i.test(label(r)) || /^(paypal\s*)+$/i.test(((document.querySelector('label[for="' + r.id + '"]')
      || r.closest('label') || r.parentElement || {}).innerText || '').trim()));
  if (radio && on(radio)) return 'chosen';
  // the option itself (a button / label / radio tile), else the innermost box that says just "PayPal"
  const tiles = [...document.querySelectorAll('button, [role=button], [role=radio], label')]
    .filter(e => vis(e) && /^(paypal\s*)+$/i.test(label(e)));
  const boxes = [...document.querySelectorAll('li, div, span')].filter(e => vis(e) && /^(paypal\s*)+$/i.test(label(e)));
  let hit = (radio && vis(radio) ? radio : null) || tiles[0] || boxes[boxes.length - 1];
  if (!hit && radio) hit = radio.closest('label') || radio.parentElement;
  if (!hit) return '';
  hit.setAttribute('data-orderbot-click', '1');
  return 'marked';
}"""
# What PayPal asks of a person: a password / code / email-or-mobile field, or a captcha frame big enough to see.
_PAYPAL_CHECK_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const inputs = [...document.querySelectorAll('input')].filter(i => i.type !== 'hidden' && vis(i));
  if (inputs.some(i => i.type === 'password' || i.name === 'login_password')) return 'password';
  if (inputs.some(i => (i.autocomplete || '') === 'one-time-code' || /otp|security.?code/i.test(i.name + ' ' + i.id)))
    return 'code';
  if (inputs.some(i => i.type === 'email' || i.type === 'tel' && /phone|mobile|login/i.test(i.name + ' ' + i.id)
      || ['email', 'login_email', 'login_phone'].includes(i.id) || ['login_email', 'login_phone'].includes(i.name)))
    return 'sign-in';
  const big = f => { const r = f.getBoundingClientRect(); return vis(f) && r.width >= 150 && r.height >= 60; };
  if ([...document.querySelectorAll('iframe')].some(f => big(f)
      && /captcha|challenge|arkose|funcaptcha|hcaptcha/i.test((f.src || '') + ' ' + (f.title || '') + ' ' + (f.name || ''))))
    return 'captcha';
  return '';
}"""
# PayPal "Pay with": 'checked' when the card row is selected, 'marked' for a real click, '' when not there.
_PICK_CARD_JS = r"""(src) => {
  const re = new RegExp(src, 'i');
  for (const r of document.querySelectorAll('input[type=radio], [role=radio]')) {
    let box = r, text = '';
    for (let k = 0; k < 5 && box.parentElement; k++) {
      const up = box.parentElement;
      if (up.querySelectorAll('input[type=radio], [role=radio]').length > 1) break;
      box = up; text = box.innerText || '';
    }
    if (!re.test(text + ' ' + (r.getAttribute('aria-label') || ''))) continue;
    if (r.checked || r.getAttribute('aria-checked') === 'true') return 'checked';
    document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
    const vis = e => { const q = e.getBoundingClientRect(); return q.width > 0 && q.height > 0; };
    (vis(r) ? r : (r.closest('label') || box)).setAttribute('data-orderbot-click', '1');  // clicked for real
    return 'marked';
  }
  return '';
}"""
