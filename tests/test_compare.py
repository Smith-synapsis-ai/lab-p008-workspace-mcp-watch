"""tools/compare.py names a project's tool only when the code leads there, and rewrites a file only for a real change."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import compare  # noqa: E402

FILES = {
    "server.py": """
from mail import helpers
from mail.helpers import find as look, Sender
from core.notes import make_tools

@server.tool(title="Read")
async def read_mail(service):
    return service.users().messages().get(id=1)

@mcp.tool("renamed")
def search(service, orphan):
    def inner():
        return look(service)
    return inner

@server.tool
def post(service):
    s = Sender(service)
    return s.send()

@server.tool()
def by_module(service):
    return helpers.labels(service)

_tools = make_tools("document", extra=helpers.anchored)
_more = make_tools("sheet")

def plain(service):
    return orphan(service)

def orphan(service):
    return service.users().labels().delete(id=1)
""",
    "mail/__init__.py": "",
    "mail/helpers.py": """
def find(service):
    return service.users().messages().list()

def labels(service):
    return service.users().labels().list()

def anchored(service):
    return service.users().drafts().list()

class Sender:
    def __init__(self, service):
        self.service = service

    def send(self):
        return self._go()

    def _go(self):
        return self.service.users().messages().send()

    def unused(self):
        return self.service.users().messages().trash()
""",
    "core/notes.py": """
def make_tools(app, extra=None):
    list_name = f"list_{app}_notes"
    if app == "document":
        def list_notes(service):
            return _read(service)
    else:
        def list_notes(service):
            return _read(service)
    list_notes.__name__ = list_name
    server.tool(title="x")(list_notes)

def _read(service):
    return service.users().threads().list()
""",
    "broken.py": "def (:\n",
    "tests/test_server.py": "def test_x(service):\n    service.users().messages().delete(id=1)\n",
    "mail/helpers_test.py": "def x(service):\n    service.users().messages().untrash()\n",
}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "src"
    for name, text in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)
    return root


@pytest.fixture
def data(project):
    entry = {"slug": "x", "name": "x", "repo": "a/x", "exclude": ["tests"]}
    return compare.compare(entry, project, ROOT / "data/coverage.json", "2026-12-22T00:00:00Z")


def test_each_call_gets_the_tools_whose_code_leads_to_it(data):
    got = {m["method_id"].removeprefix("gmail.users."): m["project_tools"] for m in data["methods"]}
    assert got == {
        "messages.get": ["read_mail"],
        "messages.list": ["renamed"],                       # through a renamed import, inside a nested function
        "messages.send": ["post"],                          # through a method of a class
        "labels.list": ["by_module"],                       # through a module
        "threads.list": ["list_document_notes", "list_sheet_notes"],   # tools named by a factory
        "drafts.list": ["list_document_notes"],             # a function handed to one of them
        "labels.delete": [],                                # no tool calls it: `orphan` in `search` is a parameter
        "messages.trash": [],                               # a method that nobody calls
    }
    site = {m["method_id"]: m["sites"][0] for m in data["methods"]}
    assert site["gmail.users.messages.get"]["in_tool"] and not site["gmail.users.messages.list"]["in_tool"]
    assert site["gmail.users.messages.list"]["file"] == "mail/helpers.py" and site["gmail.users.messages.list"]["function"] == "find"


def test_test_code_is_left_out(data):
    assert not {"gmail.users.messages.delete", "gmail.users.messages.untrash"} & {m["method_id"] for m in data["methods"]}


def test_a_file_is_rewritten_only_for_a_real_change(tmp_path, data):
    path = tmp_path / "x.json"
    assert compare.write(path, data) and not compare.write(path, data | {"checked_at": "2027-01-01T00:00:00Z"})
    assert json.loads(path.read_text())["checked_at"] == "2026-12-22T00:00:00Z"
    assert compare.write(path, data | {"commit": "0" * 40})


def test_statuses_and_notes_are_those_of_the_coverage_map(data):
    known = {m["method_id"]: m for m in json.loads((ROOT / "data/coverage.json").read_text())["methods"]}
    for m in data["methods"]:
        k = known[m["method_id"]]
        assert (m["v1"], m["v1self"], m["note"]) == (k["status_v1"], k["status_v1self"], k["note"])


def test_a_failed_clone_keeps_the_old_file_and_is_reported(tmp_path, monkeypatch, capsys):
    def no_network(*cmd, **kw):
        raise RuntimeError("no network")
    monkeypatch.setattr(compare, "run", no_network)
    (tmp_path / "google-workspace-mcp.json").write_text("{}")
    assert compare.main(["--out", str(tmp_path), "--only", "google-workspace-mcp"]) == 1
    assert (tmp_path / "google-workspace-mcp.json").read_text() == "{}" and "::warning::" in capsys.readouterr().out


def test_the_list_of_projects_is_well_formed():
    projects = json.loads((ROOT / "compare/projects.json").read_text())["projects"]
    assert len({p["slug"] for p in projects}) == len(projects) and all({"slug", "name", "repo", "exclude"} <= set(p) for p in projects)


# ------------------------------------------------------------ more ways to register a tool

AGENT_KIT = """
class Mail(Toolkit):
    def __init__(self, service, drafts=True):
        tools = [self.read]
        if drafts:
            tools.append(self.draft)
        async_tools = []
        async_tools.append((self.aread, "read"))
        self.later = [self.unlisted]
        super().__init__(tools=tools)

    def read(self):
        return self._fetch()

    async def aread(self):
        return self.service.users().threads().get(id=1)

    def draft(self):
        return self.service.users().drafts().create()

    def unlisted(self):
        return self.service.users().labels().list()

    def _fetch(self):
        return self.service.users().messages().get(id=1)

