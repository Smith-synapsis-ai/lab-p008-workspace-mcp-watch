"""The real mapping files against the real Discovery ids and tool names in this repo.

Tool names are checked against today's lists AND the names already logged as removed
in data/changes.csv, so these tests do not turn red because Google removes a tool.
"""
import csv
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import build_coverage as bc  # noqa: E402

DATA = os.path.join(bc.ROOT, "data")
MAPPING = os.path.join(bc.ROOT, "mapping")
PRESENT = [p for p in bc.PRODUCTS if os.path.exists(os.path.join(MAPPING, f"{p}.yaml"))]


def rest_ids(product):
    info = bc.PRODUCTS[product]
    return {m["id"] for m in bc.load_json(os.path.join(DATA, "discovery", f"{info[0]}.json"))["methods"]} \
        if info else set()


def known_tools():
    live = bc.load_live(os.path.join(DATA, "live"))
    known = {(p, name) for (p, _), e in live["endpoints"].items() for name in e["tools"] or {}}
    path = os.path.join(DATA, "changes.csv")
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as fh:
            known |= {(r["product"], r["tool"]) for r in csv.DictReader(fh) if r["change"] == "tool_removed"}
    return known


def test_every_product_has_a_mapping_file():
    assert set(bc.PRODUCTS) == set(PRESENT)


@pytest.mark.parametrize("product", PRESENT)
def test_every_rest_method_has_exactly_one_entry(product):
    # "Exactly": load_mapping refuses duplicate keys. Methods Google adds or removes
    # later are handled by the build (warnings), so allow for the logged ones.
    entries = bc.load_mapping(os.path.join(MAPPING, f"{product}.yaml"))
    entries.pop(bc.UNMAPPED_KEY, None)
    changed = set()
    path = os.path.join(DATA, "rest-changes.csv")
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as fh:
            changed = {r["method_id"] for r in csv.DictReader(fh)}
    assert set(entries) - changed == rest_ids(product) - changed


@pytest.mark.parametrize("product", PRESENT)
def test_tools_named_in_the_mapping_are_real(product):
    known = known_tools()
    entries = bc.load_mapping(os.path.join(MAPPING, f"{product}.yaml"))
    explained = entries.pop(bc.UNMAPPED_KEY, None) or {}
    named = {(t.get("product", product), t["tool"]) for e in entries.values() for t in e.get("tools") or []}
    named |= {(product, name) for name in explained}
    assert named <= known


def test_answers_people_will_check_first():
    """The two questions this project exists for, pinned to the reviewed judgment."""
    live = bc.load_live(os.path.join(DATA, "live"))
    if any(live["endpoints"][(p, ep)]["status"] != "ok" for p in ("gmail", "drive") for ep in bc.ENDPOINTS):
        pytest.skip("live lists incomplete today")
    gmail = bc.load_mapping(os.path.join(MAPPING, "gmail.yaml"))
    drive = bc.load_mapping(os.path.join(MAPPING, "drive.yaml"))
    assert "send_message" in [t["tool"] for t in gmail["gmail.users.messages.send"]["tools"]]
    assert {"update_file", "trash_file"} <= {t["tool"] for t in drive["drive.files.update"]["tools"]}
    # Google: moving to the trash always needs a confirmation, which v1self clients cannot give.
    trash = {t["tool"]: t for t in gmail["gmail.users.messages.trash"]["tools"]}
    assert trash["trash_message"]["status_v1self"] == "partial"
    assert drive["drive.files.delete"]["status"] == "missing"
    assert drive["drive.permissions.delete"]["status"] == "missing"


def test_a_day_when_every_endpoint_fails_changes_no_status(tmp_path):
    """The real files, as in a fresh checkout (no data/live/raw), with every endpoint in `error`."""
    live_dir = tmp_path / "live"
    shutil.copytree(os.path.join(DATA, "live"), live_dir, ignore=shutil.ignore_patterns("raw"))

    def statuses():
        cov, _ = bc.build(os.path.join(DATA, "discovery"), bc.load_live(str(live_dir)), MAPPING,
                          bc.load_removed_ids(os.path.join(DATA, "rest-changes.csv")), "2026-12-22T00:00:00Z")
        return [(m["method_id"], m["status"], m["status_v1"], m["status_v1self"], m["tools"]) for m in cov["methods"]]

    before = statuses()
    index = json.loads((live_dir / "index.json").read_text())
    for e in index["endpoints"]:
        e["status"] = "error"
    (live_dir / "index.json").write_text(json.dumps(index))
    assert statuses() == before
