"""One purchase account, a different saved card per store: agent.json "store_cards" {"WMS": "5460", ...}."""
import json

import pytest

import core.browser
from agent import build_command
from core.pipeline import parse_args
from vendors import amazon, base
from vendors.base import Vendor, card_for_store, card_shown
from core.browser import Account


def agent_json(tmp_path, monkeypatch, data):
    (tmp_path / "agent.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(core.browser, "ROOT", tmp_path)


def test_each_store_gets_its_own_card(tmp_path, monkeypatch):
    agent_json(tmp_path, monkeypatch, {"store_cards": {"WMS": "5460", "ZAK": "6321", "INHA": " 4002 "}})
    assert [card_for_store(s) for s in ("WMS", "ZAK", "INHA")] == ["5460", "6321", "4002"]
    assert card_for_store(" wms ") == "5460"            # case and spaces do not matter
    assert card_for_store("Other store") == "" and card_for_store("") == ""


def test_no_setting_or_bad_digits_means_no_card(tmp_path, monkeypatch):
    agent_json(tmp_path, monkeypatch, {"regions": ["us"]})
    assert card_for_store("WMS") == ""
    agent_json(tmp_path, monkeypatch, {"store_cards": {"WMS": "54"}})
    assert card_for_store("WMS") == ""


def test_vendor_reads_the_card_of_its_store(tmp_path, monkeypatch):
    agent_json(tmp_path, monkeypatch, {"store_cards": {"ZAK": "6321"}})
    v = Vendor(Account("a", "amazon", "us", "Default"))
    assert v.store_card() == ""
    v.store_name = "ZAK"
    assert v.store_card() == "6321"


def test_card_shown_in_the_ways_shops_write_it():
    for text in ("Visa ending in 5460", "Paying with Visa ••••5460", "Mastercard 5460", "xxxx-5460", "card ending with 5460"):
        assert card_shown(text, "5460"), text
    assert not card_shown("Visa ending in 6321", "5460")
    assert not card_shown("Visa ending in 54601", "5460")
    assert not card_shown("Order total $54.60, 5460 points", "5460")


def test_agent_passes_the_store_name_to_the_bot(tmp_path):
    job = {"region": "us", "marketplace": "reverb", "account": "us-amazon", "place": True, "store_name": "WMS"}
    cmd = build_command(job, "py", tmp_path)
    assert cmd[cmd.index("--store-name") + 1] == "WMS"
    assert "--store-name" not in build_command({**job, "store_name": ""}, "py", tmp_path)


def test_bot_takes_the_store_name():
    args = parse_args("us", ["--marketplace", "reverb", "--orders", "o.xlsx", "--mapping", "m.xlsx",
                             "--account", "us-amazon", "--store-name", "ZAK"])
    assert args.store_name == "ZAK"


# ---------------------------------------------------------------- Amazon: change the card on the review page
# A made-up checkout with a clock: Amazon opens the list of saved cards, and draws the new card, some time after a click.

class Spot:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    @property
    def first(self):
        return self

    def count(self):
        return int(self.page.shows(self.sel))

    def wait_for(self, **k):
        assert self.count()

    def click(self, **k):
        self.page.click(self.sel)

    def hover(self, **k):
        pass

    scroll_into_view_if_needed = hover


class Checkout:
    url = "https://www.amazon.com/checkout/p/p-1/spc"

    def __init__(self, cards=("4029", "5460", "4002"), opens_after=6000, dead_clicks=0, draws_after=4000, sticks=True):
        self.cards, self.opens_after, self.dead_clicks, self.draws_after = cards, opens_after, dead_clicks, draws_after
        self.sticks = sticks              # False: "Use this payment method" keeps the old card
        self.now, self.opened_at, self.drawn_at = 0, None, 0
        self.paying, self.ticked, self.old = "4029", "4029", "4029"
        self.mark, self.clicks = None, []

    def list_open(self):
        return self.opened_at is not None and self.now >= self.opened_at

    def shows(self, sel):
        if sel == "[data-orderbot-click]":
            return self.mark is not None
        if sel == "#payChangeButtonId":
            return self.opened_at is None
        if sel == amazon.PAYMENT_CONTINUE[0]:
            return self.list_open()
        return sel == "#placeOrder"       # the review page's button stays there, as on the real page

    def click(self, sel):
        self.clicks.append(self.mark if sel == "[data-orderbot-click]" else sel)
        if sel == "#payChangeButtonId":
            if self.dead_clicks:
                self.dead_clicks -= 1
            else:
                self.opened_at = self.now + self.opens_after
        elif sel == "[data-orderbot-click]":
            self.ticked = self.mark
        elif sel == amazon.PAYMENT_CONTINUE[0]:
            self.opened_at, self.drawn_at, self.old = None, self.now + self.draws_after, self.paying
            self.paying = self.ticked if self.sticks else self.paying

    def evaluate(self, js, arg=None):
        if js == base.MARK_CARD_JS:
            self.mark = None
            if not self.list_open() or arg not in self.cards:
                return ""
            if self.ticked == arg:
                return "checked"
            self.mark = arg
            return "marked"
        if js == base._CARD_ROWS_JS:
            return [f"Visa ending in {c} We Sol" for c in self.cards] if self.list_open() else []
        return None

    def inner_text(self, sel="body"):
        card = self.paying if self.now >= self.drawn_at else self.old
        text = f"Delivering to Ann Lee Change Paying with Visa {card} Select a payment plan Change"
        return text + (" Payment method " + " ".join(f"Visa ending in {c}" for c in self.cards) if self.list_open() else "")

    def locator(self, sel):
        return Spot(self, sel)

    def wait_for_timeout(self, ms):
        self.now += ms

    def wait_for_load_state(self, *a, **k):
        pass


def change_card(monkeypatch, page, digits="4002"):
    monkeypatch.setattr(base, "card_for_store", lambda name: digits)
    v = amazon.Amazon(Account("a", "amazon", "us", "Default"))
    v.store_name = "INHA"
    v.guard = lambda page: None
    v.pay_with_store_card(page, None)
    return v


def test_card_list_that_opens_late_is_waited_for(monkeypatch):
    """Order 27103868: Amazon had not drawn the saved cards yet when the bot looked for the store's card."""
    for opens_after in (0, 6000, 25000):
        page = Checkout(opens_after=opens_after)
        assert change_card(monkeypatch, page).paid_with == "Card-4002"   # for the web app's Excel export
        assert page.paying == "4002"
        assert page.clicks.count("4002") == 1 and "#placeOrder" not in page.clicks


def test_change_is_clicked_again_when_nothing_opened(monkeypatch):
    page = Checkout(dead_clicks=2)
    change_card(monkeypatch, page)
    assert page.clicks == ["#payChangeButtonId"] * 3 + ["4002", amazon.PAYMENT_CONTINUE[0]] and page.paying == "4002"


def test_the_card_that_was_already_chosen_is_noted_too(monkeypatch):
    page = Checkout()
    assert change_card(monkeypatch, page, digits="4029").paid_with == "Card-4029" and page.clicks == []


def test_without_a_card_of_the_store_the_one_amazon_shows_is_noted(monkeypatch):
    page = Checkout()
    assert change_card(monkeypatch, page, digits="").paid_with == "Card-4029" and page.clicks == []
    page.click("#payChangeButtonId")
    page.now += 60000
    assert change_card(monkeypatch, page, digits="").paid_with == ""    # several cards are on the page: not sure
    for text, card in (("Paying with Visa •••• 5460", "Card-5460"), ("Mastercard ending in 6321", "Card-6321"),
                       ("Paying with your gift card balance, order total 5460", ""), ("", "")):
        assert base.shown_card(text) == card, text


def test_a_card_that_is_not_saved_names_the_cards_that_are(monkeypatch):
    page = Checkout(cards=("4029", "5460"))
    with pytest.raises(base.VendorError, match=r"ending in 4002 is not on the payment page \(saved cards on the page: 4029, 5460\); nothing paid"):
        change_card(monkeypatch, page)
    assert page.now < 40000 and "#placeOrder" not in page.clicks


def test_a_list_that_never_opens_ends_with_a_clear_message(monkeypatch):
    page = Checkout(dead_clicks=99)
    with pytest.raises(base.VendorError, match=r"\(no saved cards were shown\); nothing paid"):
        change_card(monkeypatch, page)
    assert page.now < 150000


def test_nothing_is_ordered_until_the_review_page_shows_the_stores_card(monkeypatch):
    page = Checkout(draws_after=20000)
    change_card(monkeypatch, page)
    assert page.now >= page.drawn_at     # the new card was drawn: the old one was not taken for it
    page = Checkout(sticks=False)        # Amazon keeps the old card
    with pytest.raises(base.VendorError, match="4002 but the review page shows .*4029.*not ordered"):
        change_card(monkeypatch, page)


def test_an_open_list_is_not_taken_for_the_card_that_pays():
    page = Checkout(opens_after=0)
    page.click("#payChangeButtonId")
    v = amazon.Amazon(Account("a", "amazon", "us", "Default"))
    assert card_shown(amazon._payment_text(page), "4002")          # the list names it ...
    assert not v.review_pays_with(page, "4002")                    # ... but 4029 still pays
