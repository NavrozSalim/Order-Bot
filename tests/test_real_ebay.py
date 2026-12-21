"""eBay AU purchase in a real Chrome against local copies of the pages (built from the live screenshots): item page
with Buy It Now, checkout with Send to (Change -> Add a new address), Review order with postage options, Pay with
(PayPal), and PayPal's window with the American Express card and Pay."""
from datetime import date

import pytest

pw = pytest.importorskip("playwright.sync_api")

import vendors.base as base  # noqa: E402
import vendors.ebay_au as eb  # noqa: E402
from core.browser import Account  # noqa: E402
from tests.test_real_checkout import browser, fast_settle  # noqa: E402,F401

TODAY = date(2026, 12, 4)
ITEM_URL = "https://www.ebay.com.au/itm/Heavy-Duty-Wall-Mount/123456789012"

EBAY_ITEM = """<html><body><h1>Heavy Duty Wall Mount Tilt Swivel Bracket Double Arms 32-85" LED/Plasma/LCD TVs</h1>
<div class="x-price-primary"><span class="ux-textspans">AU $82.91</span></div>
<p>Buy now, pay later may be available</p>
<label>Quantity: <input id="qtyInput" value="1"></label> <span>More than 10 available - 354 sold</span>
<div data-testid="x-bin-action"><a href="https://pay.ebay.com.au/rxo?action=create&item=123456789012">Buy It Now</a></div>
<a href="#">Add to cart</a> <a href="#">Make offer</a></body></html>"""

FREE_IN_TIME = ("Free delivery in 2-4 days", "Get it by 9 – 11 Dec", "Standard Parcel Delivery", "")
PAID = ("Est. delivery: 9 – 14 Dec", "Australia Post Parcel Post", "AU $5.99", "5.99")


def checkout(options=(FREE_IN_TIME, PAID)):
    radios = "".join(
        f"<label class='opt'><input type='radio' name='postage' value='{i}' data-fee='{o[3] or 0}' {'checked' if i == 0 else ''}"
        f" onchange='postage(this)'> <span>{o[0]}</span><br><span>{o[1]}</span><br><span>{o[2]}</span></label>"
        for i, o in enumerate(options))
    first_fee = options[0][3] or "0"
    return """<html><body><h1>Checkout</h1>
<section><h2>Pay with</h2>
 <div role="radio" aria-checked="false" class="pm">Add new card</div>
 <div role="radio" aria-checked="false" class="pm" onclick="pickPay(this)">PayPal</div>
 <div role="radio" aria-checked="false" class="pm">Afterpay 4 payments of AU $20.73</div>
 <div role="radio" aria-checked="false" class="pm">Zip From AU $10/week</div>
</section>
<section id="sendto"><h2>Send to</h2><div id="addr"></div></section>
<section><h2>Review order</h2><p>wislife</p><p>Heavy Duty Wall Mount Tilt Swivel Bracket</p><p>AU $82.91</p>
 <label>Quantity <select id="q"><option selected>1</option><option>2</option></select></label>
 <h3>Postage</h3>""" + radios + """</section>
<aside><h2>Order Summary</h2><p>Item (1) AU $82.91</p><p>Postage <span id="pst">FEE0</span></p>
 <p>Order total AU $<span id="tot">TOT0</span></p>
 <button id="confirm" disabled onclick="alert('card payment is not used')">Confirm and pay</button></aside>
<script>
let addrs = [{n:'Jess Johnstone', s:'129 Moorindil St', c:'TEWANTIN, QLD 4565', p:'0409415245', sel:true, primary:true},
             {n:'John Opo', s:'86 Laver Road', c:'Dapto, NSW 2530', p:'0401823354'}];
window.saved = null;
function closedView(){ const a = addrs.find(x => x.sel);
  document.getElementById('addr').innerHTML = `<p>${a.n}</p><p>${a.s}</p><p>${a.c}</p><p>Australia</p><p>${a.p}</p>`
    + '<a href="#" onclick="listView();return false">Change</a>'; }
function listView(){
  document.getElementById('addr').innerHTML = addrs.map((a, i) => `<div class="row">${a.sel ? '<span>SELECTED</span>' : ''}`
    + `<p>${a.n}</p><p>${a.s}</p><p>${a.c}</p><p>Australia</p><p>${a.p}</p>`
    + (a.sel ? '<a href="#">Edit</a>' : `<a href="#" onclick="pickAddr(${i});return false">Select</a> | <a href="#">Edit</a>`) + '</div>').join('')
    + '<button onclick="formView()">Add a new address</button> <button onclick="closedView()">Cancel</button>'; }
function pickAddr(i){ addrs.forEach((a, k) => a.sel = k === i); closedView(); }
function formView(){ document.getElementById('addr').innerHTML = `
  <select name="country"><option>Australia</option></select>
  <input name="firstName" placeholder="First name"><input name="lastName" placeholder="Last name">
  <input name="addressLine1" placeholder="Street address"><input name="addressLine2" placeholder="Street address 2 (optional)">
  <input name="city" placeholder="Suburb"><select name="stateOrProvince"><option value="">State</option>
  <option value="NSW">New South Wales</option><option value="QLD">Queensland</option><option value="VIC">Victoria</option></select>
  <input name="postalCode" placeholder="Postcode"><input name="phoneNumber" placeholder="Phone number (required)">
  <input type="checkbox" id="prim" checked><label for="prim">Save as primary address</label>
  <button onclick="addAddr()">Add</button> <button onclick="listView()">Cancel</button>`; }
function v(n){ return document.querySelector('[name="' + n + '"]').value; }
function addAddr(){
  if (!v('firstName') || !v('addressLine1') || !v('city') || !v('stateOrProvince') || !v('postalCode') || !v('phoneNumber')) return;
  window.saved = {first: v('firstName'), last: v('lastName'), street: v('addressLine1'), city: v('city'),
    state: v('stateOrProvince'), postcode: v('postalCode'), phone: v('phoneNumber'), primary: document.getElementById('prim').checked};
  addrs.forEach(a => a.sel = false);
  addrs.push({n: v('firstName') + ' ' + v('lastName'), s: v('addressLine1'), c: v('city') + ', ' + v('stateOrProvince') + ' ' + v('postalCode'),
    p: v('phoneNumber'), sel: true});
  closedView(); }
function postage(r){ const fee = Number(r.dataset.fee);
  document.getElementById('pst').innerText = fee ? 'AU $' + fee.toFixed(2) : 'Free';
  document.getElementById('tot').innerText = (82.91 + fee).toFixed(2); }
function pickPay(el){ document.querySelectorAll('.pm').forEach(p => p.setAttribute('aria-checked', 'false'));
  el.setAttribute('aria-checked', 'true'); const b = document.getElementById('confirm');
  b.disabled = false; b.innerText = 'Pay with PayPal';
  b.onclick = () => window.open('https://www.paypal.com/checkoutnow?token=EC-1', 'pp', 'width=500,height=700'); }
closedView();
</script></body></html>""".replace("FEE0", "Free" if first_fee == "0" else "AU $" + first_fee).replace(
        "TOT0", f"{82.91 + float(first_fee):.2f}")


