#!/usr/bin/env python3
"""Compare Google's published tool reference with what the servers list today.

Reads one public docs page (https://developers.google.com/workspace/guides/mcp-server-tools)
and writes:
  data/docs/tool-reference.json   tool names per product and endpoint, as the page states them
  data/docs/docs-vs-live.json     tools in the docs but not live, and live but not in the docs

Only names, endpoints and the read/write label are kept, not Google's prose. `sha256` is
the hash of the article's visible text (the raw HTML changes on every request), so it
moves when the page's content moves.

If the page cannot be fetched or parsed, the last good tool-reference.json is kept and
the comparison is still made against it. Always exits 0: this check is secondary.

Usage: python tools/docs_ref.py [--html FILE] [--data-dir DIR]
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

DOCS_URL = "https://developers.google.com/workspace/guides/mcp-server-tools"
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class ReferencePage(HTMLParser):
    """Collects the article text and, per <h2 id=...>, the rows of tables whose
    first header cell is "Tool"."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0            # nesting depth inside div.devsite-article-body
        self.skip = 0
        self.text: list[str] = []
        self.section = None
        self.rows: list[tuple[str, list[str]]] = []
        self.header: list[str] = []
        self.cell: list[str] | None = None
        self.cells: list[str] = []
        self.cell_is_header = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.depth == 0:
            if tag == "div" and "devsite-article-body" in (attrs.get("class") or "").split():
                self.depth = 1
            return
        if tag not in VOID:
            self.depth += 1
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "h2":
            self.section = attrs.get("id")
        elif tag == "table":
            self.header = []
        elif tag == "tr":
            self.cells, self.cell_is_header = [], False
        elif tag in ("td", "th"):
            self.cell = []
            self.cell_is_header = tag == "th"

    def handle_endtag(self, tag):
        if self.depth == 0 or tag in VOID:
            return
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.cell is not None:
            self.cells.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.cells:
            if self.cell_is_header:
                self.header = self.cells
            elif self.header[:1] == ["Tool"]:
                self.rows.append((self.section, dict(zip(self.header, self.cells))))
            self.cells = []
        self.depth -= 1

    def handle_data(self, data):
        if self.depth == 0 or self.skip:
            return
        self.text.append(data)
        if self.cell is not None:
            self.cell.append(data)


def parse_page(html: str) -> dict:
    """{"products": {product: [{"name","access","endpoints"}]}, "sha256", "page_last_updated"}"""
    page = ReferencePage()
    page.feed(html)
    products: dict[str, list[dict]] = {}
    for section, row in page.rows:
        name = row.get("Tool", "")
        if not section or not TOOL_NAME.match(name):
            continue
        toolsets = row.get("Toolsets", "")
        endpoints = [e for e in common.ENDPOINTS if re.search(rf"/mcp/{e}(?![a-z0-9])", toolsets)]
        products.setdefault(section, []).append(
            {"name": name, "access": row.get("Access", ""), "endpoints": endpoints})
    for tools in products.values():
        tools.sort(key=lambda t: t["name"])
    updated = re.search(r"Last updated (\d{4}-\d{2}-\d{2})", html)
    return {
        "products": products,
        "sha256": common.sha256_text(" ".join("".join(page.text).split())),
        "page_last_updated": updated.group(1) if updated else None,
    }


def fetch_page(url: str = DOCS_URL) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": common.USER_AGENT, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def compare(reference: dict, index: dict) -> dict:
    documented = reference["products"]
    compared, not_on_page = [], []
    for entry in index["endpoints"]:
        product, endpoint = entry["product"], entry["endpoint"]
        if product not in documented:
            not_on_page.append({"product": product, "endpoint": endpoint, "live_status": entry["status"],
                                "live_tools": entry.get("tools") or []})
            continue
        docs_names = {t["name"] for t in documented[product] if endpoint in t["endpoints"]}
        live_names = set(entry.get("tools") or [])
        compared.append({
            "product": product, "endpoint": endpoint, "live_status": entry["status"],
            "docs_count": len(docs_names), "live_count": len(live_names),
            "in_docs_not_live": sorted(docs_names - live_names),
            "in_live_not_docs": sorted(live_names - docs_names),
        })
    probed = {e["product"] for e in index["endpoints"]}
    return {
        "schema": common.SCHEMA,
        "docs_url": reference["url"],
        "docs_fetched_at": reference["fetched_at"],
        "docs_page_last_updated": reference.get("page_last_updated"),
        "live_fetched_at": index["fetched_at"],
        "compared": compared,
        "not_on_page": not_on_page,
        "docs_products_not_probed": sorted(set(documented) - probed),
        "differences": sum(len(c["in_docs_not_live"]) + len(c["in_live_not_docs"]) for c in compared),
    }


def run(html: str | None = None, data_dir: Path | None = None) -> dict | None:
    data = Path(data_dir) if data_dir else common.DATA
    ref_path = data / "docs" / "tool-reference.json"
    reference = None
    try:
        parsed = parse_page(html if html is not None else fetch_page())
        if parsed["products"]:
            reference = {"schema": common.SCHEMA, "url": DOCS_URL,
                         "fetched_at": common.iso(common.utc_now()), **parsed}
            common.write_json(ref_path, reference)
        else:
            print("::warning::docs_ref: no tool tables found on the page; keeping the last copy")
    except Exception as exc:  # network or parser trouble must not stop the watch
        print(f"::warning::docs_ref: {type(exc).__name__}: {exc}; keeping the last copy")
    reference = reference or common.read_json(ref_path)
    index = common.read_json(data / "live" / "index.json")
    if not reference or not index:
        print("docs_ref: nothing to compare yet")
        return None
    result = compare(reference, index)
    common.write_json(data / "docs" / "docs-vs-live.json", result)
    print(f"docs_ref: {len(result['compared'])} endpoints compared, {result['differences']} differences")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--html", type=Path, help="parse a saved copy instead of fetching the page")
    ap.add_argument("--data-dir", type=Path)
    args = ap.parse_args(argv)
    run(html=args.html.read_text(encoding="utf-8") if args.html else None, data_dir=args.data_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
