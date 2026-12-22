"""How build_coverage.py combines reviewed judgments with live tool lists (synthetic data)."""
import csv
import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import build_coverage as bc  # noqa: E402

NOW = "2026-12-22T06:00:00Z"
META = """
endpoint_meaning: {v1: "all tools", v1self: "fewer tools", source: "https://example.com"}
v1self_partial_results: {tool_prefixes: ["list_", "search_"], note: "Only items that need no approval."}
"""


class Lab:
    """A tiny repo: tasks has two REST methods, everything else has none."""

    def __init__(self, root, mapping, live, methods=("tasks.a.get", "tasks.a.list"), extra=None):
        self.disc, self.map, self.live = root / "discovery", root / "mapping", root / "live"
        for d in (self.disc, self.map, self.live):
            d.mkdir(parents=True)
        for info in filter(None, bc.PRODUCTS.values()):
            ids = methods if info[0] == "tasks" else ()
            (self.disc / f"{info[0]}.json").write_text(json.dumps({"methods": [
                {"id": i, "http_method": "GET", "path": "p", "summary": "s", "scopes": []} for i in ids]}))
        (self.map / "_meta.yaml").write_text(META)
        (self.map / "tasks.yaml").write_text(mapping)
        for name, text in (extra or {}).items():
            (self.map / f"{name}.yaml").write_text(text)
        for key, tools in live.items():
            (self.live / f"{key}.json").write_text(json.dumps({"status": "ok" if tools else "empty", "tools": [
                {"name": t, "title": t.title(), "annotations": {"readOnlyHint": True}} for t in tools]}))
        self.root = root

    def build(self, removed=()):
        live = bc.load_live(str(self.root / "live"))
        return bc.build(str(self.disc), live, str(self.map), set(removed), NOW)

    def method(self, mid="tasks.a.get", **kw):
        cov, warnings = self.build(**kw)
        return next(m for m in cov["methods"] if m["method_id"] == mid), warnings["warnings"]


GET = 'tasks.a.get: {status: covered, tools: [{tool: get_a, endpoints: [v1, v1self]}], source: s}\n'
LIST = 'tasks.a.list: {status: covered, tools: [{tool: list_a, endpoints: [v1, v1self]}], source: s}\n'
BOTH = {"tasks.v1": ["get_a", "list_a"], "tasks.v1self": ["get_a", "list_a"]}


def types(warnings, product="tasks"):
    return sorted(w["type"] for w in warnings if w["product"] == product)


def test_tool_on_both_endpoints(tmp_path):
    m, warnings = Lab(tmp_path, GET + LIST, BOTH).method()
    assert (m["status"], m["status_v1"], m["status_v1self"]) == ("covered",) * 3
    assert m["tools"] == [{"name": "get_a", "product": "tasks", "endpoints": ["v1", "v1self"]}]
    assert types(warnings) == []


def test_tool_absent_from_v1self_makes_v1self_missing(tmp_path):
    mapping = GET.replace("[v1, v1self]", "[v1]") + LIST
    m, warnings = Lab(tmp_path, mapping, {**BOTH, "tasks.v1self": ["list_a"]}).method()
    assert (m["status"], m["status_v1"], m["status_v1self"]) == ("covered", "covered", "missing")
    assert types(warnings) == []


def test_live_list_wins_over_reviewed_endpoints(tmp_path):
    m, warnings = Lab(tmp_path, GET + LIST, {**BOTH, "tasks.v1self": ["list_a"]}).method()
    assert m["status_v1self"] == "missing"
    assert types(warnings) == ["endpoint_drift"]


def test_disappeared_tool_becomes_missing_with_note_and_warning(tmp_path):
    live = {"tasks.v1": ["list_a"], "tasks.v1self": ["list_a"]}
    m, warnings = Lab(tmp_path, GET + LIST, live).method()
    assert m["status"] == "missing" and m["tools"] == []
    assert "no longer lists get_a" in m["note"]
    assert "tool_gone" in types(warnings)


def test_list_tools_are_capped_at_partial_on_v1self(tmp_path):
    m, _ = Lab(tmp_path, GET + LIST, BOTH).method("tasks.a.list")
    assert (m["status"], m["status_v1"], m["status_v1self"]) == ("covered", "covered", "partial")
    assert m["note_v1self"] == "Only items that need no approval."