PAYPAL = """<html><body><h2>Pay with</h2>
<label><input type="radio" name="fs" value="amex"> American Express® Qantas Business Rewards Card Credit •1234 $82.91</label>
<label><input type="radio" name="fs" value="bank" checked> Macquarie Bank Everyday account</label>
<a href="#">Show all payment methods</a> <a href="#">+ Add card</a>
<p>Order details Purchase amount $82.91 Quantity: 1</p>
<button id="payment-submit-btn" onclick="pay()">Pay</button>
<script>function pay(){ const v = document.querySelector('input[name=fs]:checked').value;
  window.opener.location.href = 'https://pay.ebay.com.au/rxo/success?paid=' + v; window.close(); }</script></body></html>"""
PAYPAL_LOGIN = "<html><body><h1>Log in to your PayPal account</h1><input type='email'><input type='password'></body></html>"
SUCCESS = """<html><body><h1>Order confirmed</h1><p>Thanks for your order! Order number: 12-34567-89012</p>
<p id="how"></p><script>document.getElementById('how').innerText = 'paid with ' +
  new URLSearchParams(location.search).get('paid');</script></body></html>"""


class EbayLine:
    order_id, sku, ship_name, phone = "UVUDN2JG", "TFS-EB-1-New", "Emily Russo", "+61451132734"
    address1, address2, city, postcode, state_code, state_raw, country = (
        "5 Gresham Street", "", "Sydney", "2000", "NSW", "NSW", "AU")
    buy_qty, title = 1, "Heavy Duty Wall Mount"


@pytest.fixture
def page(browser, monkeypatch):  # noqa: F811
    for mod in (base, eb):
        monkeypatch.setattr(mod, "settle", fast_settle)
    monkeypatch.setattr(base, "PAUSE_MIN_MS", 1)
    monkeypatch.setattr(base, "PAUSE_MAX_MS", 2)
    monkeypatch.setattr(eb, "pause", lambda p, lo=0, hi=0: None)
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    yield pg
    ctx.close()


def serve_ebay(page, checkout_page, paypal_page=PAYPAL):
    pages = {"www.ebay.com.au/itm/": EBAY_ITEM, "pay.ebay.com.au/rxo/success": SUCCESS, "pay.ebay.com.au/rxo": checkout_page,
             "www.paypal.com/checkoutnow": paypal_page}
    keys = sorted(pages, key=len, reverse=True)

    def handler(route):
        url = route.request.url
        for k in keys:
            if k in url:
                return route.fulfill(status=200, content_type="text/html", body=pages[k])
        return route.fulfill(status=404, content_type="text/html", body="<html><body>not found</body></html>")
    page.context.route("**/*", handler)


def to_review(page, checkout_page, paypal_page=PAYPAL):
    serve_ebay(page, checkout_page, paypal_page)
    page.goto(ITEM_URL)
    v = eb.EbayAU(Account("e", "ebay_au", "au", "Profile 2"))
    v.add_to_cart(page)  # Buy It Now
    v.fill_shipping(page, EbayLine())
    return v


def test_ebay_buy_it_now_new_address_free_postage_paypal_amex(page):
    v = to_review(page, checkout())
    saved = page.evaluate("window.saved")
    assert saved == {"first": "Emily", "last": "Russo", "street": "5 Gresham Street", "city": "Sydney", "state": "NSW",
                     "postcode": "2000", "phone": "0451132734", "primary": False}
    assert "Emily Russo" in v.send_to_text(page) and "Jess" not in v.send_to_text(page)
    delivery = v.choose_delivery(page, EbayLine(), today=TODAY)
    assert (delivery["days"], str(delivery["fee"])) == (7, "0") and "Free delivery" in delivery["text"]
    assert str(v.read_checkout_total(page)) == "82.91"
    v.submit_order(page)
    assert v.read_order_number(page) == "12-34567-89012"
    assert "paid with amex" in v._done_page.inner_text("body")


