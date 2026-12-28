"""US orders are typed over an address the bot saved for an earlier customer; no new address for every order."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.browser import Account
from vendors import amazon as amz
from vendors import base, ebay_au, ebay_us
from vendors import typed_addresses as ta
from vendors.amazon_au import AmazonAU
from vendors.base import VendorError


def line(name="New Buyer", address1="12 Main St", address2="", city="Springfield", state="IL", postcode="62704-1234"):
    return SimpleNamespace(ship_name=name, address1=address1, address2=address2, city=city, state_code=state, state_raw=state,
                           postcode=postcode, country="US", phone="2035550100", buy_qty=1)


OLD = line("Old Buyer", "7 Elm Ave", "Apt 9", "Phoenix", "AZ", "85001")
AMAZON = Account("US Amazon", "amazon", "us", "us-amazon")
EBAY = Account("US eBay", "ebay", "us", "us-ebay")


# ---------------------------------------------------------------- what the bot remembers

def test_the_last_typed_address_comes_first_and_the_one_typed_over_is_gone(typed_addresses_file):
    assert ta.typed(AMAZON) == []
    ta.remember(AMAZON, OLD)
    old = ta.typed(AMAZON)[0]
    ta.remember(AMAZON, line(), old)
    assert [r["name"] for r in ta.typed(AMAZON)] == ["New Buyer"]
    ta.remember(AMAZON, line())                                     # the same order again: one entry
    assert len(ta.typed(AMAZON)) == 1 and ta.typed(EBAY) == []      # every purchase account has its own
    for n in range(20):
        ta.remember(AMAZON, line(f"Buyer {n}"))
    assert len(ta.typed(AMAZON)) == ta.MOST and ta.typed(AMAZON)[0]["name"] == "Buyer 19"
    assert set(json.loads(typed_addresses_file.read_text())) == {"amazon|us-amazon"}


def test_kept_names_and_a_damaged_file(typed_addresses_file):
    ta.remember(AMAZON, OLD)
    assert ta.typed(AMAZON, ["old  buyer"]) == [] and len(ta.typed(AMAZON, ["Buyer Old", ""])) == 1
    typed_addresses_file.write_text("{half")
    assert ta.typed(AMAZON) == []
    ta.remember(AMAZON, OLD)
    assert len(ta.typed(AMAZON)) == 1


def test_a_row_must_show_name_zip_number_and_street():
    assert ta.words({"name": "New Buyer", "address1": "12 Main St", "postcode": "62704-1234"}) == [
        "NEW BUYER", "62704", "12", "MAIN"]
    assert ta.words({"name": "", "address1": "12 Main St", "postcode": "62704"}) == []


def test_what_is_left_of_the_earlier_customer():
    before = {"address 2": "Apt 9", "state": "AZ", "city": "Saint Louis", "postcode": "85001"}
    wanted = {"address 2": "", "state": "IL", "city": "St Louis", "postcode": "62704"}
    assert ta.left_over(before, dict(before), wanted) == ["address 2", "state", "postcode"]   # one city, two spellings
    assert ta.left_over(before, {"state": "IL", "postcode": "62704"}, wanted) == []
    assert ta.left_over({"state": "IL"}, {"state": "IL"}, wanted) == []                        # the same state


def test_the_file_is_not_in_git_and_updates_keep_it():
    import laptop_update

    ignored = Path(ta.__file__).parents[1] / ".gitignore"
    assert "work/" in ignored.read_text(encoding="utf-8").split() and "work/" in laptop_update.KEEP_FOLDERS


# ---------------------------------------------------------------- Amazon US

class Field:
    def __init__(self, form, what):
        self.form, self.what = form, what

    def fill(self, value):
        self.form[self.what] = value


class AmazonPage:
    """Checkout with a list of saved addresses. ``at``: review (its Change opens the list), list or form."""
    url = "https://www.amazon.com/checkout"
    NAMES = {"enterAddressFullName": "full name", "enterAddressLine1": "address 1", "enterAddressLine2": "address 2",
             "enterAddressCity": "city", "enterAddressPostalCode": "postcode", "enterAddressPhoneNumber": "phone"}

    def __init__(self, book, at="list", folded=(), draws_after=0, edit_opens=True, stubborn=()):
        self.book, self.at, self.folded, self.draws, self.edit_opens = list(book), at, list(folded), draws_after, edit_opens
        self.stubborn, self.form, self.editing, self.clicked, self.waited = set(stubborn), {}, None, [], 0

    def wait_for_timeout(self, ms):
        self.waited += 1

    def evaluate(self, js, arg=None):
        if js != amz._EDIT_TYPED_JS:
            return None
        if self.at != "list" or self.waited < self.draws or not self.book:
            return "no list"
        for i, words in enumerate(arg):
            for n, a in enumerate(self.book):
                shown = f" {base._norm(' '.join(str(v) for v in a.values()))} "
                if all(f" {w} " in shown for w in words):
                    self.clicked.append("edit " + a["full name"])
                    if self.edit_opens:
                        self.at, self.editing, self.form = "form", n, dict(a)
                    return i
        return "not listed"

    def what(self, selectors):
        if selectors is amz.STATE_FIELDS:
            return "state"
        found = re.search(r"enterAddress\w+", " ".join(selectors))
        return self.NAMES.get(found[0]) if found else None

    def save(self):
        row = {"address 2": "", **{k: v for k, v in self.form.items() if k != "phone"}}
        if self.editing is None:
            self.book.append(row)
        else:
            self.book[self.editing] = row
        self.at = "list"


def as_row(ln):
    return {"full name": ln.ship_name, "address 1": ln.address1, "address 2": ln.address2, "city": ln.city,
            "state": ln.state_code, "postcode": ln.postcode}


OWN = as_row(line("Own Name", "1 Home Rd", "", "Austin", "TX", "73301"))


@pytest.fixture
def amazon(monkeypatch):
    def first_visible(page, selectors, timeout=0):
        if selectors is amz.ADD_ADDRESS_LINKS:
            return "add" if page.at == "list" else None
        if selectors is amz.CHANGE_ADDRESS_LINKS:
            return "change" if page.at == "review" else None
        what = page.what(selectors) if page.at == "form" else None
        return Field(page.form, what) if what else None

    def click_optional(page, selectors, timeout=0):
        if selectors is amz.SHOW_MORE_ADDRESSES and page.at == "list" and page.folded:
            page.clicked.append("show more")
            page.book, page.folded = page.book + page.folded, []
            return True
        if first_visible(page, selectors) == "add":
            page.clicked.append("add")
            page.at, page.editing, page.form = "form", None, {}
            return True
        if first_visible(page, selectors) == "change":
            page.clicked.append("change")
            page.at = "list"
            return True
        return False

    def put(page, what, value):
        if what not in page.stubborn:
            page.form[what] = value

    monkeypatch.setattr(amz, "first_visible", first_visible)
    monkeypatch.setattr(amz, "click_optional", click_optional)
    monkeypatch.setattr(amz, "find_required", lambda page, sel: True)
    monkeypatch.setattr(amz, "_value", lambda page, sel: page.form.get(page.what(sel), ""))
    monkeypatch.setattr(amz, "fill_field", lambda page, sel, value, what, required=True: value and put(page, page.what(sel), value))
    monkeypatch.setattr(amz, "type_into", lambda page, loc, value: put(page, loc.what, value))
    monkeypatch.setattr(amz, "choose_state", lambda page, sel, ln: put(page, "state", ln.state_code))
    monkeypatch.setattr(amz, "settle", lambda page, ms=0: None)
    monkeypatch.setattr(amz, "body_text", lambda page: "")
    monkeypatch.setattr(amz, "keep_addresses", lambda: [])
    monkeypatch.setattr(amz, "edit_addresses", lambda: False)
    for name in ("cart_to_checkout", "address_to_review", "recover_checkout_error", "confirm_address_shown", "check_item_count",
                 "pay_with_store_card", "set_country", "guard"):
        monkeypatch.setattr(amz.Amazon, name, lambda self, *a, **k: None)
    monkeypatch.setattr(amz.Amazon, "pick_suggestion", staticmethod(lambda page, text: None))
    monkeypatch.setattr(amz.Amazon, "set_suburb", lambda self, page, ln: put(page, "city", ln.city))
    monkeypatch.setattr(amz.Amazon, "save_new_address", lambda self, page: page.save())
    return amz.Amazon(AMAZON)


def test_amazon_adds_one_address_and_then_types_over_it(amazon):
    page = AmazonPage([OWN])
    amazon.fill_shipping(page, OLD)                      # the first order of this account
    assert page.clicked == ["add"] and page.book == [OWN, as_row(OLD)]
    for buyer in (line(), line("Third Buyer", "5 Oak Dr", "Unit 2", "Miami", "FL", "33101")):
        page.at, page.clicked = "list", []
        amazon.fill_shipping(page, buyer)
        assert len(page.book) == 2 and page.book == [OWN, as_row(buyer)]   # nothing of the earlier customer is left
        assert page.clicked[0].startswith("edit ") and len(page.clicked) == 1
    assert [r["name"] for r in ta.typed(AMAZON)] == ["Third Buyer"]


def test_amazon_opens_the_list_first_when_checkout_shows_a_chosen_address(amazon):
    ta.remember(AMAZON, OLD)
    page = AmazonPage([OWN, as_row(OLD)], at="review")
    amazon.fill_shipping(page, line())
    assert page.clicked == ["change", "edit Old Buyer"] and page.book == [OWN, as_row(line())]


def test_amazon_waits_for_a_slow_list_and_looks_at_the_folded_addresses(amazon):
    ta.remember(AMAZON, OLD)
    page = AmazonPage([OWN], folded=[as_row(OLD)], draws_after=3)
    amazon.fill_shipping(page, line())
    assert page.clicked == ["show more", "edit Old Buyer"] and page.book == [OWN, as_row(line())]


def test_amazon_never_edits_an_address_it_did_not_type(amazon):
    ta.remember(AMAZON, OLD)                              # typed once, deleted by the owner since
    page = AmazonPage([OWN])
    amazon.fill_shipping(page, line())
    assert page.clicked == ["add"] and page.book == [OWN, as_row(line())]
    assert [r["name"] for r in ta.typed(AMAZON)] == ["New Buyer", "Old Buyer"]


def test_amazon_edit_that_does_not_open_adds_an_address(amazon):
    ta.remember(AMAZON, OLD)
    page = AmazonPage([OWN, as_row(OLD)], edit_opens=False)
    amazon.fill_shipping(page, line())
    assert page.clicked == ["edit Old Buyer", "add"] and page.book == [OWN, as_row(OLD), as_row(line())]
    assert [r["name"] for r in ta.typed(AMAZON)] == ["New Buyer", "Old Buyer"]


@pytest.mark.parametrize("field", ["state", "address 1", "postcode"])
def test_amazon_does_not_save_what_is_left_of_the_earlier_customer(amazon, field):
    ta.remember(AMAZON, OLD)
    page = AmazonPage([OWN, as_row(OLD)], stubborn=[field])
    with pytest.raises(VendorError, match=f"still shows the earlier customer's {field}; not saved, not ordered"):
        amazon.fill_shipping(page, line())
    assert page.book == [OWN, as_row(OLD)] and [r["name"] for r in ta.typed(AMAZON)] == ["Old Buyer"]


def test_amazon_au_stays_as_it_is(amazon, typed_addresses_file):
    account = Account("a", "amazon_au", "au", "Default")
    ta.remember(account, OLD)
    typed = typed_addresses_file.read_text()
    page = AmazonPage([OWN, as_row(OLD)])
    AmazonAU(account).fill_shipping(page, line())
    assert page.clicked == ["add"] and typed_addresses_file.read_text() == typed


# ---------------------------------------------------------------- eBay US

class EbayPage:
    """Ship to: closed, list or form. ``save``: the name of the edit form's button."""
    url = "https://pay.ebay.com/rxo"
    NAMES = {id(ebay_au.FIRST_NAME): "first name", id(ebay_au.LAST_NAME): "last name", id(ebay_au.STREET_1): "street address",
             id(ebay_au.STREET_2): "street address 2", id(ebay_au.SUBURB): "city", id(ebay_au.STATE): "state",
             id(ebay_au.POSTCODE): "postcode", id(ebay_au.PHONE): "phone"}

    def __init__(self, book, save="Save", form=None, stubborn=(), phones=True):
        self.book, self.save_name, self.wrong_form, self.stubborn = list(book), save, form, set(stubborn)
        self.phones = phones    # the list shows the phone of each address
        self.at, self.form, self.editing, self.mark, self.clicked = "closed", {}, None, None, []

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, js, arg=None):
        if js == ebay_us._MARK_IN_SEND_TO_JS:
            self.mark = arg[0] if self.at == {"Change": "closed", "Add a new address": "list"}[arg[0]] else None
            return self.mark is not None
        if js == ebay_us._MARK_EDIT_JS and self.at == "list":
            rows, kept, anyone = arg
            book = [(n, a, a["postcode"][:5], a.get("phone", "") if self.phones else "") for n, a in enumerate(self.book)
                    if a.get("primary") != "Primary address"]
            for i, words in enumerate(rows):
                for n, a, zip_code, _ in book:
                    shown = f" {base._norm(' '.join(a.values()))} "
                    if all(f" {w} " in shown for w in words):
                        return self.found("typed", n, i, zip_code)
            free = [b for b in book if not any(base._norm(k) in base._norm(" ".join(b[1].values())) for k in kept)]
            for how, fits in (("zip", lambda z, p: p == z), ("any", lambda z, p: anyone), ("look", lambda z, p: not p)):
                for n, _, zip_code, phone in free:
                    if fits(zip_code, phone):
                        return self.found(how, n, -1, zip_code)
            return {"how": "", "row": -1, "zip": "", "seen": len(book)}
        if js == ebay_us._MARK_SAVE_JS:
            self.mark = self.save_name if self.at == "form" and self.save_name.startswith("Save") else None
            return self.mark or ""
        return "" if js == ebay_au._UNTICK_PRIMARY_JS else None

    def found(self, how, n, row, zip_code):
        self.mark = n
        return {"how": how, "row": row, "zip": zip_code, "seen": len(self.book)}

    def locator(self, sel):
        assert sel == "[data-orderbot-click]"
        return SimpleNamespace(first=self.mark)

    def click(self, what):
        self.clicked.append(what if isinstance(what, str) else "Edit " + self.book[what]["last name"])
        if what == "Change":
            self.at = "list"
        elif what == "Add a new address":
            self.at, self.editing, self.form = "form", None, {}
        elif isinstance(what, int):
            self.at, self.editing, self.form = "form", what, dict(self.wrong_form or self.book[what])
        elif what == "Cancel":
            self.at, self.form = "closed", {}
        else:   # Add or Save
            if self.editing is None:
                self.book.append(dict(self.form))
            else:
                self.book[self.editing] = dict(self.form)
            self.at = "closed"