def test_tool_that_needs_the_approval_form_is_partial_on_v1self(tmp_path):
    mapping = GET.replace("}], source", ", status_v1self: partial}], note_v1self: needs approval, source") + LIST
    m, _ = Lab(tmp_path, mapping, BOTH).method()
    assert (m["status"], m["status_v1"], m["status_v1self"]) == ("covered", "covered", "partial")
    assert m["note_v1self"] == "needs approval"


def test_weaker_tool_gives_weaker_status_on_its_endpoint(tmp_path):
    mapping = ('tasks.a.get: {status: covered, source: s, tools: [{tool: get_a, endpoints: [v1]}, '
               '{tool: other, endpoints: [v1, v1self], status: partial}]}\n' + LIST)
    m, _ = Lab(tmp_path, mapping, {"tasks.v1": ["get_a", "other", "list_a"],
                                   "tasks.v1self": ["other", "list_a"]}).method()
    assert (m["status_v1"], m["status_v1self"]) == ("covered", "partial")


def test_tool_of_another_product(tmp_path):
    mapping = GET.replace("tool: get_a,", "tool: make_file, product: drive,") + LIST
    lab = Lab(tmp_path, mapping, {**BOTH, "drive.v1": ["make_file"], "drive.v1self": ["make_file"]},
              extra={"drive": "{}"})
    m, _ = lab.method()
    assert m["status"] == "covered" and m["tools"][0]["product"] == "drive"
    cov, _ = lab.build()
    tool = next(t for t in cov["tools"] if t["name"] == "make_file")
    assert tool["product"] == "drive" and tool["maps_to"] == ["tasks.a.get"]
    assert "make_file" not in [t["name"] for t in cov["unmapped_tools"]]
    assert "drive:make_file [v1 v1self]" in bc.to_csv(cov)


def test_unmapped_tools_are_listed_and_only_unexplained_ones_warn(tmp_path):
    mapping = GET + LIST + '_unmapped_tools: {odd: "Does something REST has no method for."}\n'
    live = {"tasks.v1": ["get_a", "list_a", "odd", "mystery"], "tasks.v1self": ["get_a", "list_a"]}
    cov, warnings = Lab(tmp_path, mapping, live).build()
    assert {t["name"]: t["explanation"] for t in cov["unmapped_tools"]} == {
        "odd": "Does something REST has no method for.", "mystery": None}
    assert [w["tool"] for w in warnings["warnings"] if w["type"] == "unmapped_tool"] == ["mystery"]


def test_method_without_entry_is_missing_and_warned(tmp_path):
    m, warnings = Lab(tmp_path, GET, BOTH).method("tasks.a.list")
    assert m["status"] == "missing" and "Not reviewed yet" in m["note"]
    assert "method_not_reviewed" in types(warnings)


def test_product_without_mapping_is_reported_not_counted_as_missing(tmp_path):
    cov, warnings = Lab(tmp_path, GET + LIST, BOTH).build()
    gmail = next(p for p in cov["summary"]["products"] if p["product"] == "gmail")
    assert gmail["mapping_reviewed"] is False and gmail["missing"] == 0
    assert types(warnings["warnings"], "gmail") == ["live_data_unavailable", "live_data_unavailable", "mapping_missing"]


@pytest.mark.parametrize("bad", [
    'tasks.a.nope: {status: missing}',                                                    # unknown method
    'tasks.a.get: {status: maybe}',
    'tasks.a.get: {status: covered, source: s}',                                          # no tool
    'tasks.a.get: {status: covered, tools: [{tool: get_a}]}',                             # no source
    'tasks.a.get: {status: partial, tools: [{tool: get_a}], source: s}',                  # no note
    'tasks.a.get: {status: missing, tools: [{tool: get_a}]}',                             # contradiction
    'tasks.a.get: {status: covered, tools: [{tool: get_a, status: partial}], source: s}',
    'tasks.a.get: {status: covered, tools: [{tool: get_a, endpoints: [v2]}], source: s}',
    'tasks.a.get: {status: covered, tools: [{tool: get_a, product: nope}], source: s}',
    'tasks.a.get: {status: covered, tools: [{tool: get_a, status_v1self: partial}], source: s}',    # no reason
    'tasks.a.get: {status: missing, nots: typo}',
    'tasks.a.get: {status: missing}\ntasks.a.get: {status: missing}',                     # listed twice
    '_unmapped_tools: {odd: ""}',
    '- a list',
    'tasks.a.get: {status: missing',                                                      # broken YAML
])
def test_malformed_mapping_fails_the_build(tmp_path, bad):
    with pytest.raises(bc.MappingError):
        Lab(tmp_path, bad + "\n", BOTH).build()


