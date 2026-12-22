"""tools/discovery.py, offline: trimming, batchUpdate request types, change log."""
import csv
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import discovery  # noqa: E402

DOC = {
    "version": "v1", "revision": "20261217", "servicePath": "",
    "resources": {"documents": {"methods": {
        "get": {"id": "docs.documents.get", "httpMethod": "GET", "path": "v1/documents/{+id}",
                "flatPath": "v1/documents/{documentsId}", "description": "Gets a document. More text.",
                "scopes": {"b": {}, "a": {}}},
        "batchUpdate": {"id": "docs.documents.batchUpdate", "httpMethod": "POST", "path": "v1/x:batchUpdate",
                        "description": "Applies updates."}}}},
    "schemas": {"Request": {"properties": {"insertText": {"description": "Inserts text."}, "deleteTab": {}}}},
}


def write_cache(cache, doc):
    cache.mkdir(exist_ok=True)
    (cache / "directory.json").write_text(json.dumps({"items": [
        {"name": "docs", "version": "v1", "discoveryRestUrl": "https://docs.example/rest"}]}))
    (cache / "docs.v1.json").write_text(json.dumps(doc))


def run(tmp_path, doc):
    write_cache(tmp_path / "cache", doc)
    return discovery.main(["--apis", "docs", "--cache-dir", str(tmp_path / "cache"), "--offline",
                           "--out", str(tmp_path / "out"), "--rest-changes", str(tmp_path / "rest.csv")])


def test_trim_keeps_methods_and_adds_request_types():
    out = discovery.trim("docs", DOC, "https://docs.example/rest", "2026-12-22T00:00:00Z")
    ids = [m["id"] for m in out["methods"]]
    assert ids == ["docs.documents.batchUpdate", "docs.documents.batchUpdate#deleteTab",
                   "docs.documents.batchUpdate#insertText", "docs.documents.get"]
    get = out["methods"][-1]
    assert (get["path"], get["summary"], get["scopes"]) == ("v1/documents/{documentsId}", "Gets a document.",
                                                           ["a", "b"])


def test_run_twice_changes_nothing_then_logs_added_and_removed(tmp_path):
    assert run(tmp_path, DOC) == 0
    path = tmp_path / "out" / "docs.json"
    first = path.read_text()
    assert run(tmp_path, DOC) == 0
    assert path.read_text() == first and not (tmp_path / "rest.csv").exists()

    changed = json.loads(json.dumps(DOC))
    del changed["resources"]["documents"]["methods"]["get"]
    changed["schemas"]["Request"]["properties"]["newThing"] = {}
    assert run(tmp_path, changed) == 0
    with open(tmp_path / "rest.csv", newline="") as fh:
        rows = [(r["change"], r["method_id"]) for r in csv.DictReader(fh)]
    assert rows == [("method_added", "docs.documents.batchUpdate#newThing"),
                    ("method_removed", "docs.documents.get")]
