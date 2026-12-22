import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import common  # noqa: E402
import snapshot  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "live"
URL = "https://gmailmcp.googleapis.com/mcp/v1"
DAY1 = datetime(2026, 12, 22, 6, 23, tzinfo=timezone.utc)
DAY2 = datetime(2026, 12, 23, 6, 23, tzinfo=timezone.utc)
no_sleep = lambda s: None


def fixture_tools():
    return json.loads((FIXTURES / "tl-gmailmcp-v1.json").read_text())["result"]["tools"]


def reply(result=None, status=200, ctype="application/json", **msg):
    body = {"jsonrpc": "2.0", "id": 1, **msg}
    if result is not None:
        body["result"] = result
    return snapshot.Response(status, ctype, json.dumps(body).encode())


def override(url_part, responses):
    """Replay the fixtures, except for one URL that answers from a list (last one repeats)."""
    replay = snapshot.replay_fetcher(FIXTURES)
    queue = list(responses)

    def fetch(url, payload):
        if url_part in url:
            return queue.pop(0) if len(queue) > 1 else queue[0]
        return replay(url, payload)
    return fetch


def changes(tmp_path):
    with (tmp_path / "changes.csv").open() as fh:
        return list(csv.DictReader(fh))


def non_baseline(tmp_path):
    return [(r["product"], r["endpoint"], r["change"], r["tool"]) for r in changes(tmp_path)
            if r["change"] != "baseline"]


def day1(tmp_path):
    snapshot.run(fetch=snapshot.replay_fetcher(FIXTURES), data_dir=tmp_path, sleep=no_sleep, now=DAY1)


def day2(tmp_path, *responses):
    return snapshot.run(fetch=override("gmailmcp.googleapis.com/mcp/v1", responses),
                        data_dir=tmp_path, sleep=no_sleep, now=DAY2)


# ---- normalising

def test_normalise_real_tool():
    tools = {t["name"]: t for t in common.normalise_result({"tools": fixture_tools()})}
    send = tools["send_message"]
    assert {"to", "subject", "body"} <= set(send["input_properties"])
    assert send["annotations"]["readOnlyHint"] is False
    assert "title" not in send["annotations"] and send["title"]
    assert len(send["schema_sha256"]) == len(send["description_sha256"]) == 64


def test_input_properties_one_level_deep_and_refs():
    schema = {"$defs": {"When": {"type": "object", "properties": {"date": {}, "zone": {"properties": {"x": {}}}}}},
              "properties": {"start": {"$ref": "#/$defs/When"}, "id": {"type": "string"},
                             "opts": {"type": "object", "properties": {"a": {}}}}}
    assert common.input_properties(schema) == ["id", "opts", "opts.a", "start", "start.date", "start.zone"]


def test_schema_hash_ignores_key_order():
    a = {"name": "t", "inputSchema": {"type": "object", "properties": {"a": {}, "b": {}}}}
    b = {"name": "t", "inputSchema": {"properties": {"b": {}, "a": {}}, "type": "object"}}
    assert common.normalise_tool(a)["schema_sha256"] == common.normalise_tool(b)["schema_sha256"]


# ---- reading a response

def test_sse_is_decoded():
    msg = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "x"}]}}, indent=1)
    body = ": ping\nevent: message\n" + "".join(f"data: {line}\n" for line in msg.split("\n")) + "\n"
    resp = snapshot.Response(200, "text/event-stream; charset=utf-8", body.encode())
    got = snapshot.fetch_tools_list(URL, fetch=lambda u, p: resp, sleep=no_sleep)
    assert got["status"] == "ok" and got["result"]["tools"] == [{"name": "x"}]


def test_pagination_is_followed():
    asked = []

    def fetch(url, payload):
        asked.append((payload.get("params") or {}).get("cursor"))
        page = {None: {"tools": [{"name": "a"}], "nextCursor": "2"}, "2": {"tools": [{"name": "b"}]}}[asked[-1]]
        return snapshot.Response(200, "application/json",
                                 json.dumps({"id": payload["id"], "result": page}).encode())
    got = snapshot.fetch_tools_list(URL, fetch=fetch, sleep=no_sleep)
    assert asked == [None, "2"]
    assert got["result"] == {"tools": [{"name": "a"}, {"name": "b"}]}


@pytest.mark.parametrize("resp,status", [
    (reply({"tools": []}), "empty"),
    (snapshot.Response(404, "text/html", b"<html>"), "absent"),
    (snapshot.Response(503, "", b""), "error"),
    (snapshot.Response(403, "", b""), "error"),
    (snapshot.Response(None, "", b"", error="timeout"), "error"),
    (snapshot.Response(200, "text/html", b"<html>"), "error"),
    (reply(error={"code": -32601, "message": "no"}), "error"),
    (reply({"nothing": 1}), "error"),
])
def test_status(resp, status):
    assert snapshot.fetch_tools_list(URL, fetch=lambda u, p: resp, sleep=no_sleep)["status"] == status


def test_one_retry_on_server_error():
    answers = [snapshot.Response(500, "", b""), reply({"tools": [{"name": "a"}]})]
    assert snapshot.fetch_tools_list(URL, fetch=lambda u, p: answers.pop(0), sleep=no_sleep)["status"] == "ok"


