"""Before ordering, the order page must show the customer's postcode, house number and street name."""
import re
from types import SimpleNamespace

import pytest

from core.browser import Account
from vendors import amazon as amz
from vendors import ebay_au, ebay_us
from vendors.base import Vendor, VendorError, address_choices, address_keys


class L:
    def __init__(self, address1, postcode):
        self.address1, self.postcode = address1, postcode


class P:
    def __init__(self, text):
        self.text = text

    def inner_text(self, sel="body"):
        return self.text


def check(text, address1="65 Somerset Grove", postcode="5114"):
    Vendor(Account("a", "amazon_au", "au", "Default")).confirm_address_shown(P(text), L(address1, postcode))


@pytest.mark.parametrize("shown", [
    "Delivering to Ange N\n65 Somerset Grove, CRAIGMORE, SA, 5114, Australia",
    "Delivering to Ange N 65 SOMERSET GR, CRAIGMORE SA 5114",
    "Ange N\n65 Somerset Grv\nCraigmore, South Australia 5114",
    "ANGE N, 65 somerset grove, craigmore, sa 5114",
])
def test_same_address_written_differently_passes(shown):
    check(shown)


@pytest.mark.parametrize("shown,missing", [
    ("Delivering to Navroz, 1 Home Road, PARRAMATTA NSW 2150", "postcode"),
    ("Delivering to Ange N, 165 Somerset Grove, CRAIGMORE SA 5114", "house number"),
    ("Delivering to Ange N, 65 Main Road, CRAIGMORE SA 5114", "street name"),
])
def test_other_address_is_not_ordered(shown, missing):
    with pytest.raises(VendorError, match=missing):
        check(shown)


def test_keys_for_units_and_slashes():
    assert address_keys(L("3/12 Foo Street", "2000")) == [("postcode", "2000"), ("house number", "12"), ("street name", "FOO")]
    assert address_keys(L("Unit 3, 12A Bar Rd", "3000")) == [("postcode", "3000"), ("house number", "12A"), ("street name", "BAR")]


# ---------------------------------------------------------------- US: the shop writes its own last 4 digits of the ZIP code

BUYER = SimpleNamespace(ship_name="Dana O'Neil", address1="418 E Sample Ave", address2="Apt 12", postcode="06400-1111", country="US")
MOVED = "PAY IN USD Delivering to Dana O'Neil 418 E SAMPLE AVE, APT 12, SPRINGFIELD, CT, 06400-2222, United States"
NEIGHBOUR = MOVED.replace("Dana O'Neil", "Kim Lee").replace("APT 12", "APT 7")


def confirm(text, line=BUYER):
    Vendor(Account("a", "amazon", "us", "Default")).confirm_address_shown(P(text), line)


@pytest.mark.parametrize("shown", [MOVED, MOVED.replace("06400-2222", "06400"), MOVED.replace("06400-2222", "06400-1111"),
                                   NEIGHBOUR.replace("06400-2222", "06400-1111")])    # all 9 digits: as before
def test_another_ending_of_the_zip_code_is_the_same_address(shown):
    confirm(shown)


@pytest.mark.parametrize("shown", [NEIGHBOUR, MOVED.replace("06400-2222", "06401-1111"), MOVED.replace("418", "420"),
                                   MOVED.replace("SAMPLE", "OTHER"), MOVED.replace("06400-2222", "")])
def test_a_neighbour_or_another_place_is_not_ordered(shown):
    with pytest.raises(VendorError, match="address not confirmed"):
        confirm(shown)


def test_only_a_zip_code_with_nine_digits_has_a_second_way():
    assert address_choices(BUYER) == [address_keys(BUYER), [
        ("name", "DANA O NEIL"), ("postcode", "06400"), ("house number", "418"), ("street name", "SAMPLE")]]
    for line in (L("65 Somerset Grove", "5114"), L("418 E Sample Ave", "06400"), L("418 E Sample Ave", "06400-1111")):
        assert address_choices(line) == [address_keys(line)]        # AU, 5 digits, no name


class Book:
    """A shop's list of saved addresses. It answers as the bot's own search in the page does."""

    def __init__(self, *rows):
        self.rows, self.picked = rows, None

    def evaluate(self, js, keys):
        norm = lambda t: " " + re.sub(r"[^A-Z0-9]+", " ", t.upper()) + " "  # noqa: E731
        self.picked = next((r for r in self.rows if all(f" {k.upper()} " in norm(r) for k in keys)), None)
        return bool(self.picked) if js == amz._SELECT_ADDRESS_JS else "select" if self.picked else "list"


def test_the_customers_own_address_is_ticked_in_the_list(monkeypatch):
    monkeypatch.setattr(amz, "settle", lambda *a: None)
    book = Book(NEIGHBOUR, MOVED)
    assert amz.Amazon.select_customer_address(book, BUYER) and book.picked == MOVED
    assert not amz.Amazon.select_customer_address(Book(NEIGHBOUR), BUYER)


def test_ebay_us_chooses_and_accepts_it_too(monkeypatch):
    shop = ebay_us.EbayUS(Account("a", "ebay", "us", "Default"))
    shown = {"text": "Ship to Select a shipping address"}
    monkeypatch.setattr(shop, "send_to_text", lambda page: shown["text"])
    monkeypatch.setattr(shop, "keep_provided_address", lambda page: False)
    monkeypatch.setattr(ebay_au, "settle", lambda *a: None)
    book = Book(NEIGHBOUR, MOVED)
    book.locator = lambda sel: SimpleNamespace(first="link")
    monkeypatch.setattr(ebay_au, "click_loc", lambda page, loc: shown.update(text=f"Ship to {book.picked}"))
    assert shop.wait_for_customer_send_to(book, BUYER) and book.picked == MOVED
    shown["text"] = f"Ship to {NEIGHBOUR}"
    assert not shop.send_to_is_customer(book, BUYER)
