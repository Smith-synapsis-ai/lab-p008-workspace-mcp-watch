#!/usr/bin/env python3
"""Scan open-source projects for Workspace REST calls and write data/compare/<slug>.json.

    python3 tools/compare.py                       every project in compare/projects.json
    python3 tools/compare.py --only <slug>
    python3 tools/compare.py --checkout <dir>      use this checkout instead of a fresh clone (one project)
    python3 tools/compare.py --only <slug> --accept-drop
                                                   publish a much lower count, after a check by hand

To add a project, add an entry to compare/projects.json:
    slug, name, repo   the page's folder, the name on the page, owner/name on GitHub
    exclude            folders or files that are not part of the product, such as tests
    exclude_why        optional: for an excluded name that is not a test, why it is not part of the comparison
    only               optional: the folders to read, when the rest of the repository does something else
    kind, about        optional: "server" (the default, an MCP server), or "app" or "framework" with a few words that say what it is
    not_in_map         optional: Google APIs the project calls that our map does not cover
    moved              optional, set by hand after the project moved to Google's MCP servers: {"date": "2027-01-31",
                       "url": the merged pull request or the commit, "note": optional, one or two sentences}

Two cases keep the published numbers instead of new ones:
    changed   the scan finds half of the published methods or fewer, or none. The data keeps its old numbers and gets
              a `changed` block, the page says so, and data/compare/_pending.json lists the project until a later scan
              finds more again, or someone runs --accept-drop, sets `moved` or removes the project.
              Not when `only` or `exclude` was edited: then the old and the new count are not about the same code.
    moved     the project is not scanned any more. Its last numbers stay, labelled as those before the move.

For each project: a shallow clone of the default branch, scanner/cli.mjs over it, and one entry per
REST method with the statuses and notes of data/coverage.json and every call site. Each call site
also gets the tools of the project whose code leads to it: ToolMap below reads Python, tools/tsmap.mjs
reads TypeScript and JavaScript. An app has no tools, so its call sites have only the function.
The project's code is read, never run. A file is rewritten only when something other than the time
of the check changed. Standard library only, plus git, node and, for projects in TypeScript, the
`typescript` package (npm install --no-save typescript).
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCANNER = ROOT / "scanner" / "cli.mjs"
PAGES = "https://smith-synapsis-ai.github.io/lab-p008-workspace-mcp-watch/"
# Test code that is not in a folder named in `exclude`.
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|testdata)/|(^|/)(test_[^/]*|conftest)\.py$|_test\.(py|go)$|\.(test|spec)\.[cm]?[jt]sx?$")
# Our own notes name Google's policy with these words; such a gap is a rule, not a tool that may come later.
POLICY = "permanent deletion is blocked for third-party agents"
DROP = 0.5                                                             # a count this much lower (or more) waits for a check by hand
PENDING = "_pending.json"                                              # no slug can have this name
RANK = {"high": 0, "medium": 1, "low": 2}
KINDS = ("server", "app", "framework")
SCRIPT = re.compile(r"(?<!\.d)\.[cm]?[jt]sx?$")


# ------------------------------------------------------------------ which MCP tool leads to a line

class ToolMap:
    """Maps a line of Python code to the MCP tools whose code leads to it.

    A tool is a function registered with a decorator named `tool` (`@server.tool`, `@mcp.tool(...)`, `@tool`),
    or passed to one (`server.tool(...)(function)`), also inside a factory that names its tools with an f-string,
    or a method that the constructor of its class puts in a list of tools (`tools.append(self.search)`).
    A helper is linked to a tool only through names that resolve: the same module, an import from
    another module of the project, or a method of a project class that the same code names.
    What does not resolve is left out, so a line can have no tool; it never gets a guessed one.
    """

    def __init__(self, root: Path, files):
        self.modules, self.spans, self.refs, self.tools, self.classes = {}, {}, {}, {}, {}
        self.pending = []                                              # links to add once every class is known
        for path in files:
            try:
                tree = ast.parse((root / path).read_text(encoding="utf-8"))
            except (SyntaxError, ValueError, OSError, RecursionError):
                continue
            name = path[:-3].replace("/", ".")
            self.modules[name.removesuffix(".__init__")] = (path, tree)
        self.names = {m: self._top_level(m, tree) for m, (_, tree) in self.modules.items()}
        for m, (path, tree) in self.modules.items():
            self._read(m, path, tree)
        for node, names, attrs, owner, near in self.pending:
            self.refs.setdefault(node, set()).update(self._link(names, attrs, owner, near))
        for m, (path, tree) in self.modules.items():
            self._factories(m, path, tree)
        self.reached = {}
        for tool, starts in self.tools.items():
            seen, todo = set(), list(starts)
            while todo:
                node = todo.pop()
                if node not in seen:
                    seen.add(node)
                    todo += self.refs.get(node, ())
            for node in seen:
                self.reached.setdefault(node, set()).add(tool)

    def at(self, path: str, line: int) -> dict:
        """{'tools': [...], 'function': enclosing function or None, 'direct': the call is in the tool's own function}"""
        spans = [s for s in self.spans.get(path, []) if s[0] <= line <= s[1]]
        if not spans:
            return {"tools": [], "function": None, "direct": False}
        _, _, node, label = max(spans, key=lambda s: s[0])
        return {"tools": sorted(self.reached.get(node, ())), "function": label, "direct": any(node in s for s in self.tools.values())}

    # -- names

    def _top_level(self, module, tree):
        """name -> node, for what the module defines or imports from the project."""
        out = {}
        package = module.split(".")[:-1] if not self.modules[module][0].endswith("__init__.py") else module.split(".")
        for st in ast.walk(tree):
            if isinstance(st, ast.ImportFrom):
                base = ".".join((package[:len(package) - st.level + 1] if st.level else []) + ([st.module] if st.module else []))
                for a in st.names:
                    full = f"{base}.{a.name}" if base else a.name
                    if full in self.modules:
                        out[a.asname or a.name] = ("module", full)
                    elif base in self.modules:
                        out[a.asname or a.name] = (base, a.name)
            elif isinstance(st, ast.Import):
                for a in st.names:
                    if a.name in self.modules and (a.asname or "." not in a.name):
                        out[a.asname or a.name] = ("module", a.name)
        for st in tree.body:
            for name in self._defined(st):
                out[name] = (module, name)
        return out

    @staticmethod
    def _defined(st):
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return [st.name]
        targets = st.targets if isinstance(st, ast.Assign) else [st.target] if isinstance(st, ast.AnnAssign) else []
        return [t.id for t in targets if isinstance(t, ast.Name)]

    def _resolve(self, node, hops=6):
        """Follow re-exports: `from .helpers import x` in a package's __init__."""
        while hops and node[0] in self.names:
            nxt = self.names[node[0]].get(node[1])
            if not nxt or nxt == node or nxt[0] == "module":
                break
            node, hops = nxt, hops - 1
        return node

    def _refs(self, module, tree, local=frozenset()):
        """(nodes, attribute names) that this code uses. `local` names are parameters or variables, not functions."""
        names, out, attrs = self.names[module], set(), set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in names and n.id not in local and names[n.id][0] != "module":
                out.add(self._resolve(names[n.id]))
            elif isinstance(n, ast.Attribute):
                target = names.get(n.value.id) if isinstance(n.value, ast.Name) and n.value.id not in local else None
                if target and target[0] == "module":
                    out.add(self._resolve((target[1], n.attr)))
                else:
                    attrs.add(n.attr)
        return out, attrs

    # -- definitions

    def _read(self, module, path, tree):
        for st in tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._function(module, path, st, (module, st.name), st.name)
            elif isinstance(st, ast.ClassDef):
                node = (module, st.name)
                methods = [s for s in st.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
                self.classes[node] = {m.name for m in methods}
                whole = self._refs(module, st)[0]                      # classes that any method of this class names
                for m in methods:
                    self._function(module, path, m, (module, f"{st.name}.{m.name}"), f"{st.name}.{m.name}", owner=node, near=whole)
                self.refs[node] = {(module, f"{st.name}.__init__")} if "__init__" in self.classes[node] else set()
                for name, method in self._listed(next((m for m in methods if m.name == "__init__"), None)):
                    if method in self.classes[node]:
                        self.tools.setdefault(name, set()).add((module, f"{st.name}.{method}"))
            else:
                for name in self._defined(st):
                    self.pending.append(((module, name), *self._refs(module, st), None, frozenset()))
                value = getattr(st, "value", None)                     # server.tool(...)(function) at the top level
                for func, given in self._registrations(value):
                    if func in self.names[module]:
                        self.tools.setdefault(given or func, set()).add(self._resolve(self.names[module][func]))

    def _function(self, module, path, fn, node, label, owner=None, near=frozenset()):
        self.spans.setdefault(path, []).append((min([fn.lineno] + [d.lineno for d in fn.decorator_list]), fn.end_lineno, node, label))
        self.pending.append((node, *self._refs(module, fn, self._locals(fn)), owner, near))
        name = self._tool_name(fn)
        if name:
            self.tools.setdefault(name, set()).add(node)

    @staticmethod
    def _locals(fn):
        a = fn.args
        names = {x.arg for x in a.args + a.posonlyargs + a.kwonlyargs + [a.vararg, a.kwarg] if x}
        inner = {n.name for n in ast.walk(fn) if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        return frozenset(names | inner | {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)})

    def _link(self, out, attrs, owner=None, near=frozenset()):
        """Add the methods: `x.save()` counts for a class of the project that this code (or its class) names."""
        links = set(out)
        for cls in {n for n in set(out) | set(near) if n in self.classes} | ({owner} if owner else set()):
            links |= {(cls[0], f"{cls[1]}.{a}") for a in attrs & self.classes[cls]}
        return links

    @staticmethod
    def _tool_name(fn):
        for d in fn.decorator_list:
            call = d if isinstance(d, ast.Call) else None
            target = call.func if call else d
            if (target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", None)) == "tool":
                return ToolMap._given_name(call) or fn.name
        return None

    @staticmethod
    def _given_name(call):
        if call:
            for value in [k.value for k in call.keywords if k.arg == "name"] + call.args[:1]:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return value.value
        return None

    @staticmethod
    def _registrations(tree):
        """(function name, tool name or None) for each `x.tool(...)(function)`."""
        for n in ast.walk(tree) if tree is not None else ():
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Call) and isinstance(n.func.func, ast.Attribute) and n.func.func.attr == "tool"
                    and n.args and isinstance(n.args[0], ast.Name)):
                yield n.args[0].id, ToolMap._given_name(n.func)

    @staticmethod
    def _listed(init):
        """(tool name, method) for `tools.append(self.x)`, `tools.append((self.x, "name"))` and `tools = [self.x, ...]`; the list's name ends in "tools"."""
        out = set()
        for n in ast.walk(init) if init else ():
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "append" and isinstance(n.func.value, ast.Name):
                name, values = n.func.value.id, n.args
            elif isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.List):
                target = n.targets[0] if isinstance(n, ast.Assign) else n.target
                name, values = getattr(target, "id", ""), n.value.elts
            else:
                continue
            if name.endswith("tools"):
                for v in values:
                    method, given = v.elts if isinstance(v, ast.Tuple) and len(v.elts) == 2 else (v, None)
                    if isinstance(method, ast.Attribute) and isinstance(method.value, ast.Name) and method.value.id == "self":
                        out.add((given.value if isinstance(given, ast.Constant) else method.attr, method.attr))
        return out

    # -- factories: def make_tools(app): ...; f.__name__ = f"list_{app}"; server.tool()(f)

    def _factories(self, module, path, tree):
        for fn in [s for s in tree.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            given = dict(self._registrations(fn))
            if not given:
                continue
            nested = [n for n in ast.walk(fn) if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in given]
            params = [a.arg for a in fn.args.posonlyargs + fn.args.args]
            strings = {t.id: s.value for s in ast.walk(fn) if isinstance(s, ast.Assign) for t in s.targets if isinstance(t, ast.Name)}
            renamed = {t.value.id: s.value for s in ast.walk(fn) if isinstance(s, ast.Assign) for t in s.targets
                       if isinstance(t, ast.Attribute) and t.attr == "__name__" and isinstance(t.value, ast.Name)}
            for user, (_, other) in self.modules.items():
                for call in [n for n in ast.walk(other) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                             and self._resolve(self.names[user].get(n.func.id, ("", ""))) == (module, fn.name)]:
                    bound = dict(zip(params, call.args)) | {k.arg: k.value for k in call.keywords if k.arg}
                    values = {k: v.value for k, v in bound.items() if isinstance(v, ast.Constant)}
                    passed = set().union(*(self._link(*self._refs(user, v)) for v in bound.values())) if bound else set()
                    for func, name in given.items():
                        name = name or self._text(renamed.get(func), values, strings) or (func if func not in renamed and func in {n.name for n in nested} else None)
                        if not name:
                            continue
                        for n in (x for x in nested if x.name == func):
                            node = (module, f"{fn.name}.{func}@{n.lineno}")
                            self.refs[node] = self._link(*self._refs(module, n, self._locals(n) | set(params)))
                            if not any(s[2] == node for s in self.spans.get(path, [])):
                                self.spans.setdefault(path, []).append((n.lineno, n.end_lineno, node, func))
                            self.tools.setdefault(name, set()).add(node)
                        self.tools.setdefault(name, set()).update(passed)

    @staticmethod
    def _text(expr, values, strings, hops=4):
        """The string that `expr` has when the factory is called with `values`, or None."""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return expr.value
        if isinstance(expr, ast.Name) and hops:
            return values.get(expr.id) or ToolMap._text(strings.get(expr.id), values, strings, hops - 1)
        if isinstance(expr, ast.JoinedStr):
            parts = [ToolMap._text(p.value if isinstance(p, ast.FormattedValue) else p, values, strings, hops) for p in expr.values]
            return None if None in parts else "".join(parts)
        return None


# ------------------------------------------------------------------ one project

def run(*cmd, **kw) -> str:
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True, timeout=600, **kw).stdout


