import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import common  # noqa: E402
import feed  # noqa: E402

NS = {"a": feed.ATOM}


def row(date, change, tool="", detail="", product="drive", endpoint="v1"):
    return dict(date=date, product=product, endpoint=endpoint, change=change, tool=tool, detail=detail)


ROWS = [
    row("2026-12-22", "baseline", detail="status=ok http=200 tools=18"),
    row("2026-12-24", "tool_added", "move_file", "Move <file> & more\x07"),
    row("2026-12-25", "tool_removed", "share_file"),
    row("2026-12-25", "schema_changed", "update_file", "inputSchema: +parents"),
]


def test_feed_is_valid_atom():
    root = ET.fromstring(feed.build(ROWS).encode())
    assert root.tag == f"{{{feed.ATOM}}}feed"
    for name in ("id", "title", "updated", "author/a:name"):
        assert root.find(f"a:{name}", NS).text
    assert root.find("a:updated", NS).text == "2026-12-25T00:00:00Z"
    entries = root.findall("a:entry", NS)
    assert len({e.find("a:id", NS).text for e in entries}) == len(entries) == 3
    for e in entries:
        assert e.find("a:title", NS).text and e.find("a:updated", NS).text and e.find("a:content", NS).text


def test_entries_newest_first_with_plain_text():
    entries = ET.fromstring(feed.build(ROWS).encode()).findall("a:entry", NS)
    assert [e.find("a:updated", NS).text[:10] for e in entries] == ["2026-12-25", "2026-12-24", "2026-12-22"]
    assert entries[0].find("a:content", NS).text.split("\n") == [
        "Drive v1: tool `share_file` removed",
        "Drive v1: tool `update_file` schema changed (inputSchema: +parents)"]
    assert "Drive v1: tool `move_file` added" in entries[1].find("a:title", NS).text
    assert "Watch started" in entries[2].find("a:title", NS).text


def test_output_is_deterministic_and_empty_input_is_valid():
    assert feed.build(ROWS) == feed.build(ROWS)
    assert ET.fromstring(feed.build([]).encode()).findall("a:entry", NS) == []


def test_every_change_type_has_words():
    for change in common.CHANGE_TYPES[1:]:
        text = feed.describe(row("2026-12-24", change, "t", "d"))
        assert text.startswith("Drive v1: ") and "_" not in text