CONFIRM_DIALOG = r"""
window.origAdd = addAddr;
addAddr = function(){
  if (!v('firstName') || !v('addressLine1')) return;
  document.body.insertAdjacentHTML('beforeend', '<div role="dialog" id="dlg"><h2>Confirm address</h2>'
    + '<label><input type="radio" name="pick" id="rec" checked> We recommend 3 Kanuna Place</label>'
    + '<label><input type="radio" name="pick" id="own"> You provided</label>'
    + '<button onclick="window.recommended = document.getElementById(\'rec\').checked; '
    + 'document.getElementById(\'dlg\').remove(); window.origAdd()">Use this address</button></div>');
};
closedView();
</script></body></html>"""


def test_ebay_confirm_address_dialog_uses_the_recommended_address(page):
    html = checkout().replace("closedView();\n</script></body></html>", CONFIRM_DIALOG)
    assert "Confirm address" in html
    v = to_review(page, html)
    assert page.evaluate("window.recommended") is True
    assert page.evaluate("window.saved")["street"] == "5 Gresham Street"
    assert "Emily Russo" in v.send_to_text(page)


SLOW_REDRAW = """
const drawn = closedView;
closedView = function(){
  if (!window.slow) return drawn();
  document.getElementById('addr').innerHTML = '<p>Select a delivery address</p>';
  setTimeout(drawn, 2500);
};
window.slow = false;
closedView();
</script></body></html>"""


def test_ebay_waits_while_the_send_to_box_is_redrawn_after_the_address_is_added(page):
    html = checkout().replace("closedView();\n</script></body></html>", SLOW_REDRAW)
    serve_ebay(page, html)
    page.goto(ITEM_URL)
    v = eb.EbayAU(Account("e", "ebay_au", "au", "Profile 2"))
    v.add_to_cart(page)
    page.evaluate("window.slow = true")  # after Add the box says "Select a delivery address" for 2.5 s
    v.fill_shipping(page, EbayLine())
    assert "Emily Russo" in v.send_to_text(page)


UNSELECTED = r"""
const drawn2 = closedView, listed = listView;
closedView = function(){
  if (window.nosel && !addrs.some(a => a.sel)) {
    document.getElementById('addr').innerHTML = '<p>Select a delivery address</p>'
      + '<a href="#" onclick="window.changes = (window.changes || 0) + 1; listView(); return false">Change</a>';
  } else {
    drawn2();
    // eBay may leave the "Select a delivery address" line above the address it now shows
    if (window.keepline) document.getElementById('addr').insertAdjacentHTML('afterbegin', '<p>Select a delivery address</p>');
  }
};
listView = function(){
  if (window.ebaylist) {  // like eBay's: rows, "Select | Edit", hidden screen-reader words, real clicks only
    const clip = 'position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap';
    document.getElementById('addr').innerHTML = '<p>Select a delivery address</p>' + addrs.map((a, i) =>
      `<div class="row"><div><p>${a.n}</p><p>${a.s}</p><p>${a.c}</p><p>Australia</p><p>${a.p}</p></div>`
      + `<div><a href="#" onclick="if (event.isTrusted) pickAddr(${i}); return false">Select<span style="${clip}"> ${a.n}, ${a.s}</span></a>`
      + ` | <a href="#">Edit</a></div></div>`).join('');
    return;
  }
  if (!window.radios) return listed();
  window.chosen = null;
  document.getElementById('addr').innerHTML = '<div role="dialog"><h3>Select a delivery address</h3>' + addrs.map((a, i) =>
    `<div class="row"><label><input type="radio" name="addr" onclick="window.chosen=${i}"> ${a.n} ${a.s} ${a.c} Australia</label></div>`
    ).join('') + '<button onclick="if (window.chosen !== null) pickAddr(window.chosen)">Done</button></div>';
};
window.nosel = false; window.radios = false; window.ebaylist = false;
closedView();
</script></body></html>"""


def unselected_checkout(page, radios, ebaylist=False):
    html = checkout().replace("closedView();\n</script></body></html>", UNSELECTED)
    serve_ebay(page, html)
    page.goto(ITEM_URL)
    v = eb.EbayAU(Account("e", "ebay_au", "au", "Profile 2"))
    v.add_to_cart(page)
    # The customer's address was just added and saved, but eBay left Send to on "Select a delivery address".
    page.evaluate("addrs.forEach(a => a.sel = false); addrs.push({n: 'Emily Russo', s: '5 Gresham Street', "
                  "c: 'Sydney, NSW 2000', p: '0451132734'});"
                  f"window.nosel = true; window.radios = {'true' if radios else 'false'}; "
                  f"window.ebaylist = {'true' if ebaylist else 'false'}; closedView()")
    return v


def test_ebay_send_to_left_on_select_a_delivery_address_opens_the_list_and_selects_the_customer(page):
    v = unselected_checkout(page, radios=False)
    assert "Select a delivery address" in v.send_to_text(page)
    assert v.wait_for_customer_send_to(page, EbayLine())
    assert "Emily Russo" in v.send_to_text(page) and "Jess" not in v.send_to_text(page)


def test_ebay_address_list_with_radio_buttons_and_a_done_button(page):
    v = unselected_checkout(page, radios=True)
    assert v.wait_for_customer_send_to(page, EbayLine())
    assert "Emily Russo" in v.send_to_text(page)


def test_ebay_list_like_the_real_one_select_link_with_hidden_words_needs_a_real_click(page):
    v = unselected_checkout(page, radios=False, ebaylist=True)
    assert v.wait_for_customer_send_to(page, EbayLine())
    assert "Emily Russo" in v.send_to_text(page) and "Jess" not in v.send_to_text(page)