def scan(checkout: Path, project: dict, coverage: Path) -> dict:
    args = [a for name in project.get("exclude", []) for a in ("--exclude", name)]
    out = {"findings": [], "unmatched": [], "not_requests": [], "files": 0}
    for folder in project.get("only") or [""]:
        target = checkout / folder
        result = json.loads(run("node", SCANNER, "--format", "json", "--include-tests", "--coverage", coverage, *args, target, cwd=ROOT))
        out["files"] += result["files"]
        for key in ("findings", "unmatched", "not_requests"):
            for entry in result[key]:                                  # names start inside the project
                entry["file"] = (f"{folder}/" if folder else "") + entry["file"].split(target.name + "/", 1)[-1]
                if not TEST_FILE.search(entry["file"]):
                    out[key].append(entry)
    return out


def code_files(checkout: Path, project: dict) -> list[str]:
    """The project's own code, without what the scan leaves out."""
    skip, out = set(project.get("exclude", [])) | {"node_modules"}, []
    for folder in project.get("only") or [""]:
        found = (p.relative_to(checkout).as_posix() for p in sorted((checkout / folder).rglob("*")) if (p.suffix == ".py" or SCRIPT.search(p.name)) and p.is_file() and not p.is_symlink())
        out += [p for p in found if not skip & set(p.split("/")) and not TEST_FILE.search(p)]
    return out


