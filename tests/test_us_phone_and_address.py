"""US orders: the ZIP code goes in the phone box; "edit_addresses" in agent.json reuses the last address."""
import json
from types import SimpleNamespace

from core.browser import Account
from vendors import amazon as amz
from vendors.amazon import Amazon
from vendors.amazon_au import AmazonAU
from vendors.ebay import Ebay
from vendors.ebay_au import EbayAU


def line(phone="2035550100", postcode="93103-3005"):
    return SimpleNamespace(phone=phone, postcode=postcode)


def test_amazon_us_and_ebay_us_put_the_zip_code_in_the_phone_box():
    for cls, vendor in ((Amazon, "amazon"), (Ebay, "ebay")):
        v = cls(Account("a", vendor, "us", "Default"))
        assert v.phone_for_form(line()) == "93103"
        assert v.phone_for_form(line(phone="")) == "93103"   # Etsy orders (no phone) get the ZIP too


def test_au_shops_still_use_the_customer_phone():
    for cls, vendor in ((AmazonAU, "amazon_au"), (EbayAU, "ebay_au")):
        v = cls(Account("a", vendor, "au", "Default"))
        assert v.phone_for_form(line(phone="0400111222", postcode="2444")) == "0400111222"
        assert v.phone_for_form(line(phone="", postcode="2444")) == ""


def test_edit_addresses_setting(tmp_path, monkeypatch):
    import core.browser

    monkeypatch.setattr(core.browser, "ROOT", tmp_path)
    assert amz.edit_addresses() is False                        # no agent.json
    for value, want in ((True, True), (False, False), ("yes", True), ("0", False)):
        (tmp_path / "agent.json").write_text(json.dumps({"edit_addresses": value}), encoding="utf-8")
        assert amz.edit_addresses() is want