def test_ebay_select_a_delivery_address_line_left_above_the_chosen_address(page):
    v = unselected_checkout(page, radios=False, ebaylist=True)
    page.evaluate("window.keepline = true")
    assert v.wait_for_customer_send_to(page, EbayLine())
    shown = v.send_to_text(page)
    assert "Select a delivery address" in shown and "Emily Russo" in shown and "Jess" not in shown
    assert page.evaluate("window.changes") == 1   # the list was opened once, not again after choosing


def test_ebay_open_list_is_never_taken_for_the_chosen_address(page):
    v = unselected_checkout(page, radios=False, ebaylist=True)
    page.evaluate("listView()")   # the list shows the customer's address among others, nothing chosen yet
    assert not v.send_to_is_customer(page, EbayLine())


def test_ebay_change_is_only_clicked_inside_send_to(page):
    page.set_content("<section><h2>Pay with</h2><button onclick=\"window.wrong = true\">Change</button></section>"
                     "<section><h2>Send to</h2><p>Select a delivery address</p></section>")
    v = eb.EbayAU(Account("e", "ebay_au", "au", "Profile 2"))
    assert v._click_in_send_to(page, "Change", strict=True) is False
    assert page.evaluate("window.wrong") is None


def test_ebay_failure_message_shows_the_send_to_list(page):
    v = unselected_checkout(page, radios=False, ebaylist=True)
    page.evaluate("listView()")
    line = EbayLine()
    line.postcode, line.address1 = "9999", "1 Nowhere Road"   # not in the list
    eb.SEND_TO_TRIES, old = 2, eb.SEND_TO_TRIES
    try:
        assert not v.wait_for_customer_send_to(page, line)
    finally:
        eb.SEND_TO_TRIES = old
    assert v.address_list_seen
    text = v.address_list_text(page)
    assert "Emily Russo" in text and "Select" in text and "Buyer Protection" not in text


def strict_checkout():
    """Like eBay's: the PayPal option ignores a script click, and "PayPal" on the button is only a logo."""
    html = checkout()
    for a, b in (('onclick="pickPay(this)"', 'onclick="if (event.isTrusted) pickPay(this)"'),
                 ("b.innerText = 'Pay with PayPal';",
                  "b.innerHTML = 'Pay with <img alt=\"\" width=\"60\" height=\"14\" src=\"data:image/gif;base64,R0lGODlhAQABAAAAACw=\">';")):
        assert a in html
        html = html.replace(a, b)
    return html


STRICT_PAYPAL = PAYPAL.replace('<input type="radio" name="fs" value="amex">',
                               '<input type="radio" name="fs" value="amex" onclick="if (!event.isTrusted) event.preventDefault()">')


def test_ebay_paypal_option_and_amex_need_real_clicks_and_the_button_shows_a_logo(page):
    assert STRICT_PAYPAL != PAYPAL
    v = to_review(page, strict_checkout(), STRICT_PAYPAL)
    v.choose_delivery(page, EbayLine(), today=TODAY)
    v.submit_order(page)
    assert v.read_order_number(page) == "12-34567-89012"
    assert "paid with amex" in v._done_page.inner_text("body")


def test_ebay_paid_postage_within_7_days_when_free_is_too_slow(page):
    slow_free = ("Free delivery", "Get it by 12 – 14 Dec", "Standard Parcel Delivery", "")
    fast_paid = ("Est. delivery: 8 – 10 Dec", "Australia Post Express", "AU $5.99", "5.99")
    v = to_review(page, checkout((slow_free, fast_paid)))
    delivery = v.choose_delivery(page, EbayLine(), today=TODAY)
    assert str(delivery["fee"]) == "5.99" and delivery["days"] == 6
    assert page.is_checked("input[name=postage][value='1']")
    assert str(v.read_checkout_total(page)) == "88.90"  # Max Total is checked against this by the pipeline


def test_ebay_nothing_within_7_days_is_not_bought(page):
    slow = (("Free delivery", "Get it by 9 – 13 Dec", "Standard", ""), ("Est. delivery: 10 – 14 Dec", "Post", "AU $5.99", "5.99"))
    v = to_review(page, checkout(slow))
    delivery = v.choose_delivery(page, EbayLine(), today=TODAY)
    assert delivery.get("too_late") and "more than 7 days" in delivery["reason"]


def test_ebay_wrong_quantity_is_not_bought(page):
    v = to_review(page, checkout())

    class TwoItems(EbayLine):
        buy_qty = 2

    with pytest.raises(base.VendorError, match="1 item"):
        v.choose_delivery(page, TwoItems(), today=TODAY)


def test_ebay_paypal_sign_in_pays_nothing(page, monkeypatch):
    monkeypatch.setattr(eb, "wait_for_human", lambda *a, **k: False)
    v = to_review(page, checkout(), PAYPAL_LOGIN)
    v.choose_delivery(page, EbayLine(), today=TODAY)
    with pytest.raises(base.ChallengeError, match="nothing paid"):
        v.submit_order(page)
    assert "/success" not in page.url


PAYPAL_EMAIL_STEP = ("<html><body><h1>Pay with PayPal</h1><p>Enter your email address to get started.</p>"
                     "<input type='email' id='email' placeholder='Email or mobile number'><button>Next</button>"
                     "</body></html>")
CAPTCHA_FRAME = ('<iframe id="cap" title="hCaptcha security challenge" src="about:blank" width="320" height="160">'
                 '</iframe>')