def spot(f) -> tuple:
    return f["file"], f["line"], f["method_id"] or ""


def places(checkout: Path, project: dict, findings) -> tuple[dict, int]:
    """{(file, line, method): {'tools', 'function', 'direct', 'key'}} and how many tools the project has. `key` false: not a request, see tsmap.mjs."""
    files, tools = code_files(checkout, project), set()
    python = ToolMap(checkout, [p for p in files if p.endswith(".py")])
    where = {spot(f): python.at(f["file"], f["line"]) for f in findings}
    tools |= set(python.tools)
    script = sorted(k for k in where if SCRIPT.search(k[0]))
    if script:
        calls = {spot(f): f["call"] for f in findings}
        ask = {"files": [p for p in files if not p.endswith(".py")], "sites": [{"file": f, "line": n, "call": calls[f, n, mid], "name": mid.partition("#")[2]} for f, n, mid in script]}
        answer = json.loads(run("node", ROOT / "tools" / "tsmap.mjs", checkout, *(project.get("only") or [])[:1], cwd=ROOT, input=json.dumps(ask)))
        where.update(zip(script, answer["sites"]))
        tools |= set(answer["tools"])
    if project.get("kind") == "app":                                   # it can still hold objects that look like tools
        where, tools = {k: v | {"tools": [], "direct": False} for k, v in where.items()}, set()
    return where, len(tools)


