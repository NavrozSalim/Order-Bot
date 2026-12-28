"""The bot notes the addresses it typed in work/: a test never writes there, and never sees what another one typed."""
import pytest

from vendors import typed_addresses


@pytest.fixture(autouse=True)
def typed_addresses_file(tmp_path, monkeypatch):
    path = tmp_path / "typed" / "bot-addresses.json"
    monkeypatch.setattr(typed_addresses, "_file", lambda: path)
    return path