def person(monkeypatch, then):
    """wait_for_human stand-in: the person does the PayPal step (``then(page)``); records what the bot asked."""
    asked = []

    def human(pg, problem, still_blocked, minutes=None):
        asked.append(problem)
        assert still_blocked()          # the bot waits while PayPal still asks
        then(pg)
        return not still_blocked()      # and only goes on once the page has changed
    monkeypatch.setattr(eb, "wait_for_human", human)
    return asked


def test_ebay_paypal_email_step_waits_for_the_person_then_pays(page, monkeypatch):
    asked = person(monkeypatch, lambda pg: pg.set_content(PAYPAL))
    v = to_review(page, checkout(), PAYPAL_EMAIL_STEP)
    v.choose_delivery(page, EbayLine(), today=TODAY)
    v.submit_order(page)
    assert asked and "sign in" in asked[0]
    assert "paid with amex" in v._done_page.inner_text("body")


def test_ebay_paypal_captcha_frame_waits_for_the_person_then_pays(page, monkeypatch):
    asked = person(monkeypatch, lambda pg: pg.evaluate("document.getElementById('cap').remove()"))
    v = to_review(page, checkout(), PAYPAL.replace("<h2>Pay with</h2>", CAPTCHA_FRAME + "<h2>Pay with</h2>"))
    v.choose_delivery(page, EbayLine(), today=TODAY)
    v.submit_order(page)
    assert asked and "captcha" in asked[0]
    assert "paid with amex" in v._done_page.inner_text("body")


def test_ebay_paypal_invisible_recaptcha_and_its_notice_do_not_stop_the_bot(page, monkeypatch):
    asked = person(monkeypatch, lambda pg: None)
    quiet = PAYPAL.replace("<h2>Pay with</h2>", '<iframe title="reCAPTCHA" src="about:blank" width="1" height="1"></iframe>'
                           "<p>This site is protected by reCAPTCHA.</p><h2>Pay with</h2>")
    v = to_review(page, checkout(), quiet)
    v.choose_delivery(page, EbayLine(), today=TODAY)
    v.submit_order(page)
    assert asked == []
    assert "paid with amex" in v._done_page.inner_text("body")


def test_ebay_paypal_without_amex_pays_nothing(page):
    no_amex = PAYPAL.replace("American Express® Qantas Business Rewards Card", "Visa Debit")
    v = to_review(page, checkout(), no_amex)
    v.choose_delivery(page, EbayLine(), today=TODAY)
    with pytest.raises(base.VendorError, match="American Express card is not"):
        v.submit_order(page)
    assert "/success" not in page.url


EBAY_US_ITEM = """<html><body><div id="gh"><a href="#">Hi WE!</a><button>Expand Cart</button></div>
<h1>Wall Mount Bracket</h1><div class="x-price-primary"><span class="ux-textspans">US $16.00</span></div>
<label>Quantity: <input id="qtyTextBox" value="1"></label> <span>10 available</span>
<div class="x-buybox"><p>Buy now, pay later may be available</p>
<ul><li><div data-testid="x-bin-action"><a class="ux-call-to-action fake-btn" href="https://pay.ebay.com/rxo?action=create&item=370591359366">
<span class="ux-call-to-action__cell"><span class="ux-call-to-action__text">Buy It Now</span></span></a></div></li>
<li><div data-testid="x-atc-action"><a class="ux-call-to-action" href="#"><span>Add to cart</span></a></div></li></ul></div>
</body></html>"""
EBAY_US_AUCTION = EBAY_US_ITEM.replace(
    """<div data-testid="x-bin-action"><a class="ux-call-to-action fake-btn" href="https://pay.ebay.com/rxo?action=create&item=370591359366">
<span class="ux-call-to-action__cell"><span class="ux-call-to-action__text">Buy It Now</span></span></a></div>""",
    """<div data-testid="x-bid-action"><a href="#"><span>Place bid</span></a></div>""")


def serve_us(page, item):
    pages = {"www.ebay.com/itm/": item, "pay.ebay.com/rxo": "<html><body><h1>Checkout</h1></body></html>"}

    def handler(route):
        for k, body in pages.items():
            if k in route.request.url:
                return route.fulfill(status=200, content_type="text/html", body=body)
        return route.fulfill(status=404, content_type="text/html", body="<html><body>not found</body></html>")
    page.context.route("**/*", handler)


def test_ebay_us_buy_it_now_in_the_new_buy_box_is_clicked(page, monkeypatch):
    import vendors.ebay as ebay_us
    monkeypatch.setattr(ebay_us, "settle", fast_settle)
    serve_us(page, EBAY_US_ITEM)
    page.goto("https://www.ebay.com/itm/370591359366")
    v = ebay_us.Ebay(Account("e", "ebay", "us", "eBay US"))
    v.set_quantity(page, 2)
    v.add_to_cart(page)
    assert "pay.ebay.com/rxo" in page.url


def test_ebay_us_item_without_buy_it_now_says_what_the_buy_box_shows(page, monkeypatch):
    import vendors.ebay as ebay_us
    monkeypatch.setattr(ebay_us, "settle", fast_settle)
    serve_us(page, EBAY_US_AUCTION)
    page.goto("https://www.ebay.com/itm/370591359366")
    v = ebay_us.Ebay(Account("e", "ebay", "us", "eBay US"))
    with pytest.raises(base.VendorError, match="Buy It Now not found") as e:
        v.add_to_cart(page)
    assert "Place bid" in str(e.value) and "Hi WE" not in str(e.value)


def test_ebay_phone_without_country_code():
    assert eb._phone("+61451132734") == "0451132734"
    assert eb._phone("0409 415 245") == "0409415245"


