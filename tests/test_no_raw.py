"""Google's full tools/list responses stay local, and nothing needs them.

The case that matters: an endpoint fails on a given day in a fresh CI checkout. There is
no data/live/raw there, only the committed snapshots, and its methods must not turn into
"missing".
"""
import csv
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_coverage as bc  # noqa: E402
import snapshot  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "live"
METHODS = ["gmail.x.send", "gmail.x.trash", "gmail.x.labels", "gmail.x.gone", "gmail.x.nothing"]
# trash: no `endpoints:`, so its status rests on the live list alone.
# gone: reviewed as covered, but Google lists no such tool any more.
MAPPING = """
gmail.x.send: {status: covered, tools: [{tool: send_message, endpoints: [v1]}], source: s}
gmail.x.trash: {status: covered, tools: [{tool: trash_message}], source: s}
gmail.x.labels: {status: covered, tools: [{tool: list_labels, endpoints: [v1, v1self]}], source: s}
gmail.x.gone: {status: covered, tools: [{tool: old_tool, endpoints: [v1, v1self]}], source: s}
gmail.x.nothing: {status: missing}
"""
TOOL_KEYS = {"name", "title", "annotations", "input_properties", "required",
             "description_sha256", "schema_sha256", "output_schema_sha256"}


def run_day(data, day, fetch=None):
    snapshot.run(fetch=fetch or snapshot.replay_fetcher(FIXTURES), data_dir=data, sleep=lambda s: None,
                 now=datetime(2026, 12, day, 6, tzinfo=timezone.utc))


def failing_on(url_end):
    """The fixtures, except that URLs ending like this answer HTTP 503."""
    replay = snapshot.replay_fetcher(FIXTURES)

    def fetch(url, payload):
        return snapshot.Response(503, "", b"") if url.endswith(url_end) else replay(url, payload)
    return fetch


def fresh_checkout(data, dest):
    """What the next CI run gets: the committed data, without the ignored raw folder."""
    shutil.copytree(data, dest, ignore=shutil.ignore_patterns("raw"))
    return dest


@pytest.fixture
def coverage(tmp_path):
    """coverage(data) -> (statuses per method, tools, gmail warning types)"""
    disc, mapping = tmp_path / "discovery", tmp_path / "mapping"
    disc.mkdir()
    mapping.mkdir()
    for info in filter(None, bc.PRODUCTS.values()):
        ids = METHODS if info[0] == "gmail" else []
        (disc / f"{info[0]}.json").write_text(json.dumps({"methods": [
            {"id": i, "http_method": "GET", "path": "p", "summary": "s"} for i in ids]}))
    (mapping / "_meta.yaml").write_text("{}")
    (mapping / "gmail.yaml").write_text(MAPPING)

    def build(data):
        cov, warnings = bc.build(str(disc), bc.load_live(str(data / "live")), str(mapping), set(), "now")
        return ({m["method_id"]: (m["status_v1"], m["status_v1self"]) for m in cov["methods"]}, cov["tools"],
                {w["type"] for w in warnings["warnings"] if w["product"] == "gmail"})
    return build


@pytest.mark.parametrize("endpoint", ["v1", "v1self"])
def test_failed_endpoint_in_a_fresh_checkout_keeps_its_statuses(tmp_path, coverage, endpoint):
    checkout = tmp_path / "day22"
    run_day(checkout, 22)
    statuses, tools, warnings = coverage(checkout)
    assert statuses == {"gmail.x.send": ("covered", "missing"), "gmail.x.trash": ("covered", "covered"),
                        "gmail.x.labels": ("covered", "covered"), "gmail.x.gone": ("missing", "missing"),
                        "gmail.x.nothing": ("missing", "missing")}
    assert "live_data_unavailable" not in warnings

    for day in (23, 24):                                 # two bad days in a row, each from a new checkout
        checkout = fresh_checkout(checkout, tmp_path / f"day{day}")
        run_day(checkout, day, failing_on(f"gmailmcp.googleapis.com/mcp/{endpoint}"))
        assert not (checkout / f"live/raw/gmail.{endpoint}.json").exists()
        index = json.loads((checkout / "live/index.json").read_text())
        assert [e["status"] for e in index["endpoints"]
                if (e["product"], e["endpoint"]) == ("gmail", endpoint)] == ["error"]
        assert coverage(checkout) == (statuses, tools, warnings | {"live_data_unavailable"})
    with (checkout / "changes.csv").open() as fh:
        assert {r["change"] for r in csv.DictReader(fh)} == {"baseline"}


def test_real_removal_is_still_seen_without_raw_files(tmp_path, coverage):
    """The other side: a tool that is really gone does become missing, and is logged."""
    run_day(tmp_path / "day22", 22)
    checkout = fresh_checkout(tmp_path / "day22", tmp_path / "day23")
    replay = snapshot.replay_fetcher(FIXTURES)

    def fetch(url, payload):
        resp = replay(url, payload)
        if "gmailmcp" in url:
            msg = json.loads(resp.body)
            msg["result"]["tools"] = [t for t in msg["result"]["tools"] if t["name"] != "trash_message"]
            resp.body = json.dumps(msg).encode()
        return resp
    run_day(checkout, 23, fetch)
    statuses, _, warnings = coverage(checkout)
    assert statuses["gmail.x.trash"] == ("missing", "missing") and "tool_gone" in warnings
    with (checkout / "changes.csv").open() as fh:
        assert [(r["endpoint"], r["change"], r["tool"]) for r in csv.DictReader(fh) if r["change"] != "baseline"] == [
            ("v1", "tool_removed", "trash_message"), ("v1self", "tool_removed", "trash_message")]


def test_build_ignores_raw_files_that_are_there(tmp_path, coverage):
    run_day(tmp_path / "data", 22)
    before = coverage(tmp_path / "data")
    for f in (tmp_path / "data/live/raw").iterdir():
        f.write_text('{"tools": []}')
    assert coverage(tmp_path / "data") == before


def test_committed_snapshots_hold_interface_facts_only():
    for path in (ROOT / "data" / "live").glob("*.json"):
        if path.name != "index.json":
            for tool in json.loads(path.read_text())["tools"]:
                assert set(tool) <= TOOL_KEYS, f"{path.name}: {tool['name']}"


@pytest.mark.skipif(not (ROOT / ".git").exists() or not shutil.which("git"), reason="not a git checkout")
def test_raw_folder_is_ignored_and_not_tracked():
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    assert git("ls-files", "data/live/raw").stdout == ""
    assert git("check-ignore", "data/live/raw/gmail.v1.json").returncode == 0
