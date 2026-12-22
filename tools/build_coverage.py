#!/usr/bin/env python3
"""Build data/coverage.json, data/coverage.csv and data/coverage-warnings.json.

Inputs
  data/discovery/<api>.json          REST methods (tools/discovery.py)
  data/live/<product>.<ep>.json      last good tool list per endpoint (tools/snapshot.py)
  data/live/index.json               today's endpoint statuses (optional while developing)
  mapping/<product>.yaml             reviewed judgments, one entry per REST method
  mapping/_meta.yaml                 what the endpoints mean, the v1self list rule

Google's full responses (data/live/raw/) are local-only and never read here: a fresh
checkout does not have them, and the build must give the same answer there.

The judgments are human-readable and reviewed in mapping/. This script only
combines them with what the servers list today:

  * a mapped tool that an endpoint does not list cannot help there, so the
    method is `missing` on that endpoint;
  * a mapped tool that has disappeared everywhere makes the method `missing`,
    with an automatic note and a warning. That is a real change, not an error;
  * a mapped tool may live on another product's server (`product: docs`), e.g.
    comments on a Doc are written by the Docs server but are a Drive REST method;
  * `status_v1self: partial` on a tool: v1self lists it, but (part of) the job needs
    the approval form that v1self clients do not have, e.g. moving to the trash;
  * list_* and search_* tools are capped at `partial` on v1self, because Google
    says they return only a subset of the results there (mapping/_meta.yaml).

Exit codes: 0 built; 1 malformed mapping or unknown REST method id;
2 no live data at all (nothing is written: "everything is missing" would be false).

Needs PyYAML.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENDPOINTS = ("v1", "v1self")
STATUSES = ("missing", "partial", "covered")          # worst to best
RANK = {s: i for i, s in enumerate(STATUSES)}

# product -> (Discovery api, version). None: the product has no REST API here.
PRODUCTS = {
    "gmail": ("gmail", "v1"), "drive": ("drive", "v3"), "calendar": ("calendar", "v3"),
    "chat": ("chat", "v1"), "sheets": ("sheets", "v4"), "docs": ("docs", "v1"),
    "slides": ("slides", "v1"), "tasks": ("tasks", "v1"), "people": ("people", "v1"),
    "keep": ("keep", "v1"), "meet": ("meet", "v2"), "forms": ("forms", "v1"),
    "search": None,
}

METHOD_KEYS = {"status", "tools", "note", "note_v1self", "source", "group"}
TOOL_KEYS = {"tool", "product", "endpoints", "status", "status_v1self"}
UNMAPPED_KEY = "_unmapped_tools"

DOCS = "https://developers.google.com/"
REST_DOC = {
    "gmail": "workspace/gmail/api/reference/rest/v1/{res}/{verb}",
    "drive": "workspace/drive/api/reference/rest/v3/{res}/{verb}",
    "calendar": "workspace/calendar/api/v3/reference/{res}/{verb}",
    "chat": "workspace/chat/api/reference/rest/v1/{res}/{verb}",
    "sheets": "workspace/sheets/api/reference/rest/v4/{res}/{verb}",
    "docs": "workspace/docs/api/reference/rest/v1/{res}/{verb}",
    "slides": "workspace/slides/api/reference/rest/v1/{res}/{verb}",
    "people": "people/api/rest/v1/{res}/{verb}",
    "tasks": "workspace/tasks/reference/rest/v1/{res}/{verb}",
    "keep": "workspace/keep/api/reference/rest/v1/{res}/{verb}",
    "meet": "workspace/meet/api/reference/rest/v2/{res}/{verb}",
    "forms": "workspace/forms/api/reference/rest/v1/{res}/{verb}",
}


class MappingError(Exception):
    """A mapping file is malformed, or names a REST method that does not exist."""


# --------------------------------------------------------------------- reading

class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys (YAML would silently keep the last)."""