def test_captcha_frames_are_seen_but_not_the_invisible_recaptcha_badge(page):
    from vendors.ebay import Ebay
    page.set_content("<html><body><h1>Checkout</h1><iframe title='reCAPTCHA' "   # Google's address, without loading it
                     "src='about:blank#recaptcha/api2/anchor?size=invisible' width='256' height='60'></iframe>"
                     "</body></html>", wait_until="domcontentloaded")
    assert Ebay.challenge(page) is None
    page.set_content("<html><body><h1>Pardon Our Interruption</h1><iframe title='Widget containing checkbox for hCaptcha "
                     "security challenge' src='about:blank' width='300' height='80'></iframe></body></html>")
    assert Ebay.challenge(page) == "captcha"


# eBay US checkout: the eBay AU page with the US words ("Ship to", United States, US $) and a saved card under Pay with.
def us_checkout():
    page = (checkout().replace("Send to", "Ship to").replace("<p>Australia</p>", "<p>United States</p>")
            .replace("AU $", "US $")
            .replace('<option value="NSW">', '<option value="TX">Texas</option><option value="NSW">')
            .replace('<div role="radio" aria-checked="false" class="pm">Add new card</div>',
                     '<div role="radio" aria-checked="false" class="pm" id="CC_1" onclick="pickCard(this)">'
                     'x-6321 card ending in 6321</div>'))
    script = """function pickCard(el){ document.querySelectorAll('.pm').forEach(p => p.setAttribute('aria-checked', 'false'));
  el.setAttribute('aria-checked', 'true'); const b = document.getElementById('confirm'); b.disabled = false;
  b.onclick = () => { location.href = 'https://pay.ebay.com/rxo/success?paid=card6321'; }; }
closedView();
</script></body></html>"""
    assert page.endswith("closedView();\n</script></body></html>")
    return page[: -len("closedView();\n</script></body></html>")] + script


class UsLine:
    order_id, sku, ship_name, phone = "27044006", "EWMB-522", "Dana Hill", "2035550100"
    address1, address2, city, postcode, state_code, state_raw, country = (
        "3216 Oak Street", "", "Keller", "76248-1234", "TX", "TX", "US")
    buy_qty, title = 1, "Wall Mount Bracket"


def test_ebay_us_checkout_ship_to_zip_in_phone_box_and_saved_card(page, monkeypatch):
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    monkeypatch.setattr(us, "payment_setting", lambda: "6321")
    pages = {"www.ebay.com/itm/": EBAY_US_ITEM, "pay.ebay.com/rxo/success": SUCCESS, "pay.ebay.com/rxo": us_checkout()}
    keys = sorted(pages, key=len, reverse=True)
    page.context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body=next((pages[k] for k in keys if k in route.request.url), "<html><body>not found</body></html>")))
    page.goto("https://www.ebay.com/itm/370591359366")
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)
    v.fill_shipping(page, UsLine())
    saved = page.evaluate("window.saved")
    assert saved["phone"] == "76248" and saved["state"] == "TX" and saved["postcode"] == "76248-1234"
    assert saved["primary"] is False
    assert "Dana Hill" in v.send_to_text(page)
    v.choose_delivery(page, UsLine(), today=TODAY)
    assert str(v.read_checkout_total(page)) == "82.91"
    v.submit_order(page)
    assert "paid with card6321" in v._done_page.inner_text("body")
    assert v.read_order_number(page) == "12-34567-89012"


def test_ebay_us_select_a_shipping_address_line_above_the_chosen_address(page, monkeypatch):
    """The real eBay US page after Add: "Ship to / Select a shipping address" and below it the customer's address."""
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    keep_line = us_checkout().replace("document.getElementById('addr').innerHTML = `<p>${a.n}</p>",
                                      "document.getElementById('addr').innerHTML = `<p>Select a shipping address</p><p>${a.n}</p>")
    assert "Select a shipping address" in keep_line
    pages = {"www.ebay.com/itm/": EBAY_US_ITEM, "pay.ebay.com/rxo": keep_line}
    page.context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body=next((pages[k] for k in pages if k in route.request.url), "<html><body>not found</body></html>")))
    page.goto("https://www.ebay.com/itm/370591359366")
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)
    v.fill_shipping(page, UsLine())   # no error: the line above the address is not the list
    shown = v.send_to_text(page)
    assert "Select a shipping address" in shown and "Dana Hill" in shown and "Jess" not in shown


def test_ebay_us_without_a_payment_setting_pays_nothing(page, monkeypatch):
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "payment_setting", lambda: "")
    with pytest.raises(base.VendorError, match="ebay_us_payment"):
        us.EbayUS(Account("e", "ebay", "us", "eBay US")).submit_order(page)


def test_ebay_us_quantity_is_taken_only_when_the_box_is_left(page, monkeypatch):
    """Like eBay: the typed quantity counts once the box loses focus (change event); Buy It Now carries it."""
    import vendors.ebay as ebay_us
    monkeypatch.setattr(ebay_us, "settle", fast_settle)
    item = EBAY_US_ITEM.replace(
        '<input id="qtyTextBox" value="1">',
        '<input id="qtyTextBox" value="1" onchange="document.querySelector(\'[data-testid=x-bin-action] a\').href'
        ' = \'https://pay.ebay.com/rxo?action=create&item=370591359366&qty=\' + this.value">')
    serve_us(page, item)
    page.goto("https://www.ebay.com/itm/370591359366")
    v = ebay_us.Ebay(Account("e", "ebay", "us", "eBay US"))
    v.set_quantity(page, 2)
    v.add_to_cart(page)
    assert "qty=2" in page.url