def counts(methods) -> dict:
    return {"methods": len(methods), "request_types": sum("#" in m["method_id"] for m in methods), "call_sites": sum(len(m["sites"]) for m in methods),
            **{ep: {s: sum(m[ep] == s for m in methods) for s in ("covered", "partial", "missing")} for ep in ("v1", "v1self")},
            "policy": sum(m["policy"] for m in methods)}


def compare(project: dict, checkout: Path, coverage_file: Path, now: str) -> dict:
    coverage = json.loads(coverage_file.read_text(encoding="utf-8"))
    known = {m["method_id"]: m for m in coverage["methods"]}
    result = scan(checkout, project, coverage_file)
    spots, tools_found = places(checkout, project, result["findings"])

    def site(f):
        where = spots[spot(f)]
        return {"file": f["file"], "line": f["line"], "call": f["call"], "confidence": f["confidence"], "why": f["why"],
                "function": where["function"], "in_tool": where["direct"], "project_tools": where["tools"]}

    by_id = {}
    for f in result["findings"]:
        if f["method_id"] and spots[spot(f)].get("key", True):
            by_id.setdefault(f["method_id"], []).append(site(f))
    # The scanner leaves out most names that are not requests; the compiler (tsmap.mjs) finds the rest.
    others = result["not_requests"] + [{"file": f["file"], "line": f["line"], "name": f["call"]} for f in result["findings"] if not spots[spot(f)].get("key", True)]
    methods = []
    for mid, sites in sorted(by_id.items()):
        m = known[mid]
        sites.sort(key=lambda s: (s["file"], s["line"], s["call"]))
        methods.append({
            "method_id": mid, "product": m["product"], "http_method": m["http_method"], "summary": m["summary"], "rest_doc": m["rest_doc"],
            "v1": m["status_v1"], "v1self": m["status_v1self"], "google_tools": m["tools"], "note": m["note"], "note_v1self": m["note_v1self"],
            "policy": POLICY in (m["note"] or "").lower(),
            "confidence": min((s["confidence"] for s in sites), key=RANK.get),
            "project_tools": sorted({t for s in sites for t in s["project_tools"]}), "sites": sites})
    sha, when = run("git", "-C", checkout, "log", "-1", "--format=%H %ct").split()
    return {
        "schema": 1, "page": f"{PAGES}compare/{project['slug']}/", "license": "CC0-1.0",
        "project": {k: project[k] for k in ("slug", "name", "repo")} | {"url": f"https://github.com/{project['repo']}", "not_in_map": project.get("not_in_map", [])}
        | {k: project[k] for k in ("kind", "about", "only", "exclude_why") if k in project},
        "commit": sha, "commit_date": stamp(datetime.fromtimestamp(int(when), timezone.utc)), "checked_at": now,
        "coverage_checked": coverage["live_fetched_at"], "excluded": project.get("exclude", []), "files_read": result["files"],
        "project_tools_found": tools_found, "counts": counts(methods), "methods": methods,
        "ambiguous": [site(f) | {"candidates": f["candidates"]} for f in result["findings"] if not f["method_id"]],
        "unmatched_urls": result["unmatched"],
    } | ({"not_requests": sorted(others, key=lambda o: (o["file"], o["line"]))} if others else {})


def stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def with_state(data: dict, **state) -> dict:
    """The published data with a `changed` or `moved` block near the top, in place of an earlier one."""
    return {"schema": data["schema"], **state} | {k: v for k, v in data.items() if k not in ("changed", "moved")}


def scope(data: dict) -> tuple:
    return data["project"].get("only", []), data["excluded"]


def guarded(old: dict | None, new: dict, accept: bool = False) -> dict:
    """What to publish: the new data, or the old data with a `changed` block when the count fell by half or more."""
    n = new["counts"]["methods"]
    if old and scope(old) == scope(new) and not accept:
        before = old["counts"]["methods"]
        if n <= before * (1 - DROP):
            if old["commit"] == new["commit"]:
                raise RuntimeError(f"{before} -> {n} methods at the same commit, so our scan changed, not the project; the old data stays (--accept-drop publishes the new)")
            block = old.get("changed", {})
            if block.get("new_methods") != n:                          # the same drop, seen again the next day, keeps its date
                block = {"date": new["checked_at"][:10], "old_commit": old["commit"], "new_commit": new["commit"], "old_methods": before, "new_methods": n}
            return with_state(old, changed=block)
    if not n:
        raise RuntimeError("the scan found no Workspace call; did the project move its code?")
    return new


def moved(old: dict | None, project: dict) -> dict:
    """The last published data, labelled as the numbers before the move."""
    m = project["moved"]
    if not (isinstance(m, dict) and {"date", "url"} <= set(m) <= {"date", "url", "note"} and all(isinstance(v, str) and v for v in m.values())
            and re.fullmatch(rf"https://github\.com/{re.escape(project['repo'])}/(pull/\d+|commit/[0-9a-f]{{7,40}})", m["url"])):
        raise RuntimeError("moved is not in the expected form")
    if m["date"] != date.fromisoformat(m["date"]).isoformat() or m["date"] > datetime.now(timezone.utc).date().isoformat():
        raise RuntimeError("the date of moved is not a past day as YYYY-MM-DD")
    if not old:
        raise RuntimeError("moved needs published numbers: first scan the last commit before the move, with --checkout and without moved")
    if old["commit_date"][:10] > m["date"]:
        raise RuntimeError(f"the published numbers are from {old['commit_date'][:10]}, after the move; first scan the last commit before it, with --checkout and without moved")
    return with_state(old, moved=m)


