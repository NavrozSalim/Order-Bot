"""AU laptop and US laptop: agent.json "regions" goes to the server, and a job of the other country is refused."""
import json

import pytest

from agent import load_config, parse_regions
from tests.test_agent import JOB, Http, Resp, make


def test_parse_regions():
    assert parse_regions(None) == [] and parse_regions([]) == [] and parse_regions("") == []
    assert parse_regions(["us"]) == ["us"]
    assert parse_regions(["USA", "au", "us"]) == ["us", "au"]
    assert parse_regions("us, au") == ["us", "au"]
    with pytest.raises(SystemExit, match="regions"):
        parse_regions(["nz"])


def test_load_config_reads_regions(tmp_path):
    p = tmp_path / "agent.json"
    p.write_text(json.dumps({"server": "https://s/", "token": "t", "regions": ["US"]}), encoding="utf-8")
    cfg = load_config(p)
    assert cfg["regions"] == ["us"] and cfg["server"] == "https://s"


class PollHttp(Http):
    def __init__(self):
        super().__init__()
        self.params = None

    def get(self, url, params=None, **k):
        if url.endswith("/next-job/"):
            self.params = params
            return Resp({"job_id": None})
        return super().get(url, **k)


def test_next_job_sends_regions_only_when_set(tmp_path):
    http = PollHttp()
    agent, _ = make(tmp_path, http)
    agent.next_job()
    assert "regions" not in http.params
    agent.cfg["regions"] = ["us"]
    agent.next_job()
    assert http.params["regions"] == "us" and "purchase" in http.params["kinds"]


def test_us_laptop_refuses_an_au_job_before_anything_opens(tmp_path):
    http = Http()
    agent, procs = make(tmp_path, http)
    agent.cfg["regions"] = ["us"]
    assert agent.run_job(JOB) == 1  # JOB is an AU (kogan) job
    assert procs == []  # the bot never started
    url, data, _ = http.posts[-1]
    assert url == "https://s/c" and data["exit_code"] == 1
    assert "buys US orders only" in data["stdout"] and "Nothing was bought" in data["stdout"]


def test_laptop_runs_a_job_of_its_own_country(tmp_path):
    http = Http()
    agent, procs = make(tmp_path, http)
    agent.cfg["regions"] = ["au"]
    assert agent.run_job(JOB) == 0
    assert len(procs) == 1