@tool(annotations=1)
def sender(service):
    return service.users().messages().send()

def tool(annotations=None):
    def decorator(func):
        return mcp.tool(annotations=annotations)(func)
    return decorator
"""


def test_python_toolkits_and_a_projects_own_tool_decorator(tmp_path):
    (tmp_path / "kit.py").write_text(AGENT_KIT)
    tools = compare.ToolMap(tmp_path, ["kit.py"])
    assert set(tools.tools) == {"read", "draft", "sender"}
    at = {call: tools.at("kit.py", next(i for i, text in enumerate(AGENT_KIT.split("\n"), 1) if call in text))["tools"]
          for call in ("messages().get", "threads().get", "drafts()", "labels()", "send()")}
    assert at == {"messages().get": ["read"], "threads().get": ["read"], "drafts()": ["draft"], "labels()": [], "send()": ["sender"]}


SCRIPT = {
    "tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
    "src/server.ts": """
import { google } from "googleapis";
import { listLabels, orphan } from "@/helpers";
import { HANDLERS } from "./registry";
const gmail = google.gmail({ version: "v1" });
server.registerTool("list-labels", { title: "x" }, async () => listLabels(gmail));
server.addTool({ name: "readMail", execute: async () => gmail.users.messages.get({ id: "1" }) });
export function unused() { return orphan(gmail); }
""",
    "src/helpers.ts": """
export const listLabels = async (gmail: any) => gmail.users.labels.list({ userId: "me" });
export function orphan(gmail: any) { return gmail.users.labels.delete({ id: "1" }); }
""",
    "src/registry.ts": """
import { TrashHandler } from "./handler.js";
export const HANDLERS = [{ name: "trash", description: "x", handler: TrashHandler }];
""",
    "src/handler.ts": """
abstract class Base { abstract runTool(gmail: any): Promise<any>; helper(gmail: any) { return gmail.users.drafts.list({ userId: "me" }); } }
export class TrashHandler extends Base {
  async runTool(gmail: any) { await this.helper(gmail); return this.go(gmail); }
  private go(gmail: any) { return gmail.users.messages.trash({ id: "1" }); }
  idle(gmail: any) { return gmail.users.messages.untrash({ id: "1" }); }
}
""",
    "src/switch.ts": """