def test_method_removed_by_google_is_a_warning_not_a_failure(tmp_path):
    lab = Lab(tmp_path, GET + LIST + "tasks.a.old: {status: missing}\n", BOTH)
    _, warnings = lab.method(removed=["tasks.a.old"])
    assert "method_removed" in types(warnings)
    log = tmp_path / "rest-changes.csv"
    log.write_text("date,api,change,method_id\n2026-12-22,tasks,method_removed,tasks.a.old\n"
                   "2026-12-22,tasks,method_removed,tasks.a.back\n2026-12-23,tasks,method_added,tasks.a.back\n")
    assert bc.load_removed_ids(str(log)) == {"tasks.a.old"}


def test_error_fetch_keeps_last_good_tools_and_absent_means_no_tools(tmp_path):
    lab = Lab(tmp_path, GET + LIST, BOTH)
    (tmp_path / "live" / "index.json").write_text(json.dumps({"fetched_at": NOW, "endpoints": [
        {"product": "tasks", "endpoint": "v1", "status": "error"},
        {"product": "tasks", "endpoint": "v1self", "status": "absent"}]}))
    m, warnings = lab.method()
    assert (m["status_v1"], m["status_v1self"]) == ("covered", "missing")
    assert "live_data_unavailable" in types(warnings)
    assert lab.build()[0]["live_fetched_at"] == NOW


def test_endpoint_that_never_answered_is_unknown_not_missing(tmp_path):
    """snapshot.py writes a placeholder with 0 tools for it: that is not "no tools"."""
    lab = Lab(tmp_path, GET + LIST, BOTH)
    (lab.live / "tasks.v1.json").write_text(json.dumps({"status": "error", "tools": []}))
    m, warnings = lab.method()
    assert m["status_v1"] == "covered"            # what the reviewer saw
    assert "live_data_unavailable" in types(warnings)


def run_main(lab, out):
    return bc.main(["--discovery", str(lab.disc), "--live", str(lab.root / "live"), "--mapping", str(lab.map),
                    "--rest-changes", str(lab.root / "none.csv"), "--out", str(out)])


def test_main_writes_agreeing_json_and_csv(tmp_path):
    lab, out = Lab(tmp_path / "lab", GET + LIST, BOTH), tmp_path / "out"
    assert run_main(lab, out) == 0
    cov = json.loads((out / "coverage.json").read_text())
    rows = list(csv.DictReader(io.StringIO((out / "coverage.csv").read_text())))
    assert [(r["method_id"], r["status_v1"], r["status_v1self"]) for r in rows] == \
        [(m["method_id"], m["status_v1"], m["status_v1self"]) for m in cov["methods"]]
    tasks = next(p for p in cov["summary"]["products"] if p["product"] == "tasks")
    assert (tasks["covered_v1"], tasks["covered_v1self"], tasks["partial_v1self"]) == (2, 1, 1)
    assert json.loads((out / "coverage-warnings.json").read_text())["schema"] == 1


def test_main_exit_codes_and_no_output_on_failure(tmp_path):
    out = tmp_path / "out"
    assert run_main(Lab(tmp_path / "bad", "tasks.a.get: {status: maybe}\n", BOTH), out) == 1
    assert run_main(Lab(tmp_path / "nolive", GET + LIST, {}), out) == 2
    assert not out.exists()


def test_rest_doc_links():
    assert bc.rest_doc("gmail", "gmail.users.messages.send") == \
        "https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send"
    assert bc.rest_doc("docs", "docs.documents.batchUpdate#insertText").endswith(
        "/v1/documents/request#InsertTextRequest")