class Box(Field):
    def input_value(self, timeout=0):
        return self.form.get(self.what, "")


def ebay_row(ln, phone=None):
    first, last = ln.ship_name.split()
    row = {"first name": first, "last name": last, "street address": ln.address1, "city": ln.city, "state": ln.state_code,
           "postcode": ln.postcode, "phone": ln.postcode[:5] if phone is None else phone}   # the bot's: the ZIP code
    return {**row, "street address 2": ln.address2} if ln.address2 else row


EBAY_OWN = ebay_row(line("Own Name", "1 Home Rd", "", "Austin", "TX", "73301"), phone="5125550100")


@pytest.fixture
def ebay(monkeypatch):
    def first_visible(page, selectors, timeout=0):
        if page.at != "form":
            return None
        what = page.NAMES.get(id(selectors))
        if what:
            return Box(page.form, what)
        if selectors == ["[data-orderbot-click]"]:
            return page.mark
        name = "Add" if page.editing is None else page.save_name
        return name if any(f"('{name}')" in s for s in selectors) else None

    def click_optional(page, selectors, timeout=0):
        if page.at == "form" and selectors is ebay_us.CANCEL_ADDRESS:
            page.click("Cancel")
            return True
        return False

    def put(page, what, value):
        if what not in page.stubborn or page.editing is None:
            page.form[what] = value

    for mod in (ebay_au, ebay_us):
        monkeypatch.setattr(mod, "first_visible", first_visible)
        monkeypatch.setattr(mod, "click_optional", click_optional)
        monkeypatch.setattr(mod, "settle", lambda page, ms=0: None)
        monkeypatch.setattr(mod, "click_loc", lambda page, loc: page.click(loc))
        monkeypatch.setattr(mod, "_where", lambda page: "")
    monkeypatch.setattr(ebay_au, "pause", lambda page: None)
    monkeypatch.setattr(ebay_au, "fill_field", lambda page, sel, value, what, required=True: value and put(
        page, page.NAMES[id(sel)], value))
    monkeypatch.setattr(ebay_au, "choose_state", lambda page, sel, ln: put(page, "state", ln.state_code))
    monkeypatch.setattr(ebay_us, "page_buttons", lambda page: "buttons on the page: Keep")
    monkeypatch.setattr(ebay_us, "keep_addresses", lambda: [])
    monkeypatch.setattr(ebay_us, "edit_addresses", lambda: False)
    return ebay_us.EbayUS(EBAY)