def pending(out: Path, projects) -> dict:
    """The projects whose drop nobody has checked yet, read from their published files."""
    found = [json.loads(path.read_text(encoding="utf-8")) for p in projects if (path := out / f"{p['slug']}.json").exists()]
    return {"schema": 1, "about": "Projects whose method count fell by half or more: the published numbers are the old ones until someone checks.",
            "pending": [{"slug": d["project"]["slug"], "repo": d["project"]["repo"]} | d["changed"] for d in found if "changed" in d]}


def write(path: Path, new: dict) -> bool:
    """Write unless only the time of the check changed."""
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if old | {"checked_at": None} == new | {"checked_at": None}:
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--projects", type=Path, default=ROOT / "compare" / "projects.json")
    ap.add_argument("--coverage", type=Path, default=ROOT / "data" / "coverage.json")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "compare")
    ap.add_argument("--only", help="slug of one project")
    ap.add_argument("--checkout", type=Path, help="use this checkout; needs --only when there are more projects")
    ap.add_argument("--accept-drop", action="store_true", help="publish the new numbers although they are much lower; needs --only")
    args = ap.parse_args(argv)
    listed = json.loads(args.projects.read_text(encoding="utf-8"))["projects"]
    projects = [p for p in listed if args.only in (None, p["slug"])]
    if args.accept_drop and not args.only:
        ap.error("--accept-drop needs --only")
    if not projects or (args.checkout and len(projects) > 1):
        ap.error("name one project with --only")
    done = 0
    for p in projects:
        try:
            if not (re.fullmatch(r"[a-z0-9-]+", p["slug"]) and re.fullmatch(r"[\w.-]+/[\w.-]+", p["repo"])):
                raise RuntimeError("slug or repo is not in the expected form")
            if p.get("kind", "server") not in KINDS or (p.get("kind", "server") != "server" and not p.get("about")) or any(re.search(r"(^|/)\.\.(/|$)|^/", f) for f in p.get("only", [])):
                raise RuntimeError("kind, about or only is not in the expected form")
            path = args.out / f"{p['slug']}.json"
            old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
            if "moved" in p:
                data = moved(old, p)
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    checkout = args.checkout or Path(tmp) / "src"
                    if not args.checkout:
                        run("git", "clone", "--quiet", "--depth", "1", f"https://github.com/{p['repo']}.git", checkout)
                    data = guarded(old, compare(p, checkout.resolve(), args.coverage.resolve(), stamp(datetime.now(timezone.utc))), args.accept_drop)
            changed = write(path, data)
        except (RuntimeError, KeyError, ValueError, OSError, subprocess.SubprocessError) as e:
            # The page keeps the last good data and shows its dates.
            print(f"::warning::compare {p['slug']}: {e} {getattr(e, 'stderr', '') or ''}".replace("\n", " "))
            continue
        done += 1
        c, drop = data["counts"], data.get("changed")
        if drop:
            print(f"::warning::compare {p['slug']}: {drop['old_methods']} -> {drop['new_methods']} methods at {drop['new_commit'][:7]}; the page keeps the numbers of {drop['old_commit'][:7]} until someone checks")
        print(f"{p['slug']} {data['commit'][:7]}{' (before the move)' if 'moved' in data else ''}: {c['methods']} methods; v1 {c['v1']}; v1self {c['v1self']}; {'written' if changed else 'no change'}")
    if done:
        write(args.out / PENDING, pending(args.out, listed))
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
