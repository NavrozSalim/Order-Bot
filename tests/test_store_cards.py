"""One purchase account, a different saved card per store: agent.json "store_cards" {"WMS": "5460", ...}."""
import json

import core.browser
from agent import build_command
from core.pipeline import parse_args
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