def test_ebay_adds_one_address_and_then_types_over_it(ebay):
    page = EbayPage([EBAY_OWN])
    ebay.add_customer_address(page, OLD)
    assert page.clicked == ["Change", "Add a new address", "Add"] and page.book == [EBAY_OWN, ebay_row(OLD)]
    page.clicked = []
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Edit Buyer", "Save"]
    assert len(page.book) == 2 and {k: v for k, v in page.book[1].items() if v} == ebay_row(line())   # no old "Apt 9"
    assert [r["name"] for r in ta.typed(EBAY)] == ["New Buyer"]


@pytest.mark.parametrize("name", ["Save", "Done", "Update", "Save changes", "Add", "Save and continue"])
def test_ebay_knows_the_buttons_of_the_edit_form(ebay, name):
    ta.remember(EBAY, OLD)
    page = EbayPage([EBAY_OWN, ebay_row(OLD)], save=name)
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Edit Buyer", name] and len(page.book) == 2


def test_ebay_edit_form_without_a_known_button_adds_an_address(ebay):
    ta.remember(EBAY, OLD)
    page = EbayPage([EBAY_OWN, ebay_row(OLD)], save="Keep")
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Edit Buyer", "Cancel", "Change", "Add a new address", "Add"]
    assert page.book == [EBAY_OWN, ebay_row(OLD), ebay_row(line())]
    assert [r["name"] for r in ta.typed(EBAY)] == ["New Buyer", "Old Buyer"]


