#!/usr/bin/env python3
"""Check one or more mapping files before pushing them.

    python tools/check_mapping.py chat
    python tools/check_mapping.py docs sheets slides --live-raw /path/to/raw

Stricter than the daily build, because a mapping author wants to hear about a
typo in a tool name, a REST method without an entry, or a tool nobody mapped.

ERROR: malformed entry, unknown or absent REST method id, a tool name no endpoint
lists, wrong `endpoints:`, a live tool that is neither mapped nor explained.
Without errors it prints the totals per endpoint, as the build will count them.

Exit 0 when there is no ERROR, 1 otherwise. Needs PyYAML.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_coverage as bc  # noqa: E402


def check(product: str, mapping_dir: str, discovery_dir: str, live: dict) -> tuple[list[str], dict | None]:
    path = os.path.join(mapping_dir, f"{product}.yaml")
    if not os.path.exists(path):
        return [f"{path} does not exist"], None
    try:
        entries = bc.load_yaml(path)
    except bc.MappingError as exc:
        return [str(exc)], None
    errors = bc.mapping_problems(entries)
    if errors:
        return errors, None
    explained = entries.pop(bc.UNMAPPED_KEY, None) or {}
    api_info = bc.PRODUCTS[product]
    rest_ids = set()
    if api_info:
        rest_ids = {m["id"] for m in bc.load_json(os.path.join(discovery_dir, f"{api_info[0]}.json"))["methods"]}
    errors += [f"{i}: not a REST method in Discovery" for i in entries if i not in rest_ids]
    errors += [f"{i}: REST method has no entry" for i in sorted(rest_ids - set(entries))]

    per_ep = {ep: live["endpoints"][(product, ep)]["tools"] for ep in bc.ENDPOINTS}
    if api_info and product not in ("keep", "meet", "forms") and all(t is None for t in per_ep.values()):
        errors.append(f"no live tool list for {product} (use --live-raw)")
        return errors, None
    all_tools = set().union(*(t or {} for t in per_ep.values()))
    used = set()
    for mid, e in entries.items():
        for t in e.get("tools") or []:
            server = t.get("product", product)
            if server == product:
                used.add(t["tool"])
            listed = [ep for ep in bc.ENDPOINTS if t["tool"] in (live["endpoints"][(server, ep)]["tools"] or {})]
            if not listed:
                errors.append(f"{mid}: no {server} endpoint lists a tool called {t['tool']}")
                continue
            if t.get("endpoints") is not None and set(t["endpoints"]) != set(listed):
                errors.append(f"{mid}: {t['tool']} is listed on {listed}, not {t['endpoints']}")
    for name in sorted(all_tools - used - set(explained)):
        errors.append(f"tool {name}: no method maps to it and {bc.UNMAPPED_KEY} does not explain it")
    for name in explained:
        if name not in all_tools:
            errors.append(f"{bc.UNMAPPED_KEY}.{name}: no endpoint lists this tool")
        elif name in used:
            errors.append(f"{bc.UNMAPPED_KEY}.{name}: but a method maps to it")
    if errors:
        return errors, None
    rule = bc.load_yaml(os.path.join(mapping_dir, "_meta.yaml")).get("v1self_partial_results") or {}
    block = bc.count_block()
    for mid, e in entries.items():
        bc.add_counts(block, bc.judge(product, mid, e, live, rule, lambda *a: None))
    return [], block


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("products", nargs="*", help="default: every mapping file present")
    ap.add_argument("--mapping", default=os.path.join(bc.ROOT, "mapping"))
    ap.add_argument("--discovery", default=os.path.join(bc.ROOT, "data", "discovery"))
    ap.add_argument("--live", default=os.path.join(bc.ROOT, "data", "live"))
    ap.add_argument("--live-raw", default=None, help="folder of raw tool lists to use instead of <live>/raw")
    args = ap.parse_args(argv)
    products = args.products or [p for p in bc.PRODUCTS
                                 if os.path.exists(os.path.join(args.mapping, f"{p}.yaml"))]
    unknown = [p for p in products if p not in bc.PRODUCTS]
    if unknown:
        ap.error(f"unknown product {unknown}; known: {', '.join(bc.PRODUCTS)}")
    live = bc.load_live(args.live, args.live_raw)
    failed = False
    for product in products:
        errors, block = check(product, args.mapping, args.discovery, live)
        if errors:
            failed = True
            print(f"{product}: {len(errors)} error(s)")
            for e in errors:
                print(f"  ERROR {e}")
        else:
            parts = [f"{ep} {block['covered_' + ep]} covered / {block['partial_' + ep]} partial / "
                     f"{block['missing_' + ep]} missing" for ep in bc.ENDPOINTS]
            print(f"{product}: OK, {block['rest_methods']} methods; " + "; ".join(parts))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
