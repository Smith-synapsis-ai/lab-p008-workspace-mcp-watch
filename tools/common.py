"""Shared helpers for the Workspace MCP Watch (standard library only).

Owned by the live watcher (snapshot.py, feed.py, docs_ref.py). Data contract:
plan-R0008 "Data formats (schema 1)".
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = 1
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
LIVE = DATA / "live"
RAW = LIVE / "raw"
DOCS = DATA / "docs"
CHANGES_CSV = DATA / "changes.csv"
FEED_XML = DATA / "feed.xml"

SITE_URL = "https://smith-synapsis-ai.github.io/lab-p008-workspace-mcp-watch/"
REPO_URL = "https://github.com/Smith-synapsis-ai/lab-p008-workspace-mcp-watch"
USER_AGENT = (
    "lab-p008-workspace-mcp-watch/1 (+" + REPO_URL
    + "; run by Smith, an AI agent of Synapsis Analytics)"
)

ENDPOINTS = ("v1", "v1self")

# Every product we probe, documented or not. Both endpoints are probed for
# every product so that an endpoint that appears later shows up as a change.
# "documented" = listed on Google's docs on 22 Dec 2026 (see notes / README):
#   ga       generally available, on the "All Google Workspace MCP server tools" page
#   preview  Google Workspace Developer Preview Program (Classroom, Universal Search)
#   none     not documented as an MCP server; probed only to catch an appearance
PRODUCTS = [
    {"product": "gmail", "name": "Gmail", "host": "gmailmcp.googleapis.com", "documented": "ga"},
    {"product": "drive", "name": "Drive", "host": "drivemcp.googleapis.com", "documented": "ga"},
    {"product": "calendar", "name": "Calendar", "host": "calendarmcp.googleapis.com", "documented": "ga"},
    {"product": "chat", "name": "Chat", "host": "chatmcp.googleapis.com", "documented": "ga"},
    {"product": "sheets", "name": "Sheets", "host": "sheetsmcp.googleapis.com", "documented": "ga"},
    {"product": "docs", "name": "Docs", "host": "docsmcp.googleapis.com", "documented": "ga"},
    {"product": "slides", "name": "Slides", "host": "slidesmcp.googleapis.com", "documented": "ga"},
    {"product": "tasks", "name": "Tasks", "host": "tasksmcp.googleapis.com", "documented": "ga"},
    # People serves MCP on the REST host itself (Google: "Unlike the other MCP
    # services that use *mcp.googleapis.com endpoints, the People API serves MCP
    # directly on people.googleapis.com").
    {"product": "people", "name": "People", "host": "people.googleapis.com", "documented": "ga"},
    {"product": "classroom", "name": "Classroom", "host": "classroommcp.googleapis.com", "documented": "preview"},
    # Universal Search: Google's server name is "Workspace MCP API" on workspacemcp.
    {"product": "search", "name": "Universal Search", "host": "workspacemcp.googleapis.com", "documented": "preview"},
    {"product": "keep", "name": "Keep", "host": "keepmcp.googleapis.com", "documented": "none"},
    {"product": "meet", "name": "Meet", "host": "meetmcp.googleapis.com", "documented": "none"},
    {"product": "forms", "name": "Forms", "host": "formsmcp.googleapis.com", "documented": "none"},
]

PRODUCT_NAMES = {p["product"]: p["name"] for p in PRODUCTS}

CHANGE_HEADER = ["date", "product", "endpoint", "change", "tool", "detail"]
CHANGE_TYPES = (
    "baseline",
    "endpoint_appeared",
    "endpoint_gone",
    "tool_added",
    "tool_removed",
    "schema_changed",
    "description_changed",
    "annotations_changed",
)


def endpoint_url(host: str, endpoint: str) -> str:
    return f"https://{host}/mcp/{endpoint}"


def utc_now() -> datetime:
    override = os.environ.get("WATCH_NOW")  # tests / reproducible runs
    if override:
        return datetime.strptime(override, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dump_json(obj) -> str:
    """Pretty, sorted, newline-terminated: readable daily diffs."""
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = dump_json(obj)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(obj) -> str:
    return sha256_text(canonical(obj))


# ---------------------------------------------------------------- normalise

def _resolve(node, root):
    """Resolve a local JSON pointer $ref (#/$defs/X or #/definitions/X), one hop."""
    if isinstance(node, dict) and isinstance(node.get("$ref"), str) and node["$ref"].startswith("#/"):
        target = root
        for part in node["$ref"][2:].split("/"):
            if not isinstance(target, dict) or part not in target:
                return node
            target = target[part]
        return target if isinstance(target, dict) else node
    return node


def input_properties(schema) -> list[str]:
    """Sorted top-level property names; for object-typed properties (inline or via a
    local $ref) also `parent.child` names, one level deep. Arrays are not expanded
    (their item schemas are covered by schema_sha256)."""
    if not isinstance(schema, dict):
        return []
    names: set[str] = set()
    for name, prop in (schema.get("properties") or {}).items():
        names.add(name)
        resolved = _resolve(prop, schema)
        children = resolved.get("properties") if isinstance(resolved, dict) else None
        if isinstance(children, dict):
            for child in children:
                names.add(f"{name}.{child}")
    return sorted(names)


def normalise_tool(tool: dict) -> dict:
    annotations = dict(tool.get("annotations") or {})
    # Google puts the human title inside annotations; MCP also allows a top-level title.
    title = tool.get("title") or annotations.pop("title", None)
    annotations.pop("title", None)
    schema = tool.get("inputSchema") or {}
    out = {
        "name": tool.get("name"),
        "title": title,
        "annotations": annotations,
        "input_properties": input_properties(schema),
        "required": sorted(schema.get("required") or []) if isinstance(schema, dict) else [],
        "description_sha256": sha256_text(tool.get("description") or ""),
        "schema_sha256": sha256_json(schema),
    }
    if "outputSchema" in tool:
        out["output_schema_sha256"] = sha256_json(tool["outputSchema"])
    return out


def normalise_result(result: dict) -> list[dict]:
    tools = [normalise_tool(t) for t in (result.get("tools") or []) if isinstance(t, dict)]
    return sorted(tools, key=lambda t: t["name"] or "")


# ---------------------------------------------------------------- changes

def _status_has_list(status: str | None) -> bool:
    return status in ("ok", "empty")


def diff_snapshots(old: dict | None, new: dict, date: str, had_baseline: bool) -> list[dict]:
    """Rows for data/changes.csv between the committed normalised snapshot (old)
    and the new one. `new["status"] == "error"` never produces rows."""
    product, endpoint = new["product"], new["endpoint"]

    def row(change, tool="", detail=""):
        return {"date": date, "product": product, "endpoint": endpoint,
                "change": change, "tool": tool, "detail": detail}

    if new.get("status") == "error":
        return []
    if not had_baseline or old is None:
        detail = f"status={new['status']} http={new.get('http_status')} tools={new.get('tool_count', 0)}"
        return [row("baseline", "", detail)]

    rows: list[dict] = []
    old_status, new_status = old.get("status"), new.get("status")
    old_tools = {t["name"]: t for t in old.get("tools") or []} if _status_has_list(old_status) else {}
    new_tools = {t["name"]: t for t in new.get("tools") or []} if _status_has_list(new_status) else {}

    if not _status_has_list(old_status) and _status_has_list(new_status):
        rows.append(row("endpoint_appeared", "", f"HTTP {new.get('http_status')}, {len(new_tools)} tools"))
    elif _status_has_list(old_status) and not _status_has_list(new_status):
        rows.append(row("endpoint_gone", "", f"HTTP {new.get('http_status')} (had {len(old_tools)} tools)"))

    for name in sorted(set(new_tools) - set(old_tools)):
        rows.append(row("tool_added", name, new_tools[name].get("title") or ""))
    for name in sorted(set(old_tools) - set(new_tools)):
        rows.append(row("tool_removed", name, old_tools[name].get("title") or ""))
    for name in sorted(set(old_tools) & set(new_tools)):
        a, b = old_tools[name], new_tools[name]
        if a.get("schema_sha256") != b.get("schema_sha256") or a.get("output_schema_sha256") != b.get("output_schema_sha256"):
            rows.append(row("schema_changed", name, _schema_detail(a, b)))
        if a.get("description_sha256") != b.get("description_sha256"):
            rows.append(row("description_changed", name, "description text changed"))
        if a.get("annotations") != b.get("annotations") or a.get("title") != b.get("title"):
            rows.append(row("annotations_changed", name, _annotation_detail(a, b)))
    return rows


def _schema_detail(a: dict, b: dict) -> str:
    parts = []
    if a.get("schema_sha256") != b.get("schema_sha256"):
        pa, pb = set(a.get("input_properties") or []), set(b.get("input_properties") or [])
        bits = [f"+{p}" for p in sorted(pb - pa)] + [f"-{p}" for p in sorted(pa - pb)]
        ra, rb = set(a.get("required") or []), set(b.get("required") or [])
        bits += [f"now required: {p}" for p in sorted(rb - ra)] + [f"no longer required: {p}" for p in sorted(ra - rb)]
        parts.append("inputSchema: " + (" ".join(bits) if bits else "changed (same property names)"))
    if a.get("output_schema_sha256") != b.get("output_schema_sha256"):
        parts.append("outputSchema changed")
    return "; ".join(parts)


def _annotation_detail(a: dict, b: dict) -> str:
    bits = []
    if a.get("title") != b.get("title"):
        bits.append(f"title: {a.get('title')!r} -> {b.get('title')!r}")
    aa, ab = a.get("annotations") or {}, b.get("annotations") or {}
    for key in sorted(set(aa) | set(ab)):
        if aa.get(key) != ab.get(key):
            bits.append(f"{key}: {aa.get(key)} -> {ab.get(key)}")
    return "; ".join(bits)


def read_changes(path: Path = CHANGES_CSV) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def append_changes(rows: list[dict], path: Path = CHANGES_CSV) -> None:
    if not rows:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", newline="", encoding="utf-8") as fh:
                csv.writer(fh, lineterminator="\n").writerow(CHANGE_HEADER)
        return
    new_file = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CHANGE_HEADER, lineterminator="\n")
        if new_file:
            writer.writeheader()
        for r in rows:
            assert r["change"] in CHANGE_TYPES, r
            writer.writerow(r)