def test_ebay_form_of_another_address_is_left_alone(ebay):
    ta.remember(EBAY, OLD)
    page = EbayPage([EBAY_OWN, ebay_row(OLD)], form=EBAY_OWN)
    ebay.add_customer_address(page, line())
    assert page.book == [EBAY_OWN, ebay_row(OLD), ebay_row(line())] and "Cancel" in page.clicked


@pytest.mark.parametrize("phones", [True, False])
def test_ebay_types_over_an_older_customer_the_bot_did_not_note(ebay, phones):
    book = [EBAY_OWN, ebay_row(OLD), ebay_row(line("Older Buyer", "3 Fir St", "", "Reno", "NV", "89501"))]
    if not phones:
        book = book[1:]                                   # the list shows no phone: the form does
    page = EbayPage(book, phones=phones)
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Edit Buyer", "Save"] and len(page.book) == len(book)
    assert [b["last name"] for b in page.book][-2:] == ["Buyer", "Buyer"] and ebay_row(OLD) not in page.book
    assert [r["name"] for r in ta.typed(EBAY)] == ["New Buyer"]


@pytest.mark.parametrize("phones", [True, False])
def test_ebay_never_edits_an_address_the_bot_did_not_save(ebay, phones):
    primary = {**ebay_row(OLD), "primary": "Primary address"}
    page = EbayPage([primary, EBAY_OWN], phones=phones)
    ebay.add_customer_address(page, line())
    looked = [] if phones else ["Edit Name", "Cancel", "Change"]    # the phone in the form is not the ZIP code
    assert page.clicked == ["Change", *looked, "Add a new address", "Add"]
    assert page.book == [primary, EBAY_OWN, ebay_row(line())]