def _no_duplicates(loader, node, deep=False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in seen:
            raise MappingError(f"duplicate key {key!r} on line {key_node.start_mark.line + 1}")
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=True)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def load_yaml(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.load(fh, Loader=_StrictLoader)
    except MappingError as exc:
        raise MappingError(f"{path}: {exc}") from None
    except yaml.YAMLError as exc:
        raise MappingError(f"{path}: not valid YAML: {exc}") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise MappingError(f"{path}: the top level must be a mapping")
    return data


def load_json(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def mapping_problems(entries: dict) -> list[str]:
    """Format problems in one product's mapping."""
    bad = []
    for mid, e in entries.items():
        if mid == UNMAPPED_KEY:
            if not isinstance(e, dict):
                bad.append(f"{UNMAPPED_KEY}: must be a mapping of tool name to explanation")
                continue
            bad += [f"{UNMAPPED_KEY}.{t}: needs a text explanation" for t, why in e.items() if not _text(why)]
            continue
        if not isinstance(e, dict):
            bad.append(f"{mid}: must be a mapping")
            continue
        extra = set(e) - METHOD_KEYS
        if extra:
            bad.append(f"{mid}: unknown keys {sorted(extra)}")
        status = e.get("status")
        if status not in RANK:
            bad.append(f"{mid}: status must be covered, partial or missing, not {status!r}")
            continue
        for key in ("note", "note_v1self", "source", "group"):
            if e.get(key) is not None and not _text(e[key]):
                bad.append(f"{mid}: {key} must be text")
        tools = e.get("tools") or []
        if not isinstance(tools, list):
            bad.append(f"{mid}: tools must be a list")
            continue
        if status == "missing" and tools:
            bad.append(f"{mid}: status is missing but tools are listed (use partial, or drop them)")
        if status != "missing":
            if not tools:
                bad.append(f"{mid}: {status} needs at least one tool")
            if not _text(e.get("source")):
                bad.append(f"{mid}: {status} needs a source")
        if status == "partial" and not _text(e.get("note")):
            bad.append(f"{mid}: partial needs a note that says what is missing")
        best_tool = "missing"
        names = set()
        for t in tools:
            if not isinstance(t, dict) or not _text(t.get("tool")):
                bad.append(f"{mid}: each tool needs `tool: <name>`")
                continue
            if set(t) - TOOL_KEYS:
                bad.append(f"{mid}: tool {t['tool']}: unknown keys {sorted(set(t) - TOOL_KEYS)}")
            if "product" in t and t["product"] not in PRODUCTS:
                bad.append(f"{mid}: tool {t['tool']}: unknown product {t['product']!r}")
            key = (t.get("product"), t["tool"])
            if key in names:
                bad.append(f"{mid}: tool {t['tool']} is listed twice")
            names.add(key)
            eps = t.get("endpoints")
            if eps is not None and (not isinstance(eps, list) or not eps or set(eps) - set(ENDPOINTS)):
                bad.append(f"{mid}: tool {t['tool']}: endpoints must be a list of v1 / v1self")
            ts = t.get("status", status)
            if ts not in ("covered", "partial"):
                bad.append(f"{mid}: tool {t['tool']}: status must be covered or partial")
                continue
            if RANK[ts] > RANK[best_tool]:
                best_tool = ts
            if "status_v1self" in t:
                if t["status_v1self"] != "partial" or ts != "covered":
                    bad.append(f"{mid}: tool {t['tool']}: status_v1self can only lower covered to partial")
                if not _text(e.get("note_v1self")):
                    bad.append(f"{mid}: status_v1self needs a note_v1self that says why")
        if tools and status != "missing" and best_tool != status:
            bad.append(f"{mid}: status is {status} but its best tool is {best_tool}")
    return bad


def load_mapping(path: str) -> dict:
    entries = load_yaml(path)
    bad = mapping_problems(entries)
    if bad:
        raise MappingError(f"{path}:\n  " + "\n  ".join(bad))
    return entries


def load_live(live_dir: str) -> dict:
    """{"fetched_at", "endpoints": {(product, ep): {"status", "tools": {name: tool} | None}}}.

    Tools come from the committed snapshot of each endpoint. When an endpoint fails,
    snapshot.py leaves its last good snapshot in place and only index.json says `error`,
    so a bad day does not look like "Google removed every tool".
    `tools` is None when there has never been a good answer (the content is unknown);
    snapshot.py then writes a placeholder with status `error`.
    """
    index_path = os.path.join(live_dir, "index.json")
    index = load_json(index_path) if os.path.exists(index_path) else {}
    by_ep = {(e["product"], e["endpoint"]): e for e in index.get("endpoints", [])}
    out = {}
    for product in PRODUCTS:
        for ep in ENDPOINTS:
            entry = by_ep.get((product, ep))
            path = os.path.join(live_dir, f"{product}.{ep}.json")
            snap = load_json(path) if os.path.exists(path) else {"status": "unknown"}
            tools = None
            if snap["status"] not in ("error", "unknown"):
                tools = {t["name"]: t for t in snap["tools"]}
            if entry:
                status = entry["status"]
                if status in ("absent", "empty"):
                    tools = {}
                elif status == "ok" and tools is None:   # snapshot file lost: say so
                    status = "unknown"
            else:
                status = snap["status"]
            out[(product, ep)] = {"status": status, "tools": tools}
    return {"fetched_at": index.get("fetched_at"), "endpoints": out}


def load_removed_ids(path: str) -> set[str]:
    """REST methods Google removed after a mapping was written (discovery.py logs them)."""
    if not os.path.exists(path):
        return set()
    removed = set()
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("change") == "method_removed":
                removed.add(row["method_id"])
            elif row.get("change") == "method_added":
                removed.discard(row["method_id"])
    return removed


# -------------------------------------------------------------------- building

def rest_doc(api: str, method_id: str) -> str:
    base, _, request = method_id.partition("#")
    parts = base.split(".")[1:]
    res, verb = ".".join(parts[:-1]), parts[-1]
    if request:
        page = REST_DOC[api].format(res=res, verb="request")
        return f"{DOCS}{page}#{request[0].upper()}{request[1:]}Request"
    return DOCS + REST_DOC[api].format(res=res, verb=verb)


def best(statuses) -> str:
    return max(statuses, key=RANK.__getitem__, default="missing")


def is_limited(tool_name: str, rule: dict) -> bool:
    return any(tool_name.startswith(p) for p in rule.get("tool_prefixes", []))


def judge(product: str, mid: str, entry: dict, live: dict, limit_rule: dict, warn) -> dict:
    """Combine one reviewed judgment with today's tool lists."""
    reviewed = entry["status"]
    per_ep = {ep: [] for ep in ENDPOINTS}
    capped = False
    tools_out, gone = [], []
    for t in entry.get("tools") or []:
        name, server, t_status = t["tool"], t.get("product", product), t.get("status", reviewed)
        listed = []
        for ep in ENDPOINTS:
            live_tools = live["endpoints"][(server, ep)]["tools"]
            if live_tools is None:                       # never fetched: trust the review
                present = ep in (t.get("endpoints") or [])
            else:
                present = name in live_tools
                if t.get("endpoints") is not None and present != (ep in t["endpoints"]):
                    verb = "now lists" if present else "no longer lists"
                    warn("endpoint_drift", product, mid, name, ep,
                         f"{ep} {verb} {name}; {mid} was reviewed with {t['endpoints']}")
            if not present:
                continue
            listed.append(ep)
            s = t.get("status_v1self", t_status) if ep == "v1self" else t_status
            if ep == "v1self" and s == "covered" and is_limited(name, limit_rule):
                s, capped = "partial", True
            per_ep[ep].append(s)
        if listed:
            tools_out.append({"name": name, "product": server, "endpoints": listed})
        else:
            gone.append(name)
            warn("tool_gone", product, mid, name, None, f"{name} is not listed by any endpoint today")
    status = {ep: best(per_ep[ep]) for ep in ENDPOINTS}
    overall = best(status.values())
    note = entry.get("note")
    if gone and RANK[overall] < RANK[reviewed]:
        auto = (f"Automatic note: Google's server no longer lists {', '.join(gone)}, "
                f"so this went from {reviewed} to {overall}.")
        note = f"{auto} Earlier note: {note}" if note else auto
    note_self = entry.get("note_v1self")
    if capped and status["v1self"] == "partial" and not note_self:
        note_self = limit_rule.get("note")
    return {"status": overall, "status_v1": status["v1"], "status_v1self": status["v1self"],
            "tools": tools_out, "note": note, "note_v1self": note_self}


def count_block() -> dict:
    block = {"rest_methods": 0}
    for suffix in ("", "_v1", "_v1self"):
        for s in ("covered", "partial", "missing"):
            block[s + suffix] = 0
    return block


def add_counts(block: dict, m: dict) -> None:
    block["rest_methods"] += 1
    for suffix in ("", "_v1", "_v1self"):
        block[m["status" + suffix] + suffix] += 1


def build(discovery_dir: str, live: dict, mapping_dir: str, removed_ids: set[str], built_at: str):
    """Return (coverage, warnings). Raises MappingError."""
    meta = load_yaml(os.path.join(mapping_dir, "_meta.yaml"))
    limit_rule = meta.get("v1self_partial_results") or {}
    warnings: list[dict] = []

    def warn(kind, product, method_id, tool, endpoint, message):
        warnings.append({"type": kind, "product": product, "method_id": method_id,
                         "tool": tool, "endpoint": endpoint, "message": message})

    errors, products, methods, tools_out, unmapped = [], [], [], [], []
    maps_to: dict[tuple[str, str], list[str]] = {}
    explanations: dict[str, dict | None] = {}            # None: the product has no mapping file yet
    totals = count_block()
    totals.update(tools_v1=0, tools_v1self=0)

    for product, api_info in PRODUCTS.items():
        api = api_info[0] if api_info else None
        path = os.path.join(mapping_dir, f"{product}.yaml")
        has_mapping = os.path.exists(path)
        try:
            entries = load_mapping(path) if has_mapping else {}
        except MappingError as exc:
            errors.append(str(exc))
            continue
        explained = entries.pop(UNMAPPED_KEY, None) or {}
        explanations[product] = explained if has_mapping else None
        rest = load_json(os.path.join(discovery_dir, f"{api}.json"))["methods"] if api else []
        rest_ids = {m["id"] for m in rest}
        for mid in [i for i in entries if i not in rest_ids]:
            if mid in removed_ids:
                warn("method_removed", product, mid, None, None,
                     f"Google removed {mid} from the API; its mapping entry is ignored")
            else:
                errors.append(f"{path}: {mid} is not a method of {api or 'this product'}")
        eps = {ep: live["endpoints"][(product, ep)] for ep in ENDPOINTS}
        for ep in ENDPOINTS:
            if eps[ep]["status"] in ("error", "unknown"):
                warn("live_data_unavailable", product, None, None, ep,
                     f"{product} {ep}: no good answer in the latest run ({eps[ep]['status']}); "
                     + ("using the last good tool list" if eps[ep]["tools"] is not None
                        else "using the endpoints written in the mapping"))
        block = count_block()
        if not has_mapping:
            warn("mapping_missing", product, None, None, None, f"mapping/{product}.yaml does not exist yet")
            block["rest_methods"] = len(rest)
        else:
            for m in rest:
                entry = entries.get(m["id"])
                if entry is None:
                    warn("method_not_reviewed", product, m["id"], None, None,
                         f"{m['id']} has no mapping entry; shown as missing until it is reviewed")
                    entry = {"status": "missing", "note": "Not reviewed yet: this method is new in Google's API "
                                                          "description. Shown as missing until someone checks it."}
                row = {"product": product, "method_id": m["id"], "http_method": m["http_method"],
                       "path": m["path"], "summary": m["summary"], "rest_doc": rest_doc(api, m["id"]),
                       "group": entry.get("group"), "source": entry.get("source")}
                row.update(judge(product, m["id"], entry, live, limit_rule, warn))
                methods.append(row)
                add_counts(block, row)
                for t in row["tools"]:
                    maps_to.setdefault((t["product"], t["name"]), []).append(m["id"])
        summary = {"product": product, "api": " ".join(api_info) if api_info else None,
                   "tools_v1": len(eps["v1"]["tools"] or {}), "tools_v1self": len(eps["v1self"]["tools"] or {}),
                   "mcp_status": eps["v1"]["status"], "mcp_status_v1self": eps["v1self"]["status"],
                   "mapping_reviewed": has_mapping}
        summary.update(block)
        products.append(summary)
        for key in totals:
            totals[key] += summary[key]

    if errors:
        raise MappingError("\n".join(errors))
    for product, explained in explanations.items():      # second pass: a tool can serve another product
        eps = {ep: live["endpoints"][(product, ep)] for ep in ENDPOINTS}
        names = sorted(set(eps["v1"]["tools"] or {}) | set(eps["v1self"]["tools"] or {}))
        for name in names:
            listed = [ep for ep in ENDPOINTS if name in (eps[ep]["tools"] or {})]
            t = eps[listed[0]]["tools"][name]
            ann = t.get("annotations") or {}
            tools_out.append({"product": product, "name": name,
                              "title": t.get("title") or ann.get("title") or name, "endpoints": listed,
                              "read_only": ann.get("readOnlyHint"), "destructive": ann.get("destructiveHint"),
                              "maps_to": maps_to.get((product, name), [])})
            if not maps_to.get((product, name)) and explained is not None:
                why = explained.get(name)
                unmapped.append({"product": product, "name": name, "endpoints": listed, "explanation": why})
                if not why:
                    warn("unmapped_tool", product, None, name, None,
                         f"no REST method maps to {name} and the mapping does not explain why")
        for name in explained or {}:
            if name not in names and any(eps[ep]["tools"] is not None for ep in ENDPOINTS):
                warn("tool_gone", product, None, name, None,
                     f"{name} is explained under {UNMAPPED_KEY} but no endpoint lists it today")
    coverage = {
        "schema": 1, "built_at": built_at, "live_fetched_at": live["fetched_at"],
        "endpoint_meaning": meta.get("endpoint_meaning") or {},
        "summary": {"products": products, "totals": totals},
        "methods": methods, "tools": tools_out, "unmapped_tools": unmapped,
    }
    return coverage, {"schema": 1, "built_at": built_at, "warnings": warnings}


# --------------------------------------------------------------------- writing

CSV_FIELDS = ["product", "method_id", "http_method", "path", "summary", "rest_doc", "group", "status",
              "status_v1", "status_v1self", "tools", "note", "note_v1self", "source"]


def to_csv(coverage: dict) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_FIELDS, lineterminator="\n")
    w.writeheader()
    for m in coverage["methods"]:
        row = {k: ("" if m[k] is None else m[k]) for k in CSV_FIELDS}
        row["tools"] = "; ".join(("" if t["product"] == m["product"] else t["product"] + ":")
                                 + f"{t['name']} [{' '.join(t['endpoints'])}]" for t in m["tools"])
        w.writerow(row)
    return buf.getvalue()


def dump(obj) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def print_summary(coverage: dict) -> None:
    line = "{:<9} {:>5}  {:>17}  {:>17}  {:>9}"
    print(line.format("product", "REST", "v1 cov/part/miss", "self cov/part/miss", "tools"))
    rows = [(p["product"], p) for p in coverage["summary"]["products"]]
    rows.append(("TOTAL", coverage["summary"]["totals"]))
    for name, b in rows:
        print(line.format(name, b["rest_methods"],
                          "/".join(str(b[s + "_v1"]) for s in ("covered", "partial", "missing")),
                          "/".join(str(b[s + "_v1self"]) for s in ("covered", "partial", "missing")),
                          f"{b['tools_v1']}/{b['tools_v1self']}"))


def main(argv=None) -> int:
    d = os.path.join(ROOT, "data")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--discovery", default=os.path.join(d, "discovery"))
    ap.add_argument("--live", default=os.path.join(d, "live"), help="folder with index.json and the snapshots")
    ap.add_argument("--mapping", default=os.path.join(ROOT, "mapping"))
    ap.add_argument("--rest-changes", default=os.path.join(d, "rest-changes.csv"))
    ap.add_argument("--out", default=d, help="folder for coverage.json, coverage.csv, coverage-warnings.json")
    args = ap.parse_args(argv)

    live = load_live(args.live)
    if all(e["tools"] is None for e in live["endpoints"].values()):
        print(f"build_coverage: no live tool lists under {args.live}; nothing written", file=sys.stderr)
        return 2
    built_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        coverage, warnings = build(args.discovery, live, args.mapping,
                                   load_removed_ids(args.rest_changes), built_at)
    except MappingError as exc:
        print(f"build_coverage: {exc}", file=sys.stderr)
        return 1
    write(os.path.join(args.out, "coverage.json"), dump(coverage))
    write(os.path.join(args.out, "coverage.csv"), to_csv(coverage))
    write(os.path.join(args.out, "coverage-warnings.json"), dump(warnings))
    print_summary(coverage)
    for w in warnings["warnings"]:
        print(f"warning: {w['type']}: {w['message']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
