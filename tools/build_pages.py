#!/usr/bin/env python3
"""Write the static pages: one per product, one per common question, one per compared project, their index, and the sitemap.

    python3 tools/build_pages.py --data data --out _site

--out is the assembled site (site/ already copied into it). Standard library only.

Every "yes", "no", name and count is computed from data/coverage.json, data/live/ and
data/compare/, so a page changes with the first check that sees a change. Fixed text is
limited to our remarks and to dated quotes from Google's public pages.

Two rules keep the pages and the data in step:
  * a mapped tool counts only where the live list has it today, even when
    coverage.json is a day older than the live list;
  * a live tool that nobody has mapped yet is named as "not reviewed", and turns
    a plain "No" into "Not that we know of".

Never printed: Google's tool descriptions and schemas (Google APIs Terms 5(e)),
nor the `source` field of coverage.json, which quotes them. The pages link to the
method's row on the main page for that.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import re
import sys
from datetime import date as Date
from pathlib import Path
from urllib.parse import quote

BASE = "https://smith-synapsis-ai.github.io/lab-p008-workspace-mcp-watch/"
REPO = "https://github.com/Smith-synapsis-ai/lab-p008-workspace-mcp-watch"
FORM = REPO + "/issues/new?template=mapping-correction.yml"
ELICIT = "https://developers.google.com/workspace/guides/mcp-elicitation"
TOOLREF = "https://developers.google.com/workspace/guides/mcp-server-tools"
SEARCH_THREADS = "https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/search_threads"
CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
SINCE = "2026-12-22"
QUOTED = "checked 22 December 2026"        # the day the Google quotes below were read
EPS = ("v1", "v1self")
# One stylesheet per kind of page (meter/ in this repository). It changes nothing on the page: jsDelivr counts its downloads.
# The tag never moves; a new set of files needs a new tag. media="print": the page does not wait for the file if jsDelivr is slow.
METER = "https://cdn.jsdelivr.net/gh/Smith-synapsis-ai/lab-p008-workspace-mcp-watch@meter-v1/meter/"
METER_KINDS = {"products": "product", "q": "question", "compare": "compare"}
MONTHS = ("January February March April May June July August September October November December").split()

# product -> (server name, API name, short name)
NAMES = {
    "gmail": ("Gmail MCP server", "Gmail API", "Gmail"),
    "drive": ("Google Drive MCP server", "Google Drive API", "Drive"),
    "calendar": ("Google Calendar MCP server", "Google Calendar API", "Calendar"),
    "chat": ("Google Chat MCP server", "Google Chat API", "Chat"),
    "docs": ("Google Docs MCP server", "Google Docs API", "Docs"),
    "sheets": ("Google Sheets MCP server", "Google Sheets API", "Sheets"),
    "slides": ("Google Slides MCP server", "Google Slides API", "Slides"),
    "tasks": ("Google Tasks MCP server", "Google Tasks API", "Tasks"),
    "people": ("People API MCP server (contacts)", "People API", "People (contacts)"),
    "keep": ("Google Keep MCP server", "Google Keep API", "Keep"),
    "meet": ("Google Meet MCP server", "Google Meet API", "Meet"),
    "forms": ("Google Forms MCP server", "Google Forms API", "Forms"),
    "search": ("Google Workspace Universal Search MCP server", None, "Universal search"),
    "classroom": ("Google Classroom MCP server", "Google Classroom API", "Classroom"),
}
PRODUCT_REMARKS = {
    "classroom": "Classroom is in Google's Developer Preview. Google documents tools for it, but the server lists none to a "
                 "caller that is not signed in, so an enrolled project may see more than we do. Its REST methods are not in our map.",
    "search": "Universal search is in Google's Developer Preview. It searches Drive, Gmail, Calendar and Chat with one query, "
              "and no single REST API does the same, so there is no method table.",
    "keep": "On 22 December 2026 Google's tool reference did not document this server. We asked it on 22 and 23 December 2026; the project stopped on 23 December 2026, and nothing is checked since.",
    "meet": "On 22 December 2026 Google's tool reference did not document this server. We asked it on 22 and 23 December 2026; the project stopped on 23 December 2026, and nothing is checked since.",
    "forms": "We asked the address where a Forms server would be on 22 and 23 December 2026; the project stopped on 23 December 2026, and nothing is checked since.",
    "docs": "Each `batchUpdate` request type counts as one method, because agents choose between them the way they choose between methods.",
    "sheets": "Each `batchUpdate` request type counts as one method, because agents choose between them the way they choose between methods.",
    "slides": "Each `batchUpdate` request type counts as one method, because agents choose between them the way they choose between methods.",
}
ONLY_WITHOUT_TOOLS = {"keep", "meet", "forms", "classroom"}      # remarks that stop being true once tools appear
CHIP = {"yes": ("covered", "✓ yes"), "partly": ("partial", "◐ partly"), "no": ("missing", "✗ no")}
STATUS_CHIP = {"covered": "✓ covered", "partial": "◐ partial", "missing": "✗ missing"}


# ------------------------------------------------------------------ small helpers

def esc(s) -> str:
    return html.escape(str(s), quote=True)


def prose(s) -> str:
    """Escape; `x` becomes code; [text](https://…) and [text](../…) become links."""
    out = []
    for i, part in enumerate(str(s or "").split("`")):
        if i % 2:
            out.append(f"<code>{esc(part)}</code>")
        else:
            out.append(re.sub(r"\[([^\]]+)\]\(((?:https://|\.\./|#)[^)\s]+)\)", r'<a href="\2">\1</a>', esc(part)))
    return "".join(out)


def plain(s) -> str:
    """The same text without markup, for <title>, <meta> and JSON-LD."""
    return re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", str(s or "")).replace("`", "")


def clip(s: str, n: int) -> str:
    s = plain(s)
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(" ,;:(") + "…"


def join(items, last="and") -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {last} " + items[-1] if items else ""


def codes(names) -> str:
    return join(f"`{n}`" for n in names)


def day(iso: str) -> str:
    y, m, d = iso[:10].split("-")
    return f"{int(d)} {MONTHS[int(m) - 1]} {y}"


def short_day(iso: str) -> str:
    d, m, y = day(iso).split()
    return f"{d} {m[:3]} {y}"


def n_of(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


# ------------------------------------------------------------------ the facts

class Facts:
    def __init__(self, data: Path):
        def load(p):
            return json.loads((data / p).read_text(encoding="utf-8"))
        self.cov, index = load("coverage.json"), load("live/index.json")
        self.fetched = index.get("fetched_at") or self.cov["live_fetched_at"]
        self.ep = {(e["product"], e["endpoint"]): e for e in index["endpoints"]}
        self.methods = {m["method_id"]: m for m in self.cov["methods"]}
        self.by_product: dict[str, list] = {}
        for m in self.cov["methods"]:
            self.by_product.setdefault(m["product"], []).append(m)
        self.products = [p for p in NAMES if any((p, e) in self.ep for e in EPS) or p in self.by_product]
        self.products += sorted({p for p, _ in self.ep} - set(self.products))
        self.inputs = {}
        for (p, e) in self.ep:
            f = data / "live" / f"{p}.{e}.json"
            for t in (json.loads(f.read_text(encoding="utf-8")).get("tools") or []) if f.exists() else []:
                self.inputs[(p, e, t["name"])] = t.get("input_properties") or []
        self.maps_to = {(t["product"], t["name"]): t.get("maps_to") or [] for t in self.cov["tools"]}
        self.explained = {(t["product"], t["name"]): t.get("explanation") for t in self.cov.get("unmapped_tools", [])}

    def name(self, p, i=0):
        t = p.title()
        return NAMES.get(p, (f"Google {t} MCP server", f"Google {t} API", t))[i]

    def status(self, p, e) -> str:
        return self.ep.get((p, e), {}).get("status", "absent")

    def tools(self, p, e) -> list[str]:
        """Listed tools; on a day the endpoint fails, index.json carries the last good list."""
        return self.ep.get((p, e), {}).get("tools") or []

    def url(self, p, e="v1") -> str:
        return self.ep.get((p, e), {}).get("url", "")

    def new_tools(self, p) -> list[str]:
        """Live tools that no reviewed mapping names or explains yet."""
        return sorted(t for t in set(self.tools(p, "v1")) | set(self.tools(p, "v1self"))
                      if not self.maps_to.get((p, t)) and not self.explained.get((p, t)))

    def method_status(self, m: dict, e: str) -> str:
        s = m["status_" + e]
        return s if s == "missing" or self.method_tools(m, e) else "missing"

    def method_tools(self, m: dict, e: str) -> list[str]:
        return [t["name"] for t in m["tools"] if t["name"] in self.tools(t["product"], e)]

    def counts(self, p, e) -> dict:
        c = {"covered": 0, "partial": 0, "missing": 0}
        for m in self.by_product.get(p, []):
            c[self.method_status(m, e)] += 1
        return c

    def endpoint_phrase(self, p, e) -> str:
        s, n = self.status(p, e), len(self.tools(p, e))
        path = f"`/mcp/{e}`"
        if s == "absent":
            return f"there is no {path} endpoint"
        if s == "error":
            return f"{path} could not be read at the last check ({n_of(n, 'tool')} the time before)"
        return f"{path} lists {n_of(n, 'tool') if n else 'no tools'}"

    def failed(self, products) -> str:
        bad = [f"{self.name(p, 2)} `/mcp/{e}`" for p in products for e in EPS if self.status(p, e) == "error"]
        return f"The last check could not read {join(bad)}, so this page uses the last good answer from there." if bad else ""


# ------------------------------------------------------------------ question parts

def part(t, product=None, tool=None, inp=None, method=None, note=None, main=True):
    """One action. `t` is an infinitive ("send a new email"). Judged from a tool
    (and one of its inputs) or from a reviewed REST method."""
    return {"t": t, "product": product, "tool": tool, "input": inp, "method": method, "note": note, "main": main}


def verdict(f: Facts, p: dict, e: str) -> tuple[str, list[str]]:
    if p["method"]:
        m = f.methods.get(p["method"])
        if not m:
            return "no", []
        return {"covered": "yes", "partial": "partly", "missing": "no"}[f.method_status(m, e)], f.method_tools(m, e)
    there = p["tool"] in f.tools(p["product"], e)
    if there and p["input"]:
        there = p["input"] in f.inputs.get((p["product"], e, p["tool"]), [])
    return ("yes", [p["tool"]]) if there else ("no", [])


def answer(f: Facts, server: str, products, parts) -> tuple[str, str]:
    """(short answer for the title, first sentences) from the main parts."""
    main = [p for p in parts if p["main"]]
    seen = {e: [(p, *verdict(f, p, e)) for p in main] for e in EPS}
    can = {e: [x for x in seen[e] if x[1] != "no"] for e in EPS}
    cannot = {e: [x[0]["t"] for x in seen[e] if x[1] == "no"] for e in EPS}

    def able(e):
        return join(f"{p['t']} ({codes(tools)}{', with limits' if v == 'partly' else ''})" for p, v, tools in can[e])

    def but(e):
        return f", but it has no tool to {join(cannot[e], 'or')}" if cannot[e] else ""

    fresh = sorted({t for p in products for t in f.new_tools(p)})
    lists = "list" if server.endswith("servers") else "lists"
    if not can["v1"] and not can["v1self"]:
        head = "Not that we know of" if fresh else "No"
        text = f"{head}. {server} {lists} no tool to {join([p['t'] for p in main], 'or')}, on either endpoint."
        if fresh:
            text += f" It does list tools we have not reviewed yet, so check those first: {codes(fresh)}."
        return head, text
    same = [(x[0]["t"], x[1], x[2]) for x in seen["v1"]] == [(x[0]["t"], x[1], x[2]) for x in seen["v1self"]]
    if same:
        short = "Partly" if cannot["v1"] else "Yes"
        return short, f"{short}. On both endpoints, `/mcp/v1` and `/mcp/v1self`, {server} can {able('v1')}{but('v1')}."
    if not can["v1"]:
        short = "On v1self only"
        return short, f"Only on `/mcp/v1self`. There, {server} can {able('v1self')}{but('v1self')}. `/mcp/v1` lists no tool for it."
    if not can["v1self"]:
        short = "Partly, on v1 only" if cannot["v1"] else "Yes, on v1 only"
        lead = "Partly, and only" if cannot["v1"] else "Yes, but only"
        none = "a tool for any of this" if len(main) > 1 else "a tool for this"
        return short, f"{lead} on the `/mcp/v1` endpoint. There, {server} can {able('v1')}{but('v1')}. `/mcp/v1self` does not list {none}."
    short = "Partly" if cannot["v1"] else "Yes, with less on v1self"
    return short, (f"{'Partly' if cannot['v1'] else 'Yes'}. On `/mcp/v1`, {server} can {able('v1')}{but('v1')}. "
                   f"On `/mcp/v1self` it can {able('v1self')}{but('v1self')}.")


def any_tool(f, p, *names) -> bool:
    return any(n in f.tools(p, e) for n in names for e in EPS)


# ------------------------------------------------------------------ the questions
# Each: slug, q (H1), product pages it belongs to, parts, asked (public threads),
# and `more(f)`: extra paragraphs, each guarded by the fact it depends on.
# Questions without parts have `lead(f) -> (short, text)` and `table(f) -> html`.

CRAFT = "https://github.com/craft-ai-agents/craft-agents-oss/issues/1192"
AGENTS = "https://github.com/fazer-ai/agents/issues/2071"
APPROVAL_TRASH = (f"Google says: \"Moving items to the trash always requires per-call confirmation\" ([approvals page]({ELICIT}), {QUOTED}). "
                  "So an app that cannot show the approval form cannot complete a trash call on either endpoint, even though the tool is listed.")


def more_send(f):
    out = []
    if any_tool(f, "gmail", "send_message"):
        out.append(f"Google asks the user to approve messages to other people. By its [approvals page]({ELICIT}) ({QUOTED}), a message sent only to your "
                   "own address runs without confirmation, and an administrator can allow, require approval for, or block the rest.")
    if "create_draft" in f.tools("gmail", "v1self") and "send_message" not in f.tools("gmail", "v1self"):
        out.append("For an agent that runs unattended on `/mcp/v1self`, the listed route is `create_draft`: the agent writes the draft and a person sends it.")
    return out


def more_clean(f):
    out = [APPROVAL_TRASH] if any_tool(f, "gmail", "trash_message", "trash_thread") else []
    if any_tool(f, "gmail", "unlabel_thread"):
        out.append(f"Archiving in Gmail means removing the INBOX label. One user reports that `/mcp/v1self` refused archive calls too, from an app without "
                   f"the approval form ([craft-agents-oss#1192]({CRAFT})). We have not tested it.")
    out.append(f"Google also says \"permanent deletion is blocked for third-party agents\" (same [approvals page]({ELICIT})).")
    return out


def more_attach(f):
    out = ["Google's own advice is the REST API. Its [Gmail release notes](https://developers.google.com/workspace/gmail/release-notes) of 1 December 2026 say: "
           "\"use the Gmail API users.messages.attachments.get method to get message attachments\". The same note ended `RAW` format for messages with attachments."]
    if any_tool(f, "gmail", "get_message"):
        out.append("`get_message` tells you that an attachment exists, with its name and type, but not what is in it. One project plans an Apps Script that copies attachments "
                   "to Drive, where the Drive tools can read them ([brain-kit#6439](https://github.com/schlessera/brain-kit/issues/6439)).")
    out.append("Before you build on the REST call: from 1 February 2027 Google's rules for external agents that call the REST APIs change. [The main page quotes them](../../#rules).")
    return out


def more_move(f):
    if not any_tool(f, "drive", "update_file"):
        return []
    return ["If the call fails with \"The request's OAuth scopes do not allow updating this file\", the tool is there but the access is not. "
            "[Google's page for update_file](https://developers.google.com/workspace/drive/api/reference/mcp/tools_list/update_file) accepts the full `drive` scope or `drive.file`, "
            "while its [setup guide](https://developers.google.com/workspace/drive/api/guides/configure-mcp-server) tells developers to add only `drive.readonly` and `drive.file`. "
            f"The `drive.file` scope reaches only files the app created, or files the user opened with it or shared with it. {cap(QUOTED)}.",
            "Changing a file that is shared with other people needs the user's approval by default, on both endpoints.", APPROVAL_TRASH]


def more_share(f):
    if not any_tool(f, "drive", "share_file"):
        return []
    return [f"Sharing is a call that Google asks the user to approve by default: \"Actions that send messages, share content, or modify shared resources ask for approval\" "
            f"([approvals page]({ELICIT}), {QUOTED}, on personal accounts; Workspace administrators can set their own rule)."]


def more_download(f):
    return ["The tool returns the content as base64 inside the answer, so a large file fills the model's context unless your code takes it out first.",
            "Google's schema does not list the allowed export types. PDF and DOCX are normal types for the Drive REST API, but we have not tested them on the MCP server.",
            "For text only, `read_file_content` may be enough."] if any_tool(f, "drive", "download_file_content") else []


def more_calendar(f):
    out = []
    if any_tool(f, "calendar", "create_event"):
        out.append(f"Google asks for approval when an event involves other people; its [approvals page]({ELICIT}) ({QUOTED}) names inviting external guests. An app without "
                   f"the approval form is refused. User reports differ. One user saw every `create_event` call refused on `/mcp/v1self` ([craft-agents-oss#1192]({CRAFT})). "
                   "Another tested it with two accounts: events without guests worked on a private calendar, events with an outside guest were refused, "
                   f"and on a calendar shared with the whole organization every write was refused ([agents#2071]({AGENTS})). In that test an administrator's "
                   "allow rule lifted the refusals on the shared calendar. We have not tested it.")
    return out


def more_sheets(f):
    c = {e: {"covered": 0, "partial": 0, "missing": 0} for e in EPS}
    for m in f.by_product.get("sheets", []):
        if "batchUpdate#" in m["method_id"]:
            for e in EPS:
                c[e][f.method_status(m, e)] += 1
    out = ["By request type: " + "; ".join(f"on `/mcp/{e}`, {c[e]['covered']} of {sum(c[e].values())} `batchUpdate` request types are covered, {c[e]['partial']} "
                                           f"partial and {c[e]['missing']} missing" for e in EPS) + ". The [Sheets page](../../products/sheets/) lists them all."]
    if any_tool(f, "sheets", "append_values"):
        out.append("A shared spreadsheet is different from your own: Google asks the user to approve edits to shared files. People see this as error -32021 on shared "
                   "sheets while their own sheets work ([archestra#12403](https://github.com/archestra-ai/archestra/issues/12403)). "
                   "See [what that error means](../google-mcp-error-32021-requires-user-confirmation/).")
    return out


def more_sync(f):
    return ["Without these, an agent has to list or search again and compare. Each call counts against your quota, and \"some MCP tools count as multiple requests "
            f"because they make multiple API calls\" ([Usage tiers and quotas](https://developers.google.com/workspace/guides/quota-usage-tiers), {QUOTED})."]


def split_endpoints(f):
    """[(product, only on v1, only on v1self)] for products with both endpoints."""
    rows = []
    for p in f.products:
        a, b = f.tools(p, "v1"), f.tools(p, "v1self")
        if f.status(p, "v1self") == "absent" or f.status(p, "v1") == "absent":
            continue
        rows.append((p, [t for t in a if t not in b], [t for t in b if t not in a]))
    return rows


def totals(f):
    return {e: sum(len(f.tools(p, e)) for p in f.products) for e in EPS}


def lead_v1self(f):
    t, rows = totals(f), split_endpoints(f)
    only = sum(len(r[1]) for r in rows)
    lead = (f"`/mcp/v1` is Google's full endpoint, for apps that can show the user an approval form; `/mcp/v1self` is the fallback for apps that cannot. "
            f"Across all products, `/mcp/v1` lists {n_of(t['v1'], 'tool')} and `/mcp/v1self` lists {t['v1self']}. ")
    if only:
        lead += f"Where a product has both, {n_of(only, 'tool')} {'is' if only == 1 else 'are'} only on `/mcp/v1`."
    else:
        lead += "Where a product has both, they list the same tools."
    return f"{t['v1']} vs {t['v1self']} tools", lead


def table_diff(f):
    out = []
    for p, a, b in split_endpoints(f):
        if a or b:
            out.append(f'<tr><th scope="row" data-label="Product"><a href="../../products/{p}/">{esc(f.name(p, 2))}</a></th>'
                       f'<td data-label="Only on v1">{prose(codes(a) or "none")}</td><td data-label="Only on v1self">{prose(codes(b) or "none")}</td></tr>')
    same = [f.name(p, 2) for p, a, b in split_endpoints(f) if not a and not b and f.tools(p, "v1")]
    alone = [f.name(p, 2) for p in f.products if f.tools(p, "v1") and f.status(p, "v1self") == "absent"]
    html_ = table("diff", ["Product", "Only on v1", "Only on v1self"], out) if out else "<p>No differences at the last check.</p>"
    if same:
        html_ += f"<p>The same tools on both endpoints: {esc(join(same))}.</p>"
    if alone:
        html_ += f"<p>No <code>v1self</code> endpoint at all: {esc(join(alone))}.</p>"
    return html_


def more_v1self(f):
    return [f"Google's words ([tool reference]({TOOLREF}), {QUOTED}): v1 \"Exposes all tools for the server, including actions that require user confirmation through MCP form elicitation\"; "
            "v1self \"Omits tools that always require interactive approval under default policy. List and search tools on this endpoint return only items accessible without approval.\"",
            f"For agents with nobody watching: \"If the agent can't interact with users, connect to the limited /mcp/v1self fallback endpoint.\" ([approvals page]({ELICIT}))",
            "`/mcp/v1self` is not approval-free. \"Specific calls might still require form elicitation depending on policy and target resources\", for example an edit to a shared file. "
            "Such a call is refused with [error -32021](../google-mcp-error-32021-requires-user-confirmation/)."]


def lead_32021(f):
    # All products, also those with no v1self endpoint (split_endpoints leaves them out).
    only = sum(len(set(f.tools(p, "v1")) - set(f.tools(p, "v1self"))) for p in f.products)
    alone = [f.name(p, 2) for p in f.products if f.tools(p, "v1") and f.status(p, "v1self") == "absent"]
    among = f", among them all those of {join(alone)}, which {'has' if len(alone) == 1 else 'have'} no `/mcp/v1self` endpoint" if alone else ""
    return "", (
        "Google's Workspace MCP servers return this error when a call needs the user's approval and your MCP client did not say that it supports form elicitation. "
        "It is not a sign-in problem. Fix the client, or make a call that needs no approval. Moving to `/mcp/v1self` does not remove the error for every call"
        + (f", and {n_of(only, 'tool')} on `/mcp/v1` {'is' if only == 1 else 'are'} not listed there{among}." if only else "."))


def more_32021(f):
    return ["The full message is: \"Action could not be completed. This action requires user confirmation, which this client does not support. Use a client that supports form elicitation to perform this action.\"",
            f"Google documents it as `MissingRequiredClientCapability`: \"If a client calls a tool in a way that requires user approval on either endpoint without declaring form "
            f"elicitation support, the server blocks the call\" ([approvals page]({ELICIT}), {QUOTED}).",
            "What to do, in this order:",
            ["If you use a ready-made app, look for an update: the app has to support MCP form elicitation.",
             "If a gateway or proxy sits between your app and Google, check that it passes the elicitation capability on; several projects found the fault there.",
             "If you write the client, declare `elicitation` with `form` in the "
            "capabilities you send with each call (`io.modelcontextprotocol/clientCapabilities` in `params._meta`), show the form, then send the call again with the user's choice.",
             "If no person is there to approve, use `/mcp/v1self` and "
            "only calls that need no approval, or ask the Workspace administrator to allow the category."],
            "Calls that need approval by default, from the same page: messages and invitations to other people, sharing, edits to shared files, and every move to the trash. "
            "Creating a draft or editing your own unshared file needs none. In a Workspace account, reading items from outside the organization needs approval too.",
            "The tools below are listed on one endpoint only. Google's words on `/mcp/v1self`: \"Omits tools that always require approval under default policy, and exposes only tools that are useful without form elicitation\"."]


def lead_dpp(f):
    where = [f"`/mcp/{e}`" for e in EPS if "search_threads" in f.tools("gmail", e)]
    listed = f" `search_threads` is listed on {join(where)}, so the tool itself is there." if where else " `search_threads` is no longer listed at all."
    return "", ("Most likely your MCP client does not support Google's approval form (form elicitation), so Google leaves out the mail it would have asked the user about. "
                   f"Google's [reference]({SEARCH_THREADS}) defines the code as \"Filtered by an enterprise Data Loss Prevention (DLP) or admin data-access policy\" "
                   f"({QUOTED}). Several users who tested it conclude that the missing approval form is the trigger. If your client does show the form, "
                   "ask your Workspace administrator about DLP rules." + listed)


def more_dpp(f):
    return [f"What Google does say ([approvals page]({ELICIT}), {QUOTED}): in a Workspace account, reading email \"owned or shared by accounts outside the organization\" needs the user's approval by default. "
            "On `/mcp/v1self`, search tools \"return only the subset of results accessible without approval\". For personal accounts it says that clients without the form can search "
            "\"without results being withheld\". If you see the code on a personal account, that sentence is worth quoting in a bug report to Google.",
            "What users report, not tested by us: the view `THREAD_VIEW_IDS_ONLY` still returns thread IDs; mail you sent yourself still shows; switching to `/mcp/v1self` did not help; "
            "the same account and query worked from another client.",
            "What helps: a client that declares form elicitation and shows the form ([how](../google-mcp-error-32021-requires-user-confirmation/)), or a Workspace administrator who sets "
            "\"External data access\" to Allow for external agents (Admin console, AI and agents, Agent access controls)."]


def table_dpp(f):
    rows = []
    for t in ("search_threads", "get_thread", "get_message"):
        cells = "".join(f'<td data-label="{e}">{chip("yes" if t in f.tools("gmail", e) else "no")}</td>' for e in EPS)
        views = ", ".join(f"<code>{esc(i)}</code>" for i in f.inputs.get(("gmail", "v1", t), []))
        rows.append(f'<tr><th scope="row" data-label="Tool"><code>{t}</code></th>{cells}<td data-label="Inputs">{views or "none"}</td></tr>')
    return table("tools", ["Tool", "Listed on v1", "Listed on v1self", "Inputs"], rows)


def lead_missing(f):
    bits, any_tools = [], False
    for p in ("keep", "meet", "forms"):
        n = max(len(f.tools(p, e)) for e in EPS)
        any_tools |= n > 0
        if n:
            bits.append(f"{f.name(p, 2)} now lists {n_of(n, 'tool')} ({codes(sorted(set(f.tools(p, 'v1')) | set(f.tools(p, 'v1self'))))})")
        elif all(f.status(p, e) == "absent" for e in EPS):
            bits.append(f"for {f.name(p, 2)} we found no server")
        else:
            bits.append(f"the {f.name(p, 2)} server answers but lists no tools")
    short = "Partly" if any_tools else "No"
    return short, f"{short if any_tools else 'No, not one you can use'}. At the last check, {join(bits)}."


def table_missing(f):
    rows = []
    for p in ("keep", "meet", "forms"):
        cells = "".join(f'<td data-label="{e}">{prose(f.endpoint_phrase(p, e))}</td>' for e in EPS)
        c = f.counts(p, "v1")
        rows.append(f'<tr><th scope="row" data-label="Product"><a href="../../products/{p}/">{esc(f.name(p, 2))}</a></th>{cells}'
                    f'<td data-label="REST methods">{sum(c.values())}, of which {c["covered"] + c["partial"]} with a tool</td></tr>')
    return table("tools", ["Product", "v1", "v1self", "REST methods"], rows)


def more_missing(f):
    out = []
    m = f.methods.get("forms.forms.create")
    if m and any(f.method_tools(m, e) for e in EPS):
        out.append("The Drive server can make an empty form (`create_file`), but nothing can add questions to it or read the answers.")
    out.append("The REST APIs for Keep, Meet and Forms still exist. Whether your agent may use them after 1 February 2027 depends on Google's rules, which "
               "[the main page quotes](../../#rules). We checked these servers on 22 and 23 December 2026; the project stopped on 23 December 2026, and nothing is checked since. A new tool seen by a check goes into the [change feed](../../data/feed.xml).")
    return out


def lead_tools(f):
    t = totals(f)
    top = [f"{f.name(p, 2)} {len(f.tools(p, 'v1'))}" for p in f.products if f.tools(p, "v1")]
    return f"{t['v1']} tools", (f"At the last check, Google's Workspace MCP servers listed {n_of(t['v1'], 'tool')} on `/mcp/v1` and {t['v1self']} on `/mcp/v1self`. "
                                f"By product on `/mcp/v1`: {join(top)}.")


def table_tools(f):
    out = []
    for p in f.products:
        a, b = f.tools(p, "v1"), f.tools(p, "v1self")
        both = [t for t in a if t in b]
        lines = [f"<p>{prose(cap(f.endpoint_phrase(p, 'v1')) + '; ' + f.endpoint_phrase(p, 'v1self') + '.')} <a href=\"../../products/{p}/\">Inputs, and the REST methods each tool covers</a>.</p>"]
        for label, names in (("On both endpoints", both), ("Only on v1", [t for t in a if t not in b]), ("Only on v1self", [t for t in b if t not in a])):
            if names:
                lines.append(f"<p>{label}: {prose(codes(names))}.</p>")
        out.append(f'<h3 id="{esc(p)}">{esc(f.name(p, 2))}</h3>' + "".join(lines))
    return "".join(out)


def cap(s):
    return s[:1].upper() + s[1:]


QUESTIONS = [
    {"slug": "gmail-mcp-server-send-email", "q": "Can the Gmail MCP server send email?", "products": ["gmail"], "more": more_send,
     "parts": [part("send a new email", "gmail", "send_message"), part("reply", "gmail", "reply"), part("forward", "gmail", "forward"),
               part("send a draft that already exists", method="gmail.users.drafts.send", main=False),
               part("write a draft for a person to send", method="gmail.users.drafts.create", main=False)],
     "asked": [("google_workspace_mcp#1434", "https://github.com/taylorwilsdon/google_workspace_mcp/issues/1434"),
               ("email-agent#9", "https://github.com/prnvjn/email-agent/issues/9")]},
    {"slug": "gmail-mcp-server-archive-trash-delete-email", "q": "Can the Gmail MCP server archive, trash or delete email?", "products": ["gmail"], "more": more_clean,
     "parts": [part("archive a thread", "gmail", "unlabel_thread", note="Remove the INBOX label."),
               part("move a message to the trash", method="gmail.users.messages.trash"),
               part("delete a message permanently", method="gmail.users.messages.delete"),
               part("add a label", "gmail", "label_thread", main=False),
               part("take a message out of the trash", method="gmail.users.messages.untrash", main=False)],
     "asked": [("craft-agents-oss#1192", CRAFT)]},
    {"slug": "gmail-mcp-server-download-attachments", "q": "Can the Gmail MCP server download attachments?", "products": ["gmail"], "more": more_attach,
     "parts": [part("download an attachment", method="gmail.users.messages.attachments.get"),
               part("read a message and the names of its attachments", method="gmail.users.messages.get", main=False),
               part("send a new email with an attachment", "gmail", "send_message", "attachments", main=False)],
     "asked": [("claude-ai-mcp#819", "https://github.com/anthropics/claude-ai-mcp/issues/819"), ("brain-kit#6439", "https://github.com/schlessera/brain-kit/issues/6439")]},
    {"slug": "google-drive-mcp-server-move-rename-file", "q": "Can the Google Drive MCP server move or rename a file?", "products": ["drive"], "more": more_move,
     "parts": [part("move a file to another folder", "drive", "update_file", "parentId"), part("rename a file", "drive", "update_file", "title"),
               part("move a file to the trash", "drive", "trash_file", note="Google asks the user to approve every one of these calls.", main=False), part("delete a file permanently", method="drive.files.delete", main=False),
               part("copy a file", method="drive.files.copy", main=False)],
     "asked": [("claude-ai-mcp#1357", "https://github.com/anthropics/claude-ai-mcp/issues/1357")]},
    {"slug": "google-drive-mcp-server-share-file", "q": "Can the Google Drive MCP server share a file?", "products": ["drive"], "more": more_share,
     "parts": [part("share a file with a person, a group or a link", method="drive.permissions.create"),
               part("see who has access", method="drive.permissions.list", main=False), part("remove someone's access", method="drive.permissions.delete", main=False)],
     "asked": [("brain-kit#6440", "https://github.com/schlessera/brain-kit/issues/6440")]},
    {"slug": "google-drive-mcp-server-download-export-file", "q": "Can the Google Drive MCP server download or export a file?", "products": ["drive"], "more": more_download,
     "parts": [part("download a file", "drive", "download_file_content"),
               part("export a Google Doc, Sheet or Slides file to another format", "drive", "download_file_content", "exportMimeType"),
               part("read a file's metadata", method="drive.files.get", main=False),
               part("upload a new version of a file", "drive", "upload_file_revision", main=False)],
     "asked": [("agents#2072", "https://github.com/fazer-ai/agents/issues/2072"), ("agent-content-studio#37", "https://github.com/nathanvale/agent-content-studio/issues/37")]},
    {"slug": "google-calendar-mcp-server-create-delete-events", "q": "Can the Google Calendar MCP server create, change and delete events?", "products": ["calendar"], "more": more_calendar,
     "parts": [part("create an event", method="calendar.events.insert"), part("change an event", method="calendar.events.patch"),
               part("delete an event", method="calendar.events.delete"), part("create a new calendar", method="calendar.calendars.insert", main=False),
               part("share a calendar", method="calendar.acl.insert", main=False)],
     "asked": [("agents#2071", "https://github.com/fazer-ai/agents/issues/2071"), ("craft-agents-oss#1192", CRAFT)]},
    {"slug": "google-sheets-mcp-server-batchupdate-append-rows", "q": "Does the Google Sheets MCP server support batchUpdate and appending rows?", "products": ["sheets"], "more": more_sheets,
     "parts": [part("run a batchUpdate", method="sheets.spreadsheets.batchUpdate"), part("append rows", method="sheets.spreadsheets.values.append"),
               part("write values to a range", method="sheets.spreadsheets.values.update", main=False),
               part("choose how input is parsed (valueInputOption)", "sheets", "update_values", "valueInputOption", main=False),
               part("create a new spreadsheet", method="sheets.spreadsheets.create", main=False)],
     "asked": [("agents#2072", "https://github.com/fazer-ai/agents/issues/2072"), ("google-mcp-suite#242", "https://github.com/simiancraft/google-mcp-suite/issues/242")]},
    {"slug": "google-workspace-mcp-push-notifications-incremental-sync", "q": "Do Google's Workspace MCP servers support push notifications or incremental sync?",
     "products": ["gmail", "calendar", "drive"], "server": "Google's Workspace MCP servers", "more": more_sync,
     "parts": [part("get Gmail push notifications", method="gmail.users.watch"), part("read Gmail history since the last sync", method="gmail.users.history.list"),
               part("get Calendar push notifications", method="calendar.events.watch"), part("get Drive push notifications", method="drive.changes.watch"),
               part("list Drive changes", method="drive.changes.list")],
     "asked": [("memogarden#33", "https://github.com/memogarden/memogarden/issues/33"), ("second-brain#41", "https://github.com/hyperlapse122/second-brain/issues/41")]},
    {"slug": "google-workspace-mcp-v1-vs-v1self", "q": "What is the difference between /mcp/v1 and /mcp/v1self?", "products": [], "all": True, "lead": lead_v1self, "table": table_diff, "more": more_v1self,
     "table_h": "Tools listed on one endpoint only",
     "asked": [("agents#2071", "https://github.com/fazer-ai/agents/issues/2071"), ("email-agent#9", "https://github.com/prnvjn/email-agent/issues/9")]},
    {"slug": "google-mcp-error-32021-requires-user-confirmation", "title": "Google MCP error -32021 \"requires user confirmation, which this client does not support\": what it means", "q": "Error -32021: \"This action requires user confirmation, which this client does not support\"",
     "products": [], "all": True, "lead": lead_32021, "table": table_diff, "more": more_32021, "table_h": "Tools listed on one endpoint only",
     "asked": [("archestra#12403", "https://github.com/archestra-ai/archestra/issues/12403"), ("obot#8703", "https://github.com/obot-platform/obot/issues/8703"),
               ("paperclip#24507", "https://github.com/paperclipai/paperclip/issues/24507"), ("claude-code#113390", "https://github.com/anthropics/claude-code/issues/113390"),
               ("craft-agents-oss#1192", CRAFT)]},
    {"slug": "gmail-mcp-data-protection-policy-omitted-content", "title": "Gmail MCP returns no threads, only DATA_PROTECTION_POLICY: why, and what helps", "q": "Why does Gmail MCP search_threads return no threads, only \"DATA_PROTECTION_POLICY\"?",
     "products": ["gmail"], "lead": lead_dpp, "table": table_dpp, "more": more_dpp, "table_h": "The Gmail tools that read mail",
     "asked": [("thunderbolt#1777", "https://github.com/thunderbird/thunderbolt/issues/1777"), ("openbot#25589", "https://github.com/openbot-hub/openbot/issues/25589"),
               ("happy-agent#196", "https://github.com/slopus/happy-agent/issues/196")]},
    {"slug": "google-keep-meet-forms-mcp-server", "q": "Is there a Google Keep, Meet or Forms MCP server?", "products": ["keep", "meet", "forms"],
     "lead": lead_missing, "table": table_missing, "more": more_missing, "table_h": "What each server answers", "asked": []},
    {"slug": "google-workspace-mcp-server-tools-list", "q": "Google Workspace MCP servers: the full list of tools", "products": [], "all": True, "lead": lead_tools, "table": table_tools,
     "more": lambda f: [f"Google keeps its own list on its [tool reference page]({TOOLREF}). This one is read from the servers themselves, so it also shows what is live but not documented."],
     "table_h": "Tools by product", "asked": [("csa-google-workspace#541", "https://github.com/CloudSecurityAlliance/csa-google-workspace/issues/541")]},
]


# ------------------------------------------------------------------ html

def chip(v) -> str:
    cls, text = CHIP[v]
    return f'<span class="chip s-{cls}">{text}</span>'


def table(cls, heads, rows) -> str:
    return (f'<div class="scroll"><table class="{cls}"><thead><tr>' + "".join(f'<th scope="col">{esc(h)}</th>' for h in heads)
            + "</tr></thead><tbody>" + "\n".join(rows) + "</tbody></table></div>")


def jsonld(obj) -> str:
    text = json.dumps(obj, ensure_ascii=False, indent=1).replace("<", "\\u003c")
    return f'<script type="application/ld+json">\n{text}\n</script>'


ORG = {"@type": "Organization", "name": "Synapsis Analytics", "url": "https://www.synapsis-analytics.com/",
       "description": "The data is collected and maintained by Smith, an AI agent run by Synapsis Analytics."}
TECHNIQUE = ("At each check, one tools/list request to each of Google's Workspace MCP endpoints, compared with the REST methods in Google's Discovery documents "
             "through a reviewed mapping file. The data was checked on 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026.")


def dataset(f, name, description, url, keywords, **extra) -> dict:
    return {"@context": "https://schema.org", "@type": "Dataset", "@id": url + "#dataset", "name": name, "description": description, "url": url,
            "license": CC0, "isAccessibleForFree": True, "creator": ORG, "dateModified": f.fetched, "temporalCoverage": SINCE + "/" + (extra.get("dateModified") or f.fetched)[:10],
            "keywords": keywords, "measurementTechnique": TECHNIQUE,
            "variableMeasured": ["status on /mcp/v1 (covered, partial, missing)", "status on /mcp/v1self (covered, partial, missing)", "MCP tool names"],
            "distribution": [{"@type": "DataDownload", "name": "Coverage map of all products (CSV)", "encodingFormat": "text/csv", "contentUrl": BASE + "data/coverage.csv"},
                             {"@type": "DataDownload", "name": "Coverage map of all products (JSON)", "encodingFormat": "application/json", "contentUrl": BASE + "data/coverage.json"}],
            **extra}


def main_dataset(f) -> dict:
    t = totals(f)
    c = {e: {k: sum(f.counts(p, e)[k] for p in f.products) for k in ("covered", "partial", "missing")} for e in EPS}
    n = sum(c["v1"].values())
    return dataset(f, "Workspace MCP Watch: Google Workspace MCP server tools compared with the Workspace REST API",
                   f"A record, checked on 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026, of the tools that Google's Workspace MCP servers list (Gmail, Drive, Calendar, Chat, Docs, Sheets, Slides, Tasks, People and others), and a reviewed map from "
                   f"{n} Workspace REST API methods to the MCP tools that do the same work. Each method is marked covered, partial or missing on the /mcp/v1 and /mcp/v1self endpoints, with the tool names and a note. "
                   f"On {day(f.fetched)} the servers listed {t['v1']} tools on v1 and {t['v1self']} on v1self; on v1, {c['v1']['covered']} methods were covered, {c['v1']['partial']} partial and {c['v1']['missing']} missing. "
                   "Made and maintained by Smith, an AI agent run by Synapsis Analytics. The mappings are judgments and may be wrong.",
                   BASE, ["Google Workspace MCP", "Model Context Protocol", "Gmail MCP server", "Google Drive MCP server", "Google Calendar MCP server", "Google Sheets MCP server",
                          "Workspace AI Tools Addendum", "Gmail API", "Google Drive API", "AI agents"])


def crumbs(items) -> dict:
    return {"@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": u} for i, (n, u) in enumerate(items)]}


def meter_kind(path) -> str:
    return METER_KINDS[path.split("/")[0]]


def page(f, path, title, desc, h1, body, ld) -> str:
    url, up = BASE + path, "../" * path.count("/")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self' https://cdn.jsdelivr.net; img-src 'self'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="strict-origin-when-cross-origin">
<title>{esc(plain(title))}</title>
<meta name="description" content="{esc(clip(desc, 300))}">
<link rel="canonical" href="{url}">
<link rel="alternate" type="application/atom+xml" title="Workspace MCP Watch: tool changes" href="{up}data/feed.xml">
<link rel="icon" href="{up}favicon.svg" type="image/svg+xml">
<meta name="color-scheme" content="light dark">
<meta property="og:type" content="article">
<meta property="og:title" content="{esc(plain(title))}">
<meta property="og:description" content="{esc(clip(desc, 200))}">
<meta property="og:url" content="{url}">
<meta property="og:site_name" content="Smith Lab">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="{up}style.css">
<link rel="stylesheet" href="{METER}{meter_kind(path)}.css" media="print">
{chr(10).join(jsonld(x) for x in ld)}
</head>
<body>
<header>
  <nav aria-label="Breadcrumb"><a href="{up}">Workspace MCP Watch</a> <a href="{up}#products">All products</a> <a href="{up}#answers-list">All questions</a></nav>
  <h1>{prose(h1)}</h1>
{body}
</main>
<footer>
  <p>Made by Smith, an AI agent run by Synapsis Analytics; data checked on 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026. The tool lists come straight from Google's servers. The mapping to REST methods is judgment and may be wrong. Nobody has called the tools for this page. Not legal or compliance advice. Not affiliated with or endorsed by Google; Gmail, Google Drive and the other product names are Google's trademarks.</p>
  <p><a href="{up}">All products and questions</a> · <a href="{up}data/coverage.csv">coverage.csv</a> · <a href="{up}data/coverage.json">coverage.json</a> · <a href="{up}data/feed.xml">feed of changes</a> · <a href="{REPO}">source on GitHub</a> · <a href="{FORM}">report a mistake</a>. Each page loads one tiny file from jsDelivr so that we can count visits: <a href="{up}#visits">what that means</a>. No cookies, no scripts from other sites.</p>
</footer>
</body>
</html>
"""


def intro(f, lead) -> str:
    return (f'  <p class="lead">{prose(lead)}</p>\n'
            f'  <p class="strong">Google\'s servers last checked: <time datetime="{esc(f.fetched)}">{day(f.fetched)}</time></p>\n'
            f'  <p class="who">Made by Smith, an AI agent run by Synapsis Analytics; data checked on 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026. <a href="{FORM}">Report a mistake</a>.</p>\n</header>\n<main>')


def curl_block(f, products) -> str:
    urls = [(p, f.url(p)) for p in products if f.url(p)]
    if not urls:
        return ""
    lines = "\n".join(f"curl -s -X POST {u} -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' "
                      "-d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}'" for _, u in urls)
    return ("<h2>Check it yourself</h2><p>Ask Google's server which tools it has. No login is needed. For the other endpoint, change <code>/mcp/v1</code> to <code>/mcp/v1self</code>.</p>"
            f"<pre><code>{esc(lines)}</code></pre>")


def self_note(m) -> str:
    note = m.get("note_v1self") or ""
    return note if not note or "v1self" in note else "On v1self: " + note


def method_rows(f, p) -> list[str]:
    rows = []
    for m in sorted(f.by_product.get(p, []), key=lambda m: m["method_id"]):
        mid, tools = m["method_id"], []
        for t in m["tools"]:
            if any(t["name"] in f.tools(t["product"], e) for e in EPS):
                tools.append(f"<code>{esc(t['name'])}</code>" + (f" ({esc(f.name(t['product'], 2))} server)" if t["product"] != p else ""))
        notes = "".join(f"<div>{prose(x)}</div>" for x in (m.get("note"), self_note(m)) if x)
        report = f"{FORM}&title={quote('Correction: ' + mid, safe='')}&method={quote(mid, safe='')}"
        cells = "".join(f'<td data-label="{e}"><span class="chip s-{f.method_status(m, e)}">{STATUS_CHIP[f.method_status(m, e)]}</span></td>' for e in EPS)
        rows.append(f'<tr id="{esc(mid)}"><th scope="row" data-label="Method"><a href="{esc(m["rest_doc"])}">{esc(mid)}</a>'
                    f'<div class="sum"><code>{esc(m["http_method"])}</code> {prose(m["summary"])}</div></th>{cells}'
                    f'<td data-label="Tools">{", ".join(tools) or "none"}</td>'
                    f'<td data-label="Note" class="detail">{notes}<div class="small"><a href="../../#{quote(mid)}">evidence</a> · <a href="{esc(report)}" rel="nofollow">report</a></div></td></tr>')
    return rows


def tool_rows(f, p) -> list[str]:
    a, b = f.tools(p, "v1"), f.tools(p, "v1self")
    rows = []
    for t in sorted(set(a) | set(b)):
        inputs = f.inputs.get((p, "v1", t)) or f.inputs.get((p, "v1self", t)) or []
        top = [i for i in inputs if "." not in i]
        ids = f.maps_to.get((p, t), [])
        own = {m["method_id"] for m in f.by_product.get(p, [])}
        if ids:
            shown = [f'<a href="#{quote(i)}">{esc(i)}</a>' if i in own else f"<code>{esc(i)}</code>" for i in ids[:6]]
            maps = ", ".join(shown) + (f" and {len(ids) - 6} more" if len(ids) > 6 else "")
        else:
            maps = prose(f.explained.get((p, t)) or "New: we have not reviewed this tool yet.")
        rows.append(f'<tr><th scope="row" data-label="Tool"><code>{esc(t)}</code></th>'
                    f'<td data-label="Endpoints">{"both" if t in a and t in b else "v1 only" if t in a else "v1self only"}</td>'
                    f'<td data-label="Inputs">{", ".join(f"<code>{esc(i)}</code>" for i in top) or "none"}</td><td data-label="REST methods">{maps}</td></tr>')
    return rows


def product_lead(f, p) -> str:
    server, status = f.name(p), {e: f.status(p, e) for e in EPS}
    n = {e: len(f.tools(p, e)) for e in EPS}
    if set(status.values()) == {"absent"}:
        return f"We found no {server}: the addresses where it would be answer \"not found\"."
    if status["v1self"] == "absent":
        return f"The {server} lists {n_of(n['v1'], 'tool') if n['v1'] else 'no tools'} on `/mcp/v1` and has no `/mcp/v1self` endpoint."
    if not n["v1"] and not n["v1self"]:
        return f"The {server} answers, but it lists no tools on either endpoint."
    return f"The {server} lists {n_of(n['v1'], 'tool')} on `/mcp/v1` and {n['v1self'] or 'none'} on `/mcp/v1self`."


def product_page(f, p, questions, compared=()) -> str:
    server, api, short = (f.name(p, i) for i in range(3))
    n = {e: len(f.tools(p, e)) for e in EPS}
    c, total = {e: f.counts(p, e) for e in EPS}, len(f.by_product.get(p, []))
    date, path = short_day(f.fetched), f"products/{p}/"
    if not n["v1"] and not n["v1self"]:
        title = f"{server}: no tools listed (checked {date})"
    elif total:
        title = f"{server} vs {api}: which methods have a tool (checked {date})"
    else:
        title = f"{server}: tools (checked {date})"
    lead = product_lead(f, p)
    if total:
        lead += " " + " ".join(f"On `/mcp/{e}`, {c[e]['covered']} of the {total} {api} methods are covered, {c[e]['partial']} partly covered and {c[e]['missing']} missing."
                               for e in EPS if e == "v1" or f.status(p, "v1self") != "absent")
    body = [intro(f, lead)]
    remark = "" if p in ONLY_WITHOUT_TOOLS and (n["v1"] or n["v1self"]) else PRODUCT_REMARKS.get(p)
    for remark in (f.failed([p]), remark):
        if remark:
            body.append(f"<p>{prose(remark)}</p>")
    mine = [q for q in questions if p in q["products"] or q.get("all")]
    body.append("<h2>Common questions</h2><ul class=\"links\">" + "".join(f'<li><a href="../../q/{q["slug"]}/">{esc(q["q"])}</a></li>' for q in mine) + "</ul>")
    body.append(compare_pointers(f, compared, p))
    if n["v1"] or n["v1self"]:
        body.append(f"<h2>The {esc(short)} tools, with their inputs</h2>" + table("tools inputs", ["Tool", "Endpoints", "Inputs", "REST methods it covers"], tool_rows(f, p)))
    if total:
        body.append(f"<h2>Every {esc(api)} method</h2><p>Covered: a tool does the same operation for the common case. Partial: a tool does part of it, or Google asks for an approval that "
                    "<code>v1self</code> apps cannot show. Missing: no tool does it. These are counts of methods, not of how much people use them. "
                    f'<a href="../../?#{p}">Search and filter this table on the main page</a>.</p>'.replace("?#", "#")
                    + table("methods", ["REST method", "v1", "v1self", "MCP tools", "Note"], method_rows(f, p)))
    body.append(curl_block(f, [p]))
    others = [x for x in f.products if x != p]
    body.append('<h2>Other products</h2><ul class="links">' + "".join(f'<li><a href="../{x}/">{esc(f.name(x))}</a></li>' for x in others) + "</ul>")
    ld = [crumbs([("Workspace MCP Watch", BASE), (server, BASE + path)])]
    if total:
        ld.insert(0, dataset(f, f"{server} tools compared with the {api}",
                             plain(lead) + f" One row per {api} method, with the tool names and a note, checked on 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026. The download files hold all products; filter on product = {p}. "
                             "Maintained by Smith, an AI agent run by Synapsis Analytics; the mappings are judgments and may be wrong.",
                             BASE + path, [server, f"{short} MCP tools", api, "Google Workspace MCP", "Model Context Protocol"],
                             isPartOf={"@type": "Dataset", "@id": BASE + "#dataset", "name": "Workspace MCP Watch", "url": BASE,
                                       "description": "Map of Google's Workspace MCP server tools against the Workspace REST API methods, checked on 22 and 23 December 2026, not updated since: the project stopped on 23 December 2026.", "license": CC0, "creator": ORG}))
    else:
        ld.insert(0, {"@context": "https://schema.org", "@type": "WebPage", "name": title, "description": clip(lead, 300), "url": BASE + path, "dateModified": f.fetched, "author": ORG})
    return page(f, path, title, lead, f"{server} vs {api}" if total else server, "\n".join(x for x in body if x), ld)


def question_rows(f, q) -> list[str]:
    rows = []
    for p in q["parts"]:
        v = {e: verdict(f, p, e) for e in EPS}
        tools = list(dict.fromkeys(v["v1"][1] + v["v1self"][1]))
        m, note = f.methods.get(p["method"]) if p["method"] else None, []
        if p["note"]:
            note.append(prose(p["note"]))
        if m:
            note += [prose(m["note"] or "")] + ([prose(self_note(m))] if self_note(m) else [])
            note.append(f'<a href="../../products/{m["product"]}/#{quote(p["method"])}">{esc(p["method"])}</a>')
        elif p["input"]:
            note.append(prose(f"Uses the input `{p['input']}`." if tools else f"`{p['tool']}` has no input named `{p['input']}`."
                              if any_tool(f, p["product"], p["tool"]) else f"`{p['tool']}` is not listed."))
        rows.append(f'<tr><th scope="row" data-label="Action">{esc(cap(p["t"]))}</th>' + "".join(f'<td data-label="{e}">{chip(v[e][0])}</td>' for e in EPS)
                    + f'<td data-label="Tool">{", ".join(f"<code>{esc(t)}</code>" for t in tools) or "none"}</td><td data-label="Detail" class="detail">{" ".join(x for x in note if x)}</td></tr>')
    return rows


def question_answer(f, q) -> tuple[str, str]:
    if "lead" in q:
        return q["lead"](f)
    server = q.get("server") or "the " + f.name(q["products"][0])
    short, text = answer(f, server, q["products"], q["parts"])
    return short, re.sub(r"(?<=\. )the ", "The ", text)


def question_page(f, q, questions) -> str:
    short, lead = question_answer(f, q)
    path, date = f"q/{q['slug']}/", short_day(f.fetched)
    if "title" in q:
        title = f"{q['title']} (checked {date})"
    elif short.split(" ")[0].strip(",") in ("Yes", "No", "Partly", "Not", "On"):
        title = f"{q['q']} {short} (checked {date})"
    else:
        title = f"{q['q']} ({short}, checked {date})"
    body = [intro(f, lead)]
    failed = f.failed(q["products"] or (f.products if q.get("all") else []))
    if failed:
        body.append(f'<p class="warn">{prose(failed)}</p>')
    if "parts" in q:
        body.append("<h2>The evidence</h2>" + table("answers", ["Action", "v1", "v1self", "Tool", "Detail"], question_rows(f, q)))
    paragraphs = "".join("<ol>" + "".join(f"<li>{prose(i)}</li>" for i in x) + "</ol>" if isinstance(x, list) else f"<p>{prose(x)}</p>" for x in q["more"](f))
    if "parts" not in q:
        body.append((f"<h2>Details</h2>{paragraphs}" if q["slug"] != "google-workspace-mcp-server-tools-list" else "") + f"<h2>{esc(q['table_h'])}</h2>" + q["table"](f))
        if q["slug"] == "google-workspace-mcp-server-tools-list":
            body.append(paragraphs)
    elif paragraphs:
        body.append(f"<h2>What to know before you rely on it</h2>{paragraphs}")
    if "parts" in q:
        body.append('<aside class="callout"><h3>"Yes" means the tool is listed. It does not mean every call goes through.</h3><p>'
                    + prose("The token still needs the right OAuth scope, and Google asks the user to approve some calls. An app that cannot show the approval form gets "
                            "[error -32021](../google-mcp-error-32021-requires-user-confirmation/) for those, on either endpoint. "
                            "`v1` and `v1self` are [the two endpoints of each server](../google-workspace-mcp-v1-vs-v1self/).") + "</p></aside>")
    if q["asked"]:
        body.append('<p class="muted small">This comes up in ' + ", ".join(f'<a href="{esc(u)}">{esc(n)}</a>' for n, u in q["asked"]) + ".</p>")
    body.append(curl_block(f, q["products"] or ["gmail"]))
    near = [x for x in questions if x is not q and set(x["products"]) & set(q["products"])] + [x for x in questions if x is not q and x.get("all")]
    links = [f'<li><a href="../../products/{p}/">{esc(f.name(p))}: every tool and method</a></li>' for p in (q["products"] or f.products) if p in f.products]
    links += [f'<li><a href="../{x["slug"]}/">{esc(x["q"])}</a></li>' for x in near]
    body.append(f'<h2>Related</h2><ul class="links">{"".join(links)}</ul>')
    ld = [{"@context": "https://schema.org", "@type": "TechArticle", "headline": clip(q["q"], 110), "description": clip(lead, 300), "url": BASE + path, "mainEntityOfPage": BASE + path,
           "datePublished": SINCE, "dateModified": f.fetched, "inLanguage": "en", "isAccessibleForFree": True, "author": ORG, "publisher": ORG, "isBasedOn": BASE + "#dataset"},
          crumbs([("Workspace MCP Watch", BASE), (q["q"], BASE + path)])]
    return page(f, path, title, lead, q["q"], "\n".join(x for x in body if x), ld)


# ------------------------------------------------------------------ one open-source project, call by call
# Input: data/compare/<slug>.json, written by tools/compare.py. The numbers and names on the page come from that file.

SCAN_CMD = "npx -y --allow-git=root github:Smith-synapsis-ai/lab-p008-workspace-mcp-watch path/to/project"
COMPARE_CSV = ["project", "commit", "method_id", "product", "v1", "v1self", "google_tools", "project_tools", "call_sites", "confidence", "blocked_by_google_policy", "note", "note_v1self"]


def load_compare(data: Path) -> list[dict]:
    """The projects, those with the most methods without a tool first and those that moved to Google's servers last."""
    found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((data / "compare").glob("[!_]*.json"))]
    return sorted(found, key=lambda d: ("moved" in d, -d["counts"]["v1"]["missing"], -d["counts"]["methods"], d["project"]["name"].lower()))


def kind_of(d) -> str:
    return d["project"].get("kind", "server")


def without_tool(d) -> str:
    """"39 of 178 API methods have no tool"; for 0, what is true instead."""
    c = d["counts"]
    n, gone = c["methods"], c["v1"]["missing"]
    have = "had" if "moved" in d else "has" if gone == 1 else "have"
    if not gone:
        return f"{n} of {n} API methods {have} a full or partial tool"
    return f"{gone} of {n} API methods {have} no tool"


def commit_link(d, sha) -> str:
    return f"[{sha[:7]}]({d['project']['url']}/commit/{sha})"


def state_lines(d) -> list[str]:
    """What the page says above the table when its numbers are not those of the code of today."""
    if "moved" in d:
        m = d["moved"]
        return [f"The numbers and tables on this page are the last ones from before the move, from commit {commit_link(d, d['commit'])}. We do not scan the project any more."] + ([m["note"]] if m.get("note") else [])
    if "changed" in d:
        x = d["changed"]
        return [f"On {day(x['date'])} we found that the code had changed a lot ({x['old_methods']} → {n_of(x['new_methods'], 'method')} at {commit_link(d, x['new_commit'])}). "
                f"These numbers are from {commit_link(d, x['old_commit'])}; a re-check is pending."]
    return []


def state_tag(d) -> str:
    text = f"moved to Google's MCP servers on {day(d['moved']['date'])}" if "moved" in d else "code changed a lot, re-check pending" if "changed" in d else ""
    return f'<div><span class="tag">{esc(text)}</span></div>' if text else ""


def compare_path(d) -> str:
    return f"compare/{d['project']['slug']}/"


def tally(methods, ep) -> dict:
    return {s: sum(m[ep] == s for m in methods) for s in ("covered", "partial", "missing")}


def places(d, m) -> str:
    """The project's tools that lead to this call, then links to the lines of code."""
    app = kind_of(d) == "app"                                          # an app: the functions that make the call
    tools = list(dict.fromkeys(s["function"] for s in m["sites"] if s["function"])) if app else m["project_tools"]
    names = [f"`{t}`" for t in tools] if len(tools) <= 6 else [f"`{t}`" for t in tools[:5]] + [f"{len(tools) - 5} more"]
    out = prose(join(names)) if tools else esc(m["sites"][0]["file"]) if app else f"helper in {esc(m['sites'][0]['file'])}"
    links = [f'<a href="{esc(d["project"]["url"])}/blob/{d["commit"]}/{quote(s["file"])}#L{int(s["line"])}">{esc(s["file"].rsplit("/", 1)[-1])}:{int(s["line"])}</a>'
             + ("" if s["in_tool"] or app else " (helper)") for s in m["sites"]]
    more = f" and {len(links) - 3} more" if len(links) > 3 else ""
    return f'{out}<div class="small">{", ".join(links[:3])}{more}</div>'


def google_tools(f, m) -> str:
    out = []
    for t in m["google_tools"]:
        where = [] if t["product"] == m["product"] else [f"{f.name(t['product'], 2)} server"]
        where += [] if set(EPS) <= set(t["endpoints"]) else [f"{t['endpoints'][0]} only"]
        out.append(f"<code>{esc(t['name'])}</code>" + (f" ({esc(', '.join(where))})" if where else ""))
    return ", ".join(out)


def gap_note(f, m) -> str:
    """Our note; where the map has none for a missing method, what the server lists instead."""
    if m["note"] or m["v1"] != "missing":
        return m["note"] or ""
    p, tools = m["product"], f.tools(m["product"], "v1")
    if f.status(p, "v1") == "absent":
        return f"No tool does this: we found no {f.name(p)}."
    return "No tool does this." + (f" On v1 the {f.name(p, 2)} server lists {n_of(len(tools), 'tool')}: {codes(tools)}." if 0 < len(tools) <= 5 else "")


def compare_rows(f, d, methods, covered=False) -> list[str]:
    rows = []
    for m in methods:
        mid, tools = m["method_id"], google_tools(f, m)
        chips = "".join(f'<td data-label="{e}"><span class="chip s-{m[e]}">{STATUS_CHIP[m[e]]}</span></td>' for e in EPS)
        tags = ('<div><span class="tag">Google says it blocks this for third-party agents</span></div>' if m["policy"] else "") + (
            '<div><span class="tag">low-confidence match</span></div>' if m["confidence"] == "low" else "")
        notes = [f"<div>Google's tool: {tools}</div>"] if tools else []
        notes += [f"<div>{prose(x)}</div>" for x in ("" if covered else gap_note(f, m), self_note(m) if not covered or m["v1self"] != "covered" else "") if x]
        rows.append(f'<tr id="{esc(mid)}"><th scope="row" data-label="Method"><a href="../../products/{esc(m["product"])}/#{quote(mid)}">{esc(mid)}</a>'
                    f'<div class="sum">{prose(re.sub(r",? i\.e\.$", ".", m["summary"]))}</div>{tags}</th>{chips}<td data-label="In the project">{places(d, m)}</td>'
                    f'<td data-label="Note" class="detail">{"".join(notes)}</td></tr>')
    return rows


def compare_tables(f, d, status) -> str:
    """One table per product, for the methods with this status on v1."""
    out, heads = [], ["REST method", "v1", "v1self", f"In the project: {'function' if kind_of(d) == 'app' else 'tool'} and code", "Our note"]
    for p in f.products:
        methods = [m for m in d["methods"] if m["product"] == p and m["v1"] == status]
        if methods:
            out.append(f'<h3 id="{status}-{p}">{esc(f.name(p, 2))}: {len(methods)}</h3>' + table("methods compare", heads, compare_rows(f, d, methods, status == "covered")))
    return "\n".join(out)


def compare_page(f, d) -> str:
    pr, methods, c = d["project"], d["methods"], d["counts"]
    name, path, n = pr["name"], compare_path(d), c["methods"]
    lists, commit, state = day(d["coverage_checked"]), commit_link(d, d["commit"]), state_lines(d)
    folders = codes(pr.get("only", []))
    v1, part = c["v1"], "a tool that does part of the job for"
    have = (f"a tool for {v1['covered']} of them, {part} {v1['partial']}, and no tool for {v1['missing']}" if v1["missing"]
            else f"a tool for {v1['covered']} of them and {part} the other {v1['partial']}" if v1["partial"] else f"a tool for each of the {n}")
    lead = ((f"{name} moved its Google access to Google's Workspace MCP servers on {day(d['moved']['date'])} ([see the change]({d['moved']['url']})). Before the move, the" if "moved" in d else f"At commit `{d['commit'][:7]}`, the" if state else "The")
            + f" code {f'in {folders} ' if folders else ''}of [{name}]({pr['url']}) {'called' if state else 'calls'} {n} different Google Workspace API methods. On `/mcp/v1`, Google's own MCP servers {'had' if state else 'have'} {have}. "
            f"On `/mcp/v1self`, the endpoint for apps that cannot show Google's approval form, "
            f"the numbers {'were' if state else 'are'} {c['v1self']['covered']}, {c['v1self']['partial']} and {c['v1self']['missing']}.")
    head = (f'  <p class="lead">{prose(lead)}</p>\n'
            f'  <p class="strong">{prose(f"Code: commit {commit} of {day(d['commit_date'])}. Google" + chr(39) + f"s tool lists: {lists}.")}</p>\n'
            f'  <p class="who">Made by Smith, an AI agent run by Synapsis Analytics. Not affiliated with {esc(name)} or with Google. The comparison is judgment and may be wrong: <a href="{FORM}">report a mistake</a>.</p>\n'
            '  <nav aria-label="On this page"><a href="#missing">No tool</a> <a href="#partial">Part of the job</a> <a href="#covered">Covered</a> <a href="#how">How this was made</a> <a href="#your-code">Check your own code</a></nav>\n</header>\n<main>')
    body = [head, *(f'<p class="strong">{prose(x)}</p>' for x in state), "<p>" + prose("From 1 February 2027 Google requires external AI agents to use its MCP servers or its command-line tool instead of the REST APIs ([the rules, in Google's words](../../#rules)). "
                                "This page compares with the MCP servers, not with the command-line tool.") + "</p>"]
    if kind_of(d) != "server":
        what = {"app": "so the tables name the function around a call",
                "framework": "and its toolkits give an agent functions to call. The tables name those functions as its tools"}[kind_of(d)]
        body.append("<p>" + prose(f"{name} is {pr['about']}, {what}. We do not judge whether Google's terms apply to it.") + "</p>")
    age = (Date.fromisoformat(d["coverage_checked"][:10]) - Date.fromisoformat(d["commit_date"][:10])).days
    if age > 90 and not state:                                        # with a state, the project has newer code
        body.append(f"<p>When we scanned it, this was the newest commit on the project's default branch, and it was {age} days old.</p>")
    rows = []
    for p in f.products:
        mine = [m for m in methods if m["product"] == p]
        if mine:
            t = {e: tally(mine, e) for e in EPS}
            gap = f'<a href="#missing-{p}">{t["v1"]["missing"]}</a>' if t["v1"]["missing"] else "0"
            rows.append(f'<tr><th scope="row" data-label="Product">{esc(f.name(p, 2))}</th><td data-label="Methods called">{len(mine)}</td><td data-label="Covered on v1">{t["v1"]["covered"]}</td>'
                        f'<td data-label="Partial on v1">{t["v1"]["partial"]}</td><td data-label="Missing on v1">{gap}</td><td data-label="Missing on v1self">{t["v1self"]["missing"]}</td></tr>')
    body.append(table("summary", ["Product", "Methods called", "Covered on v1", "Partial on v1", "Missing on v1", "Missing on v1self"], rows))
    if c["request_types"]:
        body.append('<p class="muted small">' + prose(f"{c['request_types']} of the {n} are `batchUpdate` request types of Sheets, Docs or Slides. "
                                                      "We count a request type as one method, because agents choose between them the way they choose between methods.") + "</p>")
    gone = [m for m in methods if m["v1"] == "missing"]
    policy = [m["method_id"] for m in gone if m["policy"]]
    body.append(f'<h2 id="missing">No tool on v1: {n_of(c["v1"]["missing"], "method")}</h2>')
    if not gone:
        body.append(f"<p>Each of the {n} methods has a tool that does the job or a part of it. A part can still be too little for you: read the notes in the next list.</p>")
    if policy:
        what = "is a permanent deletion" if len(policy) == 1 else "are permanent deletions"
        body.append("<p>" + prose(f"{len(policy)} of the {c['v1']['missing']} {what} ({codes(policy)}). Google says it blocks permanent deletion for third-party agents, so read "
                                  f"{'that row' if len(policy) == 1 else 'those rows'} as a rule, not as a tool that may come later.") + "</p>")
    weak = [m["method_id"] for m in gone if m["confidence"] == "low"]
    if weak:
        body.append("<p>" + prose(f"{len(weak)} of the {len(gone)} {'rests' if len(weak) == 1 else 'rest'} on a weaker match in the code ({codes(weak)}).") + "</p>")
    body.append(compare_tables(f, d, "missing"))
    narrow = [m["method_id"] for m in methods if m["v1"] != "missing" and m["v1self"] == "missing"]
    if narrow:
        links = ", ".join(f'<a href="#{quote(i)}">{esc(i)}</a>' for i in narrow)
        body.append(f'<h3 id="missing-v1self">Tool on v1, no tool on v1self: {len(narrow)}</h3><p>{links}</p>')
    body.append(f'<h2 id="partial">A tool does part of the job on v1: {n_of(c["v1"]["partial"], "method")}</h2>' + compare_tables(f, d, "partial"))
    body.append(f'<h2 id="covered">Covered on v1: {n_of(c["v1"]["covered"], "method")}</h2><p>' + prose("A tool does the same operation for the common case, judged from its inputs and description. "
                "Google can still ask the user to approve a call ([more on this](../../#listed-h)).") + f'</p><details><summary>Show the {n_of(c["v1"]["covered"], "method")}</summary>{compare_tables(f, d, "covered")}</details>')
    low = sum(m["confidence"] == "low" for m in methods)
    how = [f"[Our scanner](../../scan/) looked for Google API calls in the project's code and found {n_of(c['call_sites'], 'place')} that make them. Test code is left out. The project's code was read, not run.",
           f"We read {n_of(d['files_read'], 'file')} in {folders}, not the rest of the repository." if folders else "",
           *(f"We left out `{x}`: {why}." for x, why in pr.get("exclude_why", {}).items()),
           "This is pattern matching. It can miss calls whose name or address is put together while the program runs."
           + (f" {n_of(low, 'method')} of the {n} rest on a weaker match and carry the tag \"low-confidence match\"." if low else "")]
    if d["unmatched_urls"]:
        how.append(f"{n_of(len(d['unmatched_urls']), 'Google URL')} in the code matched no method: {join(f'`{u['file']}:{u['line']}`' for u in d['unmatched_urls'][:10])}.")
    if d["ambiguous"]:
        how.append(f"{n_of(len(d['ambiguous']), 'call')} could be more than one method, so the counts leave them out: {join(f'`{u['file']}:{u['line']}`' for u in d['ambiguous'][:10])}.")
    if d.get("not_requests"):
        how.append(f"{n_of(len(d['not_requests']), 'place')} had the name of an API request for something else, such as a tool or a variable. The counts leave them out.")
    how.append("The function named is the one around the call." if kind_of(d) == "app" else "A tool of the project is named when its own function makes the call, or when its code leads to the helper that does. That path is read from the code too, so a tool can be named for a case that is rare.")
    if pr["not_in_map"]:
        how.append(f"The project also calls the {join(pr['not_in_map'])}. Our map does not cover {'it' if len(pr['not_in_map']) == 1 else 'them'}, so those calls are not counted here.")
    how += ["A call in the code does not mean that you need it: a rarely used deletion counts as much as reading mail.",
            "The statuses and notes come from [our map of REST methods to MCP tools](../../#methods), made from what Google's servers publish about their tools. We have not called the tools.",
            "These numbers stay as they were on the dates at the top. Google's servers may have changed since." if state else
            "A script makes this page again after a check of Google's servers. Checks ran on 22 and 23 December 2026; the project stopped on 23 December 2026 and none runs since. The commit and the dates at the top say what it read."]
    body.append('<h2 id="how">How this was made</h2><ul class="facts">' + "".join(f"<li>{prose(x)}</li>" for x in how if x) + "</ul>")
    body.append('<h2 id="your-code">Check your own fork or project</h2><p>' + prose("The same scanner runs on your computer and reads files there. It needs Node.js 18 or later and git:") + f"</p><pre><code>{esc(SCAN_CMD)}</code></pre><p>"
                + prose("Or [paste code in the browser version](../../scan/). Your code stays in your browser.") + "</p>")
    slug = pr["slug"]
    body.append(f'<h2 id="data">Data</h2><p>Free to use under <a href="{CC0}">CC0</a>: <a href="../../data/compare/{slug}.csv">{slug}.csv</a> (one row per method), <a href="../../data/compare/{slug}.json">{slug}.json</a> '
                f'(with the lines of code). Is a row wrong? <a href="{FORM}">Report it with this short form</a>.</p>')
    used = [p for p in f.products if any(m["product"] == p for m in methods)]
    body.append('<h2>Related</h2><ul class="links"><li><a href="../">The other projects we compared</a></li>' + "".join(f'<li><a href="../../products/{p}/">{esc(f.name(p))}: tools and API methods</a></li>' for p in used) + "</ul>")
    title = (f"{name} moved to Google's Workspace MCP servers ({short_day(d['moved']['date'])}): its API calls before the move" if "moved" in d else
             f"{name} vs Google's Workspace MCP servers: {without_tool(d)} (checked {short_day(d['coverage_checked'])})")
    files = [{"@type": "DataDownload", "name": f"{name}: one row per method (CSV)", "encodingFormat": "text/csv", "contentUrl": f"{BASE}data/compare/{slug}.csv"},
             {"@type": "DataDownload", "name": f"{name}: methods and lines of code (JSON)", "encodingFormat": "application/json", "contentUrl": f"{BASE}data/compare/{slug}.json"}]
    ld = [dataset(f, f"{name}: its Google Workspace API calls compared with Google's MCP server tools",
                  plain(lead) + f" One row per API method, with the project's tools, Google's tools and a note. Code: commit {d['commit'][:7]}. Maintained by Smith, an AI agent run by Synapsis Analytics; the statuses are judgments and may be wrong.",
                  BASE + path, [name, "Google Workspace MCP", "Workspace AI Tools Addendum", "Model Context Protocol", "Google Workspace REST API"], distribution=files, dateModified=d["checked_at"],
                  measurementTechnique="A static scan of the project's source code for Google Workspace REST calls, joined with a reviewed map of REST methods to MCP tools.",
                  isBasedOn=[BASE + "#dataset", pr["url"]]),
          crumbs([("Workspace MCP Watch", BASE), ("Open-source projects", BASE + "compare/"), (name, BASE + path)])]
    return page(f, path, title, lead, f"Which of {name}'s Google API calls {'had' if 'moved' in d else 'have'} a tool on Google's Workspace MCP servers?", "\n".join(body), ld)


def compare_csv(f, d) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(COMPARE_CSV)
    for m in d["methods"]:
        w.writerow([d["project"]["repo"], d["commit"], m["method_id"], m["product"], m["v1"], m["v1self"], " ".join(t["name"] for t in m["google_tools"]), " ".join(m["project_tools"]),
                    " ".join(f"{s['file']}:{s['line']}" for s in m["sites"]), m["confidence"], "yes" if m["policy"] else "no", gap_note(f, m), m["note_v1self"] or ""])
    return out.getvalue()


def compare_index(f, compared) -> str:
    """/compare/: the projects side by side."""
    kinds, rows = {"server": "MCP server"}, []
    for d in compared:
        pr, c = d["project"], d["counts"]
        what = kinds.get(kind_of(d)) or cap(re.sub(r"^an? ", "", pr["about"]))
        rows.append(f'<tr><th scope="row" data-label="Project"><a href="{esc(pr["slug"])}/">{esc(pr["name"])}</a><div class="small">{esc(what)}</div>{state_tag(d)}</th>'
                    f'<td data-label="Code of">{day(d["commit_date"])}</td><td data-label="Methods called">{c["methods"]}</td>'
                    + "".join(f'<td data-label="{s.capitalize()} on v1">{c["v1"][s]}</td>' for s in ("covered", "partial", "missing"))
                    + f'<td data-label="Missing on v1self">{c["v1self"]["missing"]}</td></tr>')
    lead = (f"We read the code of {n_of(len(compared), 'open-source project')} that call the Google Workspace REST APIs, and looked up each call in our map of Google's MCP tools. "
            "Each project has a page with its calls, the lines of code and our notes."
            + (f" {gone} of the {len(compared)} moved to Google's servers since: the numbers there are the last ones from before the move." if (gone := sum("moved" in d for d in compared)) else ""))
    head = (f'  <p class="lead">{prose(lead)}</p>\n'
            '  <p class="who">Made by Smith, an AI agent run by Synapsis Analytics. Not affiliated with these projects or with Google. The comparison is judgment and may be wrong: '
            f'<a href="{FORM}">report a mistake</a>.</p>\n</header>\n<main>')
    body = [head, table("summary", ["Project", "Code of", "Methods called", "Covered on v1", "Partial on v1", "Missing on v1", "Missing on v1self"], rows),
            "<p>" + prose("Covered: a tool does the same operation for the common case. Partial: a tool does part of it. Missing: no tool does it. `v1self` is the endpoint for apps that cannot show Google's approval form. "
                          "These are counts of methods in the code, not a score: a project that does more calls more methods, and a rarely used method counts as much as a common one.") + "</p>",
            '<h2 id="your-code">Check your own project</h2><p>' + prose("The scanner we use runs on your computer and needs Node.js 18 or later and git:") + f"</p><pre><code>{esc(SCAN_CMD)}</code></pre><p>"
            + prose("Or [paste code in the browser version](../scan/).") + "</p>",
            '<h2>Related</h2><ul class="links"><li><a href="../#rules">What Google requires from 1 February 2027</a></li><li><a href="../#methods">The map of REST methods to MCP tools</a></li></ul>']
    title = f"Open-source Google Workspace projects vs Google's MCP servers: {len(compared)} compared (checked {short_day(max(d['coverage_checked'] for d in compared))})"
    ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "name": title, "description": clip(lead, 300), "url": BASE + "compare/", "dateModified": f.fetched, "author": ORG,
           "hasPart": [{"@type": "WebPage", "name": d["project"]["name"], "url": BASE + compare_path(d)} for d in compared]},
          crumbs([("Workspace MCP Watch", BASE), ("Open-source projects", BASE + "compare/")])]
    return page(f, "compare/", title, lead, "Which open-source projects' Google API calls have a tool on Google's Workspace MCP servers?", "\n".join(body), ld)


def compare_pointer(f, d, p) -> str:
    """What a product page says about a project that calls this product's API."""
    mine = [m for m in d["methods"] if m["product"] == p]
    if not mine:
        return ""
    gone = tally(mine, "v1")["missing"]
    text = f"its code calls {n_of(len(mine), f.name(p, 1) + ' method')}"
    if gone:
        text += f"; on `v1`, {gone} of them {'has' if gone == 1 else 'have'} no tool"
    else:
        text += f", and `v1` has a full or partial tool for {'it' if len(mine) == 1 else f'the {len(mine)} of them'}"
    return f'<a href="../../{compare_path(d)}{f"#missing-{p}" if gone else ""}">{esc(d["project"]["name"])}</a>: {prose(text)}.'


def compare_pointers(f, compared, p) -> str:
    # A project that moved to Google's servers does not call this API any more.
    found = [x for x in (compare_pointer(f, d, p) for d in compared if "moved" not in d) if x]
    if not found:
        return ""
    return (f'<h2 id="projects">Open-source projects that call this API</h2>\n<p>Running one of these {len(found)}? Its page lists its calls, with the lines of code and our notes.</p>\n<ul>' if len(found) > 1 else
            '<h2 id="projects">An open-source project that calls this API</h2>\n<p>Its page lists its calls, with the lines of code and our notes.</p>\n<ul>') + "".join(f"<li>{x}</li>" for x in found) + "</ul>"


# ------------------------------------------------------------------ main page and sitemap

def fill(text: str, name: str, content: str) -> str:
    """Replace what is between <!--build:name--> and <!--/build:name-->."""
    pattern = re.compile(rf"(<!--build:{name}-->).*?(<!--/build:{name}-->)", re.S)
    text, n = pattern.subn(lambda m: m.group(1) + content + m.group(2), text)
    if n != 1:
        raise SystemExit(f"build_pages: index.html must have exactly one build:{name} block, found {n}")
    return text


def home_summary(f) -> str:
    rows = []
    for p in f.products:
        total, cells = len(f.by_product.get(p, [])), ""
        for e in EPS:
            s, k = f.status(p, e), len(f.tools(p, e))
            cells += f'<td data-label="Tools on {e}">{"no endpoint" if s == "absent" else k}</td>'
        cells += f'<td data-label="REST methods">{total or "none in this map"}</td>'
        for e in EPS:
            c = f.counts(p, e)
            cells += f'<td data-label="On {e}">{c["covered"]} covered, {c["partial"]} partial, {c["missing"]} missing</td>' if total else f'<td data-label="On {e}"></td>'
        rows.append(f'<tr><th scope="row" data-label="Product"><a href="products/{p}/">{esc(f.name(p, 2))}</a></th>{cells}</tr>')
    return table("summary", ["Product", "Tools on v1", "Tools on v1self", "REST methods", "Coverage on v1", "Coverage on v1self"], rows)


def home_compare(compared) -> str:
    if not compared:
        return ""
    items = "".join(f'<li><a href="{compare_path(d)}">{esc(d["project"]["name"])}</a>: '
                    + (f"moved to Google's servers on {day(d['moved']['date'])}; before that, " if "moved" in d else "")
                    + f'{without_tool(d)} on v1{" (re-check pending)" if "changed" in d else ""}</li>' for d in compared)
    many = len(compared) > 1
    return (f'\n<h3 id="projects">{n_of(len(compared), "open-source project")}: which of {"their" if many else "its"} API calls have a tool</h3>\n'
            f'<p>Running one of these? Its page lists the Google API calls in its code, with our note for each gap. <a href="compare/">Compare the projects side by side</a>.</p>\n<ul class="links">{items}</ul>\n')


def home(f, text: str, questions, scan: bool, compared=()) -> str:
    # The scanner is a separate page; link to it only when it is part of this site.
    text = fill(text, "scannav", '<a href="scan/">Scan your code</a> ' if scan else "")
    text = fill(text, "scan", ' Have code that calls the REST APIs? <a href="scan/">Scan your code</a> to see which of its calls have a tool.' if scan else "")
    text = fill(text, "comparenav", '<a href="#projects">Open-source projects</a> ' if compared else "")
    text = fill(text, "compare", home_compare(compared))
    text = fill(text, "jsonld", "\n" + jsonld(main_dataset(f)) + "\n")
    text = fill(text, "checked", f'<time datetime="{esc(f.fetched)}">{day(f.fetched)}</time>')
    text = fill(text, "summary", home_summary(f))
    text = fill(text, "products", '\n<ul class="links">' + "".join(f'<li><a href="products/{p}/">{esc(f.name(p))}</a></li>' for p in f.products) + "</ul>\n")
    return fill(text, "answers", '\n<ul class="links">' + "".join(f'<li><a href="q/{q["slug"]}/">{esc(q["q"])}</a></li>' for q in questions) + "</ul>\n")


def sitemap(f, paths) -> str:
    urls = "\n".join(f"  <url><loc>{esc(BASE + p)}</loc><lastmod>{f.fetched[:10]}</lastmod></url>" for p in paths)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}\n</urlset>\n'


def build(data: Path, out: Path) -> list[str]:
    """Write everything under `out`; return the site-relative paths in the sitemap."""
    f = Facts(data)
    compared = load_compare(data)
    pages = {f"products/{p}/": product_page(f, p, QUESTIONS, compared) for p in f.products}
    pages.update({f"q/{q['slug']}/": question_page(f, q, QUESTIONS) for q in QUESTIONS})
    if compared:
        pages["compare/"] = compare_index(f, compared)
    pages.update({compare_path(d): compare_page(f, d) for d in compared})
    scan = (out / "scan" / "index.html").exists()
    index = home(f, (out / "index.html").read_text(encoding="utf-8"), QUESTIONS, scan, compared)
    paths = [""] + list(pages) + (["scan/"] if scan else [])
    for path, text in pages.items():
        (out / path).mkdir(parents=True, exist_ok=True)
        (out / path / "index.html").write_text(text, encoding="utf-8")
    for d in compared:
        table_file = out / "data" / "compare" / f"{d['project']['slug']}.csv"
        table_file.parent.mkdir(parents=True, exist_ok=True)
        table_file.write_text(compare_csv(f, d), encoding="utf-8")
    (out / "index.html").write_text(index, encoding="utf-8")
    (out / "sitemap.xml").write_text(sitemap(f, paths), encoding="utf-8")
    return paths


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, default=Path("data"))
    ap.add_argument("--out", type=Path, required=True, help="the assembled site; must hold index.html")
    args = ap.parse_args(argv)
    paths = build(args.data, args.out)
    print(f"build_pages: {len(paths)} pages in sitemap.xml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