def test_ebay_us_checkout_with_one_item_is_set_to_the_order_quantity(page, monkeypatch):
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    html = us_checkout().replace('<select id="q">', '<select id="q" aria-label="Quantity" onchange="document.querySelector(\'aside p\')'
                                 '.innerText = \'Item (\' + this.value + \') US $165.82\'">')
    pages = {"www.ebay.com/itm/": EBAY_US_ITEM, "pay.ebay.com/rxo": html}
    page.context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body=next((pages[k] for k in pages if k in route.request.url), "<html><body>not found</body></html>")))
    page.goto("https://www.ebay.com/itm/370591359366")
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)

    class Two(UsLine):
        buy_qty = 2
    v.check_item_count(page, Two())          # 1 shown: set to 2, then the summary says 2
    assert "Item (2)" in page.inner_text("aside")


def _summary(page, html):
    page.set_content("<html><body><h1>Checkout</h1>" + html + "</body></html>", wait_until="domcontentloaded")


def test_ebay_us_item_1_with_twice_the_price_is_one_listing_of_two(page):
    import vendors.ebay_us as us
    from decimal import Decimal

    class Two(UsLine):
        buy_qty = 2
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.unit_price = Decimal("16.00")
    _summary(page, "<aside><h2>Order summary</h2><p>Item (1) US $32.00</p><p>Order total US $32.00</p></aside>")
    v.check_item_count(page, Two())                    # accepted: 2 x $16.00
    _summary(page, "<section><p>Wall Mount Bracket</p><p>Qty 2</p></section><aside><p>Item (1) US $30.00</p></aside>")
    v.check_item_count(page, Two())                    # accepted: the item says Qty 2
    _summary(page, "<aside><h2>Order summary</h2><p>Item (1) US $16.00</p></aside>")
    with pytest.raises(base.VendorError, match=r"checkout shows: Item \(1\) US \$16\.00") as e:
        v.check_item_count(page, Two())                # really one: not bought
    assert "item price 16.00" in str(e.value)


QTY_SCRIPT = """<script>function setq(n){ document.getElementById('sum').innerText = 'Item (1) US $' + (16 * n).toFixed(2);
  document.getElementById('shown').innerText = n; }</script>"""
QTY_LISTBOX = """<section><p>Wall Mount Bracket</p><div class="qty"><span>Quantity</span>
<span class="listbox-button"><button type="button" aria-haspopup="listbox" id="qbtn"
 onclick="document.getElementById('lb').hidden = false"><span id="shown">1</span></button>
<div role="listbox" id="lb" hidden><div role="option" onclick="setq(1)">1</div><div role="option"
 onclick="setq(2); document.getElementById('lb').hidden = true">2</div><div role="option">3</div></div></span></div></section>
<aside><p id="sum">Item (1) US $16.00</p></aside>"""
QTY_INPUT = """<section><p>Wall Mount Bracket</p><label for="qin">Quantity</label>
<input id="qin" value="1" onchange="setq(Number(this.value))"><span id="shown" hidden>1</span></section>
<aside><p id="sum">Item (1) US $16.00</p></aside>"""
QTY_HIDDEN_SELECT = """<section><p>Wall Mount Bracket</p><div><span>Quantity</span>
<select name="quantity" style="opacity:0;position:absolute;width:1px;height:1px" onchange="setq(Number(this.value))">
<option>1</option><option>2</option><option>3</option></select><button type="button"><span id="shown">1</span></button></div></section>
<aside><p id="sum">Item (1) US $16.00</p></aside>"""


@pytest.mark.parametrize("control", [QTY_LISTBOX, QTY_INPUT, QTY_HIDDEN_SELECT], ids=["listbox", "input", "hidden-select"])
def test_ebay_checkout_quantity_control_is_set_to_the_order_quantity(page, control):
    import vendors.ebay_us as us
    from decimal import Decimal

    class Two(UsLine):
        buy_qty = 2
    _summary(page, control + QTY_SCRIPT)
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.unit_price = Decimal("16.00")
    v.check_item_count(page, Two())                 # Quantity 1 / $16.00 shown: set to 2, then $32.00
    assert "$32.00" in page.inner_text("#sum")


def test_ebay_checkout_without_a_quantity_control_says_so(page):
    import vendors.ebay_us as us
    from decimal import Decimal

    class Two(UsLine):
        buy_qty = 2
    _summary(page, "<section><p>Quantity 1</p></section><aside><p>Item (1) US $16.00</p></aside>")
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.unit_price = Decimal("16.00")
    with pytest.raises(base.VendorError, match="Quantity control: none"):
        v.check_item_count(page, Two())


def test_ebay_us_store_card_comes_before_the_laptop_payment_setting(page, monkeypatch):
    """One eBay account, a card per store: agent.json "store_cards" picks the card even when "ebay_us_payment" is PayPal."""
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    monkeypatch.setattr(base, "settle", fast_settle)
    monkeypatch.setattr(us, "payment_setting", lambda: "paypal")
    monkeypatch.setattr(base, "card_for_store", lambda name: {"ZAK": "6321", "WMS": "5460"}.get(name, ""))
    pages = {"www.ebay.com/itm/": EBAY_US_ITEM, "pay.ebay.com/rxo/success": SUCCESS, "pay.ebay.com/rxo": us_checkout()}
    keys = sorted(pages, key=len, reverse=True)
    page.context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body=next((pages[k] for k in keys if k in route.request.url), "<html><body>not found</body></html>")))
    page.goto("https://www.ebay.com/itm/370591359366")
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.store_name = "ZAK"
    v.add_to_cart(page)
    v.fill_shipping(page, UsLine())
    v.choose_delivery(page, UsLine(), today=TODAY)
    v.submit_order(page)
    assert "paid with card6321" in v._done_page.inner_text("body")