# ---- runs and changes

def test_first_run_writes_baseline_and_contract_files(tmp_path):
    day1(tmp_path)
    rows = changes(tmp_path)
    assert list(rows[0]) == common.CHANGE_HEADER
    assert len(rows) == len(common.PRODUCTS) * 2 and {r["change"] for r in rows} == {"baseline"}
    index = json.loads((tmp_path / "live/index.json").read_text())
    status = {(e["product"], e["endpoint"]): (e["status"], e["tool_count"]) for e in index["endpoints"]}
    assert status["gmail", "v1"] == ("ok", 3)
    assert status["keep", "v1"] == ("empty", 0)
    assert status["forms", "v1"] == ("absent", 0)
    raw = json.loads((tmp_path / "live/raw/gmail.v1.json").read_text())
    assert raw["tools"] == fixture_tools()
    assert not (tmp_path / "live/raw/forms.v1.json").exists()


def test_unchanged_second_run_adds_no_rows(tmp_path):
    day1(tmp_path)
    before = (tmp_path / "changes.csv").read_text()
    snapshot.run(fetch=snapshot.replay_fetcher(FIXTURES), data_dir=tmp_path, sleep=no_sleep, now=DAY2)
    assert (tmp_path / "changes.csv").read_text() == before


def test_added_removed_and_changed_tools(tmp_path):
    day1(tmp_path)
    tools = {t["name"]: t for t in fixture_tools()}
    del tools["list_labels"]
    tools["send_message"]["inputSchema"]["properties"]["zzNew"] = {"type": "string"}
    tools["trash_message"]["description"] = "Different."
    tools["trash_message"]["annotations"]["destructiveHint"] = "flipped"
    tools["move_file"] = {"name": "move_file", "inputSchema": {}}
    # "/mcp/v1" also matches v1self, so check the v1 rows only
    day2(tmp_path, reply({"tools": list(tools.values())}))
    got = {(c, t) for p, e, c, t in non_baseline(tmp_path) if (p, e) == ("gmail", "v1")}
    assert got == {("tool_removed", "list_labels"), ("tool_added", "move_file"),
                   ("schema_changed", "send_message"), ("description_changed", "trash_message"),
                   ("annotations_changed", "trash_message")}
    detail = next(r["detail"] for r in changes(tmp_path) if r["change"] == "schema_changed")
    assert "+zzNew" in detail


def test_error_keeps_last_good_snapshot_and_makes_no_rows(tmp_path):
    day1(tmp_path)
    good = (tmp_path / "live/gmail.v1.json").read_text()
    raw = (tmp_path / "live/raw/gmail.v1.json").read_text()
    summary = day2(tmp_path, snapshot.Response(503, "", b""))
    assert summary["errors"] == 2 and non_baseline(tmp_path) == []
    assert (tmp_path / "live/gmail.v1.json").read_text() == good
    assert (tmp_path / "live/raw/gmail.v1.json").read_text() == raw
    entry = next(e for e in json.loads((tmp_path / "live/index.json").read_text())["endpoints"]
                 if (e["product"], e["endpoint"]) == ("gmail", "v1"))
    assert entry["status"] == "error" and entry["tool_count"] == 3
    assert entry["last_good_fetched_at"] == "2026-12-22T06:23:00Z"


def test_blip_is_not_recorded_as_a_removal(tmp_path):
    """First answer lacks tools, the confirming request has them: no change."""
    day1(tmp_path)
    replay = snapshot.replay_fetcher(FIXTURES)
    asked = {}

    def fetch(url, payload):
        asked[url] = asked.get(url, 0) + 1
        if "gmailmcp" in url and asked[url] == 1:
            return snapshot.Response(404, "text/html", b"")
        return replay(url, payload)
    snapshot.run(fetch=fetch, data_dir=tmp_path, sleep=no_sleep, now=DAY2)
    assert non_baseline(tmp_path) == []
    assert asked[URL] == 2 and asked["https://drivemcp.googleapis.com/mcp/v1"] == 1


def test_endpoint_gone_then_back(tmp_path):
    day1(tmp_path)
    day2(tmp_path, snapshot.Response(404, "text/html", b""))
    assert ("gmail", "v1", "endpoint_gone", "") in non_baseline(tmp_path)
    assert not (tmp_path / "live/raw/gmail.v1.json").exists()
    snapshot.run(fetch=snapshot.replay_fetcher(FIXTURES), data_dir=tmp_path, sleep=no_sleep, now=DAY2)
    assert ("gmail", "v1", "endpoint_appeared", "") in non_baseline(tmp_path)


def test_endpoint_first_seen_as_error_gets_its_baseline_later(tmp_path):
    snapshot.run(fetch=override("keepmcp", [snapshot.Response(500, "", b"")]),
                 data_dir=tmp_path, sleep=no_sleep, now=DAY1)
    assert not [r for r in changes(tmp_path) if r["product"] == "keep"]
    snapshot.run(fetch=snapshot.replay_fetcher(FIXTURES), data_dir=tmp_path, sleep=no_sleep, now=DAY2)
    assert [r["change"] for r in changes(tmp_path) if r["product"] == "keep"] == ["baseline"] * 2
