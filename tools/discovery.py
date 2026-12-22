#!/usr/bin/env python3
"""Fetch Google Workspace Discovery documents and write trimmed copies.

Writes data/discovery/<api>.json (schema 1, see plan): one entry per REST
method, plus one pseudo-method per batchUpdate request type for Docs, Sheets
and Slides (`docs.documents.batchUpdate#insertText`).

A file is rewritten only when its methods or revision change, so a daily run
does not create a diff just because `fetched_at` moved. Method additions and
removals between runs are appended to data/rest-changes.csv.

Standard library only. No authentication: Discovery documents are public.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

USER_AGENT = ("lab-p008-workspace-mcp-watch/1 (+https://github.com/Smith-synapsis-ai/"
              "lab-p008-workspace-mcp-watch; run by Smith, an AI agent of Synapsis Analytics)")
DIRECTORY_URL = "https://www.googleapis.com/discovery/v1/apis?preferred=true"

# api name -> wanted version. Discovery may serve another preferred version;
# we record what we used.
APIS = {
    "gmail": "v1", "drive": "v3", "calendar": "v3", "chat": "v1", "sheets": "v4",
    "docs": "v1", "slides": "v1", "people": "v1", "tasks": "v1", "keep": "v1",
    "meet": "v2", "forms": "v1",
}
# APIs whose batchUpdate takes a list of `Request` objects (one property per type).
BATCH_UPDATE = {
    "docs": "docs.documents.batchUpdate",
    "sheets": "sheets.spreadsheets.batchUpdate",
    "slides": "slides.presentations.batchUpdate",
}
REST_CHANGES_HEADER = ["date", "api", "change", "method_id"]


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get_json(url: str, timeout: float = 20.0, retries: int = 1) -> dict:
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                       "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last = exc
            if attempt < retries:
                time.sleep(2)
    raise RuntimeError(f"GET {url} failed: {last}")


def first_sentence(text: str | None) -> str:
    if not text:
        return ""
    text = " ".join(text.split())
    m = re.search(r"(.+?[.!?])(\s|$)", text)
    return (m.group(1) if m else text)[:400]


def iter_methods(node: dict):
    for m in (node.get("methods") or {}).values():
        yield m
    for r in (node.get("resources") or {}).values():
        yield from iter_methods(r)


def trim(api: str, doc: dict, discovery_url: str, fetched_at: str) -> dict:
    service_path = doc.get("servicePath", "") or ""
    methods = []
    by_id = {}
    for m in iter_methods(doc):
        entry = {
            "id": m["id"],
            "http_method": m.get("httpMethod", ""),
            "path": service_path + (m.get("flatPath") or m.get("path") or ""),
            "summary": first_sentence(m.get("description")),
            "scopes": sorted(m.get("scopes") or []),
        }
        methods.append(entry)
        by_id[m["id"]] = entry
    bu = BATCH_UPDATE.get(api)
    if bu and bu in by_id:
        req_schema = (doc.get("schemas") or {}).get("Request") or {}
        for name, prop in sorted((req_schema.get("properties") or {}).items()):
            methods.append({
                "id": f"{bu}#{name}",
                "http_method": "POST",
                "path": by_id[bu]["path"],
                "summary": first_sentence(prop.get("description")),
                "scopes": by_id[bu]["scopes"],
                "pseudo": True,
            })
    methods.sort(key=lambda e: e["id"])
    return {
        "schema": 1,
        "api": api,
        "version": doc.get("version", ""),
        "revision": doc.get("revision", ""),
        "discovery_url": discovery_url,
        "fetched_at": fetched_at,
        "methods": methods,
    }


def dump(obj) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def same_content(a: dict, b: dict) -> bool:
    strip = lambda d: {k: v for k, v in d.items() if k != "fetched_at"}
    return strip(a) == strip(b)


def append_rest_changes(path: str, rows: list[list[str]]) -> None:
    if not rows:
        return
    new = not os.path.exists(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        if new:
            w.writerow(REST_CHANGES_HEADER)
        w.writerows(rows)


def resolve_urls(directory: dict) -> dict[str, tuple[str, str]]:
    out = {}
    for item in directory.get("items", []):
        name = item.get("name")
        if name in APIS:
            out[name] = (item.get("version", ""), item.get("discoveryRestUrl", ""))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="data/discovery")
    ap.add_argument("--rest-changes", default="data/rest-changes.csv")
    ap.add_argument("--cache-dir", default=None,
                    help="read raw Discovery documents from here if present (and save fetched ones)")
    ap.add_argument("--offline", action="store_true", help="use --cache-dir only, never fetch")
    ap.add_argument("--apis", default=",".join(APIS), help="comma-separated subset")
    args = ap.parse_args(argv)

    wanted = [a for a in args.apis.split(",") if a]
    fetched_at = now_utc()
    cache = args.cache_dir
    if cache:
        os.makedirs(cache, exist_ok=True)

    def get(url: str, cache_name: str) -> dict:
        cpath = os.path.join(cache, cache_name) if cache else None
        if cpath and os.path.exists(cpath):
            with open(cpath) as fh:
                return json.load(fh)
        if args.offline:
            raise RuntimeError(f"offline and no cached {cache_name}")
        data = http_get_json(url)
        if cpath:
            with open(cpath, "w") as fh:
                json.dump(data, fh)
        return data

    try:
        directory = get(DIRECTORY_URL, "directory.json")
        urls = resolve_urls(directory)
    except RuntimeError as exc:
        print(f"discovery: directory unavailable ({exc}); keeping existing files", file=sys.stderr)
        return 0

    os.makedirs(args.out, exist_ok=True)
    today = fetched_at[:10]
    changes: list[list[str]] = []
    failures = 0
    for api in wanted:
        version, url = urls.get(api, (APIS[api], ""))
        if not url:
            print(f"discovery: {api} not in directory; skipped", file=sys.stderr)
            failures += 1
            continue
        try:
            doc = get(url, f"{api}.{version}.json")
        except RuntimeError as exc:
            print(f"discovery: {api}: {exc}; keeping existing file", file=sys.stderr)
            failures += 1
            continue
        new = trim(api, doc, url, fetched_at)
        path = os.path.join(args.out, f"{api}.json")
        old = None
        if os.path.exists(path):
            with open(path) as fh:
                old = json.load(fh)
        if old is not None and same_content(old, new):
            print(f"discovery: {api} {new['version']} rev {new['revision']}: unchanged ({len(new['methods'])} entries)")
            continue
        if old is not None:
            old_ids = {m["id"] for m in old.get("methods", [])}
            new_ids = {m["id"] for m in new["methods"]}
            changes += [[today, api, "method_added", i] for i in sorted(new_ids - old_ids)]
            changes += [[today, api, "method_removed", i] for i in sorted(old_ids - new_ids)]
        with open(path, "w") as fh:
            fh.write(dump(new))
        print(f"discovery: {api} {new['version']} rev {new['revision']}: wrote {len(new['methods'])} entries")
    append_rest_changes(args.rest_changes, changes)
    if failures == len(wanted):
        print("discovery: every API failed; nothing written", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