def test_ebay_us_store_card_not_saved_on_the_account_pays_nothing(page, monkeypatch):
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    monkeypatch.setattr(base, "settle", fast_settle)
    monkeypatch.setattr(base, "card_for_store", lambda name: "5460")
    page.set_content(us_checkout())
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.store_name = "WMS"
    with pytest.raises(base.VendorError, match="ending in 5460 is not on the payment page"):
        v.submit_order(page)


def _slow_bin_item(js):
    """The eBay US item page whose Buy It Now runs ``js`` instead of opening checkout at once."""
    return EBAY_US_ITEM.replace('href="https://pay.ebay.com/rxo?action=create&item=370591359366"',
                                f'href="#" onclick="{js};return false"')


def _serve_bin(page, item):
    pages = {"www.ebay.com/itm/": item, "pay.ebay.com/rxo": us_checkout()}
    page.context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body=next((pages[k] for k in pages if k in route.request.url), "<html><body>not found</body></html>")))
    page.goto("https://www.ebay.com/itm/370591359366")


def test_ebay_checkout_that_opens_slowly_after_buy_it_now_is_waited_for(page, monkeypatch):
    """Live 2026-12-21: checkout took longer than one look and the item page was still showing."""
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    item = _slow_bin_item("setTimeout(() => { location.href = 'https://pay.ebay.com/rxo?action=create&item=1' }, 3000)")
    assert "setTimeout" in item
    _serve_bin(page, item)
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)
    assert "/itm/" in page.url
    v.fill_shipping(page, UsLine())
    assert "pay.ebay.com/rxo" in page.url and "Dana Hill" in v.send_to_text(page)
    assert v.bin_clicked_again is False


def test_ebay_buy_it_now_that_did_nothing_is_clicked_once_more(page, monkeypatch):
    import vendors.ebay_au as au
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    monkeypatch.setattr(au, "CHECKOUT_RETRY_S", 1)
    item = _slow_bin_item("if (window.once) { location.href = 'https://pay.ebay.com/rxo?action=create&item=1' } "
                          "else { window.once = 1 }")
    _serve_bin(page, item)
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)
    v.fill_shipping(page, UsLine())
    assert "pay.ebay.com/rxo" in page.url and v.bin_clicked_again is True


def test_ebay_checkout_that_never_opens_says_so_and_buys_nothing(page, monkeypatch):
    import vendors.ebay_au as au
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    monkeypatch.setattr(au, "CHECKOUT_RETRY_S", 1)
    monkeypatch.setattr(au, "CHECKOUT_WAIT_MS", 4000)
    _serve_bin(page, _slow_bin_item("void 0"))
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)
    with pytest.raises(base.VendorError, match=r"did not open within 4 s of Buy It Now \(Buy It Now was clicked twice\)"):
        v.fill_shipping(page, UsLine())


def _us_to_send_to(page, html):
    import vendors.ebay_us as us
    pages = {"www.ebay.com/itm/": EBAY_US_ITEM, "pay.ebay.com/rxo": html}
    page.context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html",
        body=next((pages[k] for k in pages if k in route.request.url), "<html><body>not found</body></html>")))
    page.goto("https://www.ebay.com/itm/370591359366")
    v = us.EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.add_to_cart(page)
    v.fill_shipping(page, UsLine())
    return v


def test_ebay_us_address_check_keeps_you_provided_not_we_recommend(page, monkeypatch):
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    html = us_checkout().replace("closedView();\n</script></body></html>", CONFIRM_DIALOG)
    assert "You provided" in html
    v = _us_to_send_to(page, html)
    assert page.evaluate("window.recommended") is False          # "You provided" was ticked
    assert page.evaluate("window.saved")["street"] == "3216 Oak Street"
    assert "Dana Hill" in v.send_to_text(page)


# The real eBay US window can open after the form is gone, as tiles with a Confirm button.
LATE_PROVIDED = r"""
window.origAdd = addAddr;
addAddr = function(){
  if (!v('firstName') || !v('addressLine1')) return;
  document.getElementById('addr').style.display = 'none';   // the form closes while eBay checks the address
  setTimeout(() => document.body.insertAdjacentHTML('beforeend', '<div role="dialog" id="dlg"><h2>Verify your address</h2>'
    + '<div role="radio" aria-checked="true" id="rec" onclick="tick(this)"><b>We recommend</b> 3216 OAK ST</div>'
    + '<div role="radio" aria-checked="false" id="own" onclick="tick(this)"><b>You provided</b> 3216 Oak Street</div>'
    + '<button onclick="window.recommended = document.getElementById(\'rec\').getAttribute(\'aria-checked\') === \'true\'; '
    + 'document.getElementById(\'dlg\').remove(); document.getElementById(\'addr\').style.display = \'\'; window.origAdd()">Confirm</button></div>'), 1200);
};
function tick(el){ document.querySelectorAll('#dlg [role=radio]').forEach(r => r.setAttribute('aria-checked', 'false'));
  el.setAttribute('aria-checked', 'true'); }
closedView();
</script></body></html>"""


def test_ebay_us_you_provided_window_that_opens_after_the_form_closed(page, monkeypatch):
    import vendors.ebay_us as us
    monkeypatch.setattr(us, "settle", fast_settle)
    v = _us_to_send_to(page, us_checkout().replace("closedView();\n</script></body></html>", LATE_PROVIDED))
    assert page.evaluate("window.recommended") is False
    assert "Dana Hill" in v.send_to_text(page)
