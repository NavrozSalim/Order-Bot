"""One-click fetch laptop: settings, the copy of the Chrome profile, the sign-in step and the self-update."""
import io
import json
import zipfile

import pytest

import laptop_setup
import laptop_update
from core import reverb_portal as rp
from tests.test_reverb_fetch import Page, Session

ENV = {"SPH_SERVER": "https://app.example/", "SPH_TOKEN": "tok", "SPH_ACCOUNT": "WMS"}


def cfg(root):
    return json.loads((root / "agent.json").read_text())


@pytest.fixture
def chrome(tmp_path):
    """A normal Chrome folder with two profiles."""
    src = tmp_path / "User Data"
    for name in ("Default", "Profile 4"):
        (src / name).mkdir(parents=True)
        (src / name / "Cookies").write_text(name)
    (src / "Local State").write_text(json.dumps({"os_crypt": {"k": 1}, "profile": {"info_cache": {
        "Default": {"name": "Me"}, "Profile 4": {"name": "WMS Reverb", "user_name": "shop@example.com"}}}}))
    return src


def test_settings_of_a_fetch_laptop(tmp_path):
    laptop_setup.configure(tmp_path, ENV)
    assert cfg(tmp_path) == {
        "server": "https://app.example", "token": "tok", "account": "WMS", "fetch_only": True, "auto_update": True,
        "regions": ["us"], "vpn_account": "", "poll_seconds": 5, "human_wait_minutes": 15}
    with pytest.raises(SystemExit):
        laptop_setup.configure(tmp_path, {})


def test_profiles_are_listed_by_name_and_copied_once(tmp_path, chrome):
    laptop_setup.configure(tmp_path, ENV)
    assert laptop_setup.chrome_profiles(chrome) == [
        {"folder": "Default", "name": "Me", "email": ""},
        {"folder": "Profile 4", "name": "WMS Reverb", "email": "shop@example.com"}]
    assert laptop_setup.use_profile("Profile 4", tmp_path, chrome, lambda: True) == 3  # Chrome is open: nothing copied
    assert "chrome_profile" not in cfg(tmp_path)
    assert laptop_setup.use_profile("Profile 4", tmp_path, chrome, lambda: False) == 0
    copy = tmp_path / "chrome-profiles" / "Profile 4" / "Default" / "Cookies"
    assert copy.read_text() == "Profile 4" and (cfg(tmp_path)["chrome_profile_name"]) == "WMS Reverb"
    copy.write_text("signed in by the bot")  # setup run again keeps the bot's own sign-in, also with Chrome open
    assert laptop_setup.use_profile("Profile 4", tmp_path, chrome, lambda: True) == 0
    assert copy.read_text() == "signed in by the bot"
    assert (chrome / "Profile 4" / "Cookies").read_text() == "Profile 4"
    with pytest.raises(SystemExit):
        laptop_setup.use_profile("Profile 9", tmp_path, chrome, lambda: False)


def test_new_empty_profile_and_forgotten_shop(tmp_path, chrome):
    laptop_setup.configure(tmp_path, ENV)
    laptop_setup.use_profile("Profile 4", tmp_path, chrome, lambda: False)
    rp.save_shop("wms-music", tmp_path)
    laptop_setup.use_profile("Profile 4", tmp_path, chrome, lambda: False)
    laptop_setup.configure(tmp_path, ENV)
    assert rp.saved_shop(tmp_path) == "wms-music" and cfg(tmp_path)["chrome_profile"] == "Profile 4"
    laptop_setup.use_profile("NEW", tmp_path, chrome, lambda: True)
    assert rp.saved_shop(tmp_path) == "" and cfg(tmp_path)["chrome_profile"] == "Fetch"
    laptop_setup.configure(tmp_path, {**ENV, "SPH_ACCOUNT": "ZAK"})  # the laptop goes to another account
    assert "chrome_profile" not in cfg(tmp_path)


def sign_in(tmp_path, page, said):
    laptop_setup.configure(tmp_path, ENV)
    laptop_setup.use_profile("NEW", tmp_path)
    return laptop_setup.sign_in(tmp_path, lambda a: Session(page), said.append, minutes=1)


def test_sign_in_step(tmp_path):
    said = []
    assert sign_in(tmp_path, Page(), said) == 0
    assert rp.saved_shop(tmp_path) == "wms-music" and "Signed in to Reverb as the shop wms-music" in said[-1]
    assert sign_in(tmp_path, Page(shop="zak-audio"), said) == 1  # the desktop sign-in shortcut with another shop
    assert rp.saved_shop(tmp_path) == "wms-music"
    assert sign_in(tmp_path, Page(states=["signed out"]), said) == 1
    assert "not signed in within 1 minutes" in said[-1]


# ---------------------------------------------------------------- self-update

def package(**extra):
    files = {"agent.py": "print('new')\n", "version.txt": "b" * 40, "requirements.txt": "requests\n", **extra}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


class Http:
    def __init__(self, data):
        self.data = data

    def get(self, url, headers, timeout):
        assert headers == {"Authorization": "Bearer tok"} and url.startswith("https://app.example/api/v1/ingest/")
        version = url.endswith("/version/")

        class R:
            content = self.data
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: {"version": "b" * 40} if version else {})
        return R()


@pytest.fixture
def installed(tmp_path):
    laptop_setup.configure(tmp_path, ENV)
    for name, text in {"agent.py": "old", "version.txt": "a" * 40, "requirements.txt": "requests\n"}.items():
        (tmp_path / name).write_text(text)
    return tmp_path


def update(root, data):
    runs, said = [], []
    assert laptop_update.main(root, Http(data), lambda cmd, **k: runs.append(cmd), said.append) == 0
    return runs, said[-1]


def test_update_replaces_the_bot_and_keeps_the_laptops_files(installed):
    before = cfg(installed)
    runs, said = update(installed, package(**{"core/x.py": "a = 1\n", "agent.json": "{}", "logs/a.log": "x"}))
    assert (installed / "agent.py").read_bytes() == b"print('new')\n" and (installed / "core" / "x.py").exists()
    assert cfg(installed) == before and not (installed / "logs").exists()
    assert runs == [] and "Updated to version bbbbbbb" in said  # same libraries: nothing installed
    assert "up to date" in update(installed, b"")[1]


def test_new_libraries_are_installed_first(installed):
    runs, _ = update(installed, package(**{"requirements.txt": "requests\nnewlib\n"}))
    assert runs[0][1:4] == ["-m", "pip", "install"]
    assert (installed / "requirements.txt").read_text().split() == ["requests", "newlib"]


@pytest.mark.parametrize("data", [
    b"not a zip", package(**{"agent.py": "def broken(:\n"}), package(**{"../evil.py": "x = 1\n"}),
])
def test_a_bad_package_changes_nothing(installed, data):
    _, said = update(installed, data)
    assert "No update this time" in said and (installed / "agent.py").read_text() == "old"
    assert laptop_update.current_version(installed) == "a" * 40


def test_failed_library_install_keeps_the_old_bot(installed):
    def fails(cmd, **k):
        raise OSError("no internet")
    laptop_update.main(installed, Http(package(**{"requirements.txt": "newlib\n"})), fails, lambda s: None)
    assert (installed / "agent.py").read_text() == "old"
    assert (installed / "requirements.txt").read_text() == "requests\n"