export const definitions = [{ name: "deleteRange", inputSchema: {} }, { name: "send", inputSchema: {} }, { name: "sendNow", inputSchema: {} }];
export async function handle(toolName: string, docs: any, sheets: any, gmail: any) {
  switch (toolName) {
    case "deleteRange": {
      const insertText: { text: string } = { text: "x" };
      return docs.documents.batchUpdate({ requestBody: { requests: [{ deleteContentRange: { range: {} } }, { insertText }] } });
    }
    case "send":
    case "sendNow":
      return gmail.users.messages.send({ userId: "me" });
  }
}
""",
    "src/cells.ts": """
import { google } from "googleapis";
const sheets = google.sheets({ version: "v4" });
export const cells = () => sheets.spreadsheets.values.get({ range: "A1" });
""",
    "src/server.test.ts": "gmail.users.messages.delete({ id: '1' });\n",
    "other/tool.ts": "gmail.users.history.list({ userId: 'me' });\n",
}


@pytest.fixture
def script(tmp_path):
    root = tmp_path / "src-of-project"
    for name, text in SCRIPT.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)
    return root


def compared(root, **entry):
    return compare.compare({"slug": "x", "name": "x", "repo": "a/x", "exclude": [], **entry}, root, ROOT / "data/coverage.json", "2026-12-22T00:00:00Z")


def test_typescript_calls_get_the_tools_whose_code_leads_to_them(script):
    data = compared(script)
    got = {m["method_id"].split(".", 1)[1].removeprefix("users."): m["project_tools"] for m in data["methods"]}
    assert got == {
        "labels.list": ["list-labels"],                     # registerTool, through a path alias of the tsconfig
        "messages.get": ["readMail"],                       # addTool({ name, execute })
        "labels.delete": [],                                # no tool leads to `orphan`
        "messages.trash": ["trash"],                        # a handler class: the method its base class leaves open
        "drafts.list": ["trash"],                           # a method of the base class
        "messages.untrash": [],                             # a method that nobody calls
        "documents.batchUpdate": ["deleteRange"],           # the case of a switch over tool names
        "documents.batchUpdate#deleteContentRange": ["deleteRange"],
        "documents.batchUpdate#insertText": ["deleteRange"],   # a variable that becomes the request
        "messages.send": ["send", "sendNow"],               # two tools with one body
        "spreadsheets.values.get": [],
        "history.list": [],
    }
    # `case "deleteRange"` has the name of a Sheets request, but it is the label of a Docs tool.
    assert [(n["file"], n["name"]) for n in data["not_requests"]] == [("src/switch.ts", "deleteRange")]
    site = {m["method_id"]: m["sites"][0] for m in data["methods"]}
    assert site["gmail.users.messages.trash"]["function"] == "TrashHandler.go" and site["gmail.users.messages.get"]["in_tool"]


def test_only_one_folder_and_an_app_without_tools(script):
    data = compared(script, kind="app", about="an app", only=["src"])
    assert "gmail.users.history.list" not in {m["method_id"] for m in data["methods"]}
    assert not any(m["project_tools"] for m in data["methods"]) and data["project_tools_found"] == 0
    assert {s["file"] for m in data["methods"] for s in m["sites"]} == {"src/server.ts", "src/helpers.ts", "src/handler.ts", "src/switch.ts", "src/cells.ts"}
    assert data["project"]["kind"] == "app" and data["project"]["only"] == ["src"]


def test_the_scanner_skips_the_same_test_files():
    source = (ROOT / "site/scan/wsgap.js").read_text(encoding="utf-8")
    rule = source.split("const TEST_FILE = /", 1)[1].split("$/;", 1)[0] + "$"
    assert rule.replace("\\/", "/") == compare.TEST_FILE.pattern
