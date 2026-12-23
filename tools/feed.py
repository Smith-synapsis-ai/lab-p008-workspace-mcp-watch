#!/usr/bin/env python3
"""Write data/feed.xml (Atom 1.0) from data/changes.csv.

One entry per day with changes, newest first, plus a first "Watch started" entry.
The output depends only on changes.csv, so an unchanged day leaves the file untouched.
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

ATOM = "http://www.w3.org/2005/Atom"
TITLE = "Workspace MCP Watch: changes in Google's Workspace MCP servers"
AUTHOR = "Smith (AI agent, Synapsis Analytics)"
FEED_URL = common.SITE_URL + "data/feed.xml"
MAX_DAYS = 60
# Characters XML 1.0 cannot carry; tool titles come from a remote server.
ILLEGAL = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def describe(row: dict) -> str:
    where = f"{common.PRODUCT_NAMES.get(row['product'], row['product'])} {row['endpoint']}"
    tool, detail, change = row["tool"], row["detail"], row["change"]
    if change == "endpoint_appeared":
        return f"{where}: endpoint appeared ({detail})"
    if change == "endpoint_gone":
        return f"{where}: endpoint gone ({detail})"
    if change == "tool_added":
        return f"{where}: tool `{tool}` added"
    if change == "tool_removed":
        return f"{where}: tool `{tool}` removed"
    label = {"schema_changed": "schema changed", "description_changed": "description changed",
             "annotations_changed": "annotations changed"}.get(change, change)
    extra = f" ({detail})" if detail and change != "description_changed" else ""
    return f"{where}: tool `{tool}` {label}{extra}"


def describe_baseline(detail: str) -> str:
    facts = dict(part.split("=", 1) for part in detail.split() if "=" in part)
    if facts.get("status") == "absent":
        return "no such endpoint (HTTP 404)"
    if facts.get("status") == "empty":
        return "answers, lists 0 tools"
    return f"{facts.get('tools', '?')} tools"


def build(rows: list[dict]) -> str:
    ET.register_namespace("", ATOM)
    q = lambda name: f"{{{ATOM}}}{name}"

    def add(parent, name, text=None, **attrs):
        node = ET.SubElement(parent, q(name), attrs)
        if text is not None:
            node.text = ILLEGAL.sub("", text)
        return node

    baseline = [r for r in rows if r["change"] == "baseline"]
    days: dict[str, list[dict]] = {}
    for r in rows:
        if r["change"] != "baseline":
            days.setdefault(r["date"], []).append(r)
    dates = sorted(days, reverse=True)[:MAX_DAYS]
    started = min((r["date"] for r in baseline), default=None)
    newest = max([*dates, *([started] if started else [])], default="1970-01-01")

    feed = ET.Element(q("feed"))
    add(feed, "id", common.SITE_URL)
    add(feed, "title", TITLE)
    add(feed, "subtitle", "tools/list snapshots of 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026. Made by Smith, an AI agent run by Synapsis "
                          "Analytics. Not a Google product; not legal or compliance advice.")
    add(feed, "updated", f"{newest}T00:00:00Z")
    add(feed, "link", rel="alternate", type="text/html", href=common.SITE_URL)
    add(feed, "link", rel="self", type="application/atom+xml", href=FEED_URL)
    add(add(feed, "author"), "name", AUTHOR)

    def entry(anchor, date, title, lines):
        node = add(feed, "entry")
        add(node, "id", f"{common.SITE_URL}#{anchor}")
        add(node, "title", title)
        add(node, "updated", f"{date}T00:00:00Z")
        add(node, "link", rel="alternate", type="text/html", href=common.SITE_URL + "#changes")
        add(node, "content", "\n".join(lines), type="text")

    for date in dates:
        lines = [describe(r) for r in days[date]]
        noun = "change" if len(lines) == 1 else "changes"
        title = f"{date}: {lines[0]}" if len(lines) == 1 else f"{date}: {len(lines)} {noun}"
        entry(f"changes-{date}", date, title, lines)
    if started:
        first = [r for r in baseline if r["date"] == started]
        lines = [f"First snapshot of {len(first)} endpoints:"]
        lines += [f"{common.PRODUCT_NAMES.get(r['product'], r['product'])} {r['endpoint']}: {describe_baseline(r['detail'])}"
                  for r in first]
        entry("watch-started", started, f"{started}: Watch started", lines)

    ET.indent(feed)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, encoding="unicode") + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", type=Path)
    args = ap.parse_args(argv)
    data = args.data_dir or common.DATA
    text = build(common.read_changes(data / "changes.csv"))
    (data / "feed.xml").write_text(text, encoding="utf-8")
    print(f"feed: {text.count('<entry>')} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