def test_ebay_with_kept_names_takes_another_address_as_amazon_does(ebay, monkeypatch):
    monkeypatch.setattr(ebay_us, "keep_addresses", lambda: ["Own Name"])
    before_zip = ebay_row(OLD, phone="6025550100")        # saved before the bot typed the ZIP code as phone
    page = EbayPage([EBAY_OWN, before_zip])
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Edit Buyer", "Save"] and page.book[0] == EBAY_OWN and len(page.book) == 2
    page = EbayPage([EBAY_OWN])                           # only the owner's own: never that one
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Add a new address", "Add"] and page.book[0] == EBAY_OWN


def test_ebay_two_customers_with_one_zip_code(ebay):
    page = EbayPage([EBAY_OWN, ebay_row(line("Older Buyer", "3 Fir St", "", "Springfield", "IL", "62704"))])
    ebay.add_customer_address(page, line())
    assert page.clicked == ["Change", "Edit Buyer", "Save"] and page.book[1]["street address"] == "12 Main St"


def test_ebay_does_not_save_what_is_left_of_the_earlier_customer(ebay):
    ta.remember(EBAY, OLD)
    page = EbayPage([EBAY_OWN, ebay_row(OLD)], stubborn=["state"])
    with pytest.raises(VendorError, match="still shows the earlier customer's state; not saved, not ordered"):
        ebay.add_customer_address(page, line())
    assert page.book == [EBAY_OWN, ebay_row(OLD)]


def test_ebay_au_always_adds_as_before(ebay, typed_addresses_file):
    account = Account("e", "ebay_au", "au", "eBay AU")
    ta.remember(account, OLD)
    page = EbayPage([ebay_row(OLD)])
    ebay_au.EbayAU(account).add_customer_address(page, line())
    assert page.clicked == ["Change", "Add a new address", "Add"] and len(page.book) == 2
