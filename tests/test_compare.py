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
