#!/usr/bin/env python3
"""Daily snapshot of the public `tools/list` of every Google Workspace MCP endpoint.

No authentication, no tool calls, no Workspace data: Google documents that
"All Google Workspace MCP servers allow unauthenticated tools/list requests by
design so MCP clients can discover available tools before sign-in"
(https://developers.google.com/workspace/guides/configure-mcp-servers).

Writes (contract plan-R0008, schema 1):
  data/live/<product>.<endpoint>.json       normalised snapshot: names, titles, annotations,
                                            input names, and hashes of the rest
  data/live/index.json                      one entry per probed product x endpoint
  data/changes.csv                          appended change rows
  data/live/raw/<product>.<endpoint>.json   JSON-RPC `result` as returned (pages merged).
                                            Local only: in .gitignore, never published, and
                                            no other script reads it. We do not republish
                                            Google's descriptions and schemas.

Usage:
  python tools/snapshot.py                  live run (one request per endpoint; one retry on
                                            failure, one confirmation before a removal)
  python tools/snapshot.py --replay DIR     use saved responses DIR/<file> instead of the network
                                            (DIR/tl-<hostprefix>-<endpoint>.json; missing file = 404)
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

TIMEOUT_S = 20
MAX_PAGES = 20
CONFIRM_WAIT_S = 20


class Response:
    def __init__(self, status: int | None, content_type: str, body: bytes, error: str | None = None):
        self.status = status
        self.content_type = content_type or ""
        self.body = body or b""
        self.error = error  # transport error text (timeout, DNS, ...)


def http_post(url: str, payload: dict) -> Response:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": common.USER_AGENT,
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return Response(resp.status, resp.headers.get("Content-Type", ""), resp.read())
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:  # pragma: no cover
            body = b""
        return Response(exc.code, exc.headers.get("Content-Type", "") if exc.headers else "", body)
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
        return Response(None, "", b"", error=f"{type(exc).__name__}: {exc}")


def post_with_retry(url: str, payload: dict, fetch=http_post, sleep=time.sleep) -> Response:
    resp = fetch(url, payload)
    if resp.status is None or resp.status == 429 or resp.status >= 500:
        sleep(3)
        resp = fetch(url, payload)
    return resp


def decode_sse(text: str) -> list:
    """Decode a text/event-stream body into the JSON messages of its `data:` fields."""
    messages, buf = [], []

    def flush():
        if buf:
            raw = "\n".join(buf)
            buf.clear()
            try:
                messages.append(json.loads(raw))
            except json.JSONDecodeError:
                pass

    for line in text.splitlines():
        if line == "":
            flush()
        elif line.startswith("data:"):
            value = line[5:]
            buf.append(value[1:] if value.startswith(" ") else value)
        # event:, id:, retry:, and ':' comments are ignored
    flush()
    return messages


def parse_message(resp: Response, request_id: int):
    """Return (message dict | None, problem str | None)."""
    text = resp.body.decode("utf-8", errors="replace")
    if "text/event-stream" in resp.content_type.lower():
        msgs = [m for m in decode_sse(text) if isinstance(m, dict)]
        for m in msgs:
            if m.get("id") == request_id and ("result" in m or "error" in m):
                return m, None
        for m in msgs:
            if "result" in m or "error" in m:
                return m, None
        return None, "event-stream without a JSON-RPC response"
    try:
        msg = json.loads(text)
    except json.JSONDecodeError:
        return None, "response is not JSON"
    if not isinstance(msg, dict):
        return None, "response is not a JSON object"
    return msg, None


def fetch_tools_list(url: str, fetch=http_post, sleep=time.sleep) -> dict:
    """Probe one endpoint. Returns a dict with status/http_status/result/error."""
    tools: list = []
    first_result: dict | None = None
    cursor = None
    seen_cursors = set()
    for page in range(1, MAX_PAGES + 1):
        payload = {"jsonrpc": "2.0", "id": page, "method": "tools/list"}
        if cursor is not None:
            payload["params"] = {"cursor": cursor}
        resp = post_with_retry(url, payload, fetch=fetch, sleep=sleep)
        if resp.status is None:
            return {"status": "error", "http_status": None, "error": resp.error or "no response"}
        if resp.status == 404:
            if page == 1:
                return {"status": "absent", "http_status": 404}
            return {"status": "error", "http_status": 404, "error": f"HTTP 404 on page {page}"}
        if resp.status != 200:
            return {"status": "error", "http_status": resp.status, "error": f"HTTP {resp.status}"}
        msg, problem = parse_message(resp, page)
        if problem:
            return {"status": "error", "http_status": 200, "error": problem}
        if "error" in msg:
            err = msg.get("error") or {}
            text = err.get("message") if isinstance(err, dict) else str(err)
            code = err.get("code") if isinstance(err, dict) else None
            return {"status": "error", "http_status": 200, "error": f"JSON-RPC error {code}: {text}"}
        result = msg.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
            return {"status": "error", "http_status": 200, "error": "result has no tools list"}
        if first_result is None:
            first_result = result
        tools.extend(result["tools"])
        cursor = result.get("nextCursor")
        if not cursor:
            break
        if cursor in seen_cursors:
            return {"status": "error", "http_status": 200, "error": "pagination cursor repeats"}
        seen_cursors.add(cursor)
    else:
        return {"status": "error", "http_status": 200, "error": f"more than {MAX_PAGES} pages"}

    merged = {k: v for k, v in first_result.items() if k not in ("tools", "nextCursor")}
    merged["tools"] = tools
    return {"status": "ok" if tools else "empty", "http_status": 200, "result": merged, "pages": page}


def loses_tools(old: dict | None, got: dict) -> bool:
    """True if the last good snapshot had an endpoint or a tool that this answer lacks."""
    if not old or old.get("status") not in ("ok", "empty") or got["status"] == "error":
        return False
    if got["status"] == "absent":
        return True
    now = {t.get("name") for t in got["result"]["tools"] if isinstance(t, dict)}
    return any(t["name"] not in now for t in old.get("tools") or [])


def replay_fetcher(directory: Path):
    """Fetcher that serves saved raw copies: <dir>/tl-<hostprefix>-<endpoint>.json."""
    def fetch(url: str, payload: dict) -> Response:
        host = url.split("/")[2]
        endpoint = url.rstrip("/").split("/")[-1]
        path = directory / f"tl-{host.split('.')[0]}-{endpoint}.json"
        if not path.exists():
            return Response(404, "text/html", b"<html>404</html>")
        body = path.read_bytes()
        if body.lstrip().startswith(b"<"):
            return Response(404, "text/html", body)
        ctype = "text/event-stream" if body.lstrip().startswith((b"event:", b"data:")) else "application/json"
        return Response(200, ctype, body)
    return fetch


def run(fetch=http_post, data_dir: Path | None = None, sleep=time.sleep, now=None) -> dict:
    data = Path(data_dir) if data_dir else common.DATA
    live, raw_dir = data / "live", data / "live" / "raw"
    changes_csv = data / "changes.csv"
    now = now or common.utc_now()
    fetched_at, date = common.iso(now), common.iso(now)[:10]

    existing_rows = common.read_changes(changes_csv)
    baselined = {(r["product"], r["endpoint"]) for r in existing_rows}
    index_entries, new_rows = [], []

    for spec in common.PRODUCTS:
        for endpoint in common.ENDPOINTS:
            product = spec["product"]
            url = common.endpoint_url(spec["host"], endpoint)
            stem = f"{product}.{endpoint}"
            norm_path, raw_path = live / f"{stem}.json", raw_dir / f"{stem}.json"
            old = common.read_json(norm_path)

            got = fetch_tools_list(url, fetch=fetch, sleep=sleep)
            if loses_tools(old, got):
                # A removal is the claim that matters most: ask once more before recording it.
                print(f"{stem}: tools missing compared with the last snapshot; asking once more")
                sleep(CONFIRM_WAIT_S)
                got = fetch_tools_list(url, fetch=fetch, sleep=sleep)
            status = got["status"]
            snap = {
                "schema": common.SCHEMA, "product": product, "endpoint": endpoint, "url": url,
                "fetched_at": fetched_at, "http_status": got.get("http_status"), "status": status,
            }
            if status in ("ok", "empty"):
                snap["tools"] = common.normalise_result(got["result"])
                snap["tool_count"] = len(snap["tools"])
            elif status == "absent":
                snap["tools"], snap["tool_count"] = [], 0
            else:
                snap["error"] = got.get("error")

            new_rows += common.diff_snapshots(old, snap, date, (product, endpoint) in baselined)

            entry = {"product": product, "endpoint": endpoint, "url": url, "status": status,
                     "http_status": got.get("http_status"), "documented": spec["documented"]}
            if status == "error":
                # keep the last good snapshot on disk; the index carries its tools
                entry["error"] = got.get("error")
                entry["tool_count"] = (old or {}).get("tool_count", 0)
                entry["tools"] = [t["name"] for t in (old or {}).get("tools") or []]
                entry["last_good_fetched_at"] = (old or {}).get("fetched_at")
                entry["last_good_status"] = (old or {}).get("status")
                if old is None:
                    # never seen before: write a placeholder so the endpoint is visible
                    common.write_json(norm_path, {**snap, "tools": [], "tool_count": 0})
            else:
                entry["tool_count"] = snap["tool_count"]
                entry["tools"] = [t["name"] for t in snap["tools"]]
                common.write_json(norm_path, snap)
                if status in ("ok", "empty"):
                    common.write_json(raw_path, got["result"])
                elif raw_path.exists():
                    raw_path.unlink()
            index_entries.append(entry)
            print(f"{stem:22} {status:7} http={got.get('http_status')} tools={entry['tool_count']}"
                  + (f"  ({got.get('error')})" if status == "error" else ""))

    common.write_json(live / "index.json", {"schema": common.SCHEMA, "fetched_at": fetched_at,
                                            "endpoints": index_entries})
    common.append_changes(new_rows, changes_csv)
    non_baseline = sum(1 for r in new_rows if r["change"] != "baseline")
    summary = {"rows": len(new_rows), "changes": non_baseline, "date": date,
               "errors": sum(1 for e in index_entries if e["status"] == "error")}
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"changes={non_baseline}\nrows={len(new_rows)}\ndate={date}\n")
    print(f"rows appended: {len(new_rows)} (non-baseline changes: {non_baseline}); errors: {summary['errors']}")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--replay", type=Path, help="directory of saved responses instead of the network")
    ap.add_argument("--data-dir", type=Path, help="output data directory (default: repo data/)")
    args = ap.parse_args(argv)
    fetch = replay_fetcher(args.replay) if args.replay else http_post
    summary = run(fetch=fetch, data_dir=args.data_dir, sleep=(lambda s: None) if args.replay else time.sleep)
    total = len(common.PRODUCTS) * len(common.ENDPOINTS)
    # Fail the job only if every single probe failed (network outage): partial errors are data.
    return 1 if summary["errors"] == total else 0


if __name__ == "__main__":
    sys.exit(main())
