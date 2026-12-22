// A tool, a variable or a type can have the name of a batchUpdate request type. Such a name is not a
// request. Each case holds the false match next to a real request of the same name, which must be found.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { buildIndex, scanFiles, scanSource } from "../../site/scan/wsgap.js";

const coverage = JSON.parse(readFileSync(new URL("../../data/coverage.json", import.meta.url), "utf8"));
const index = buildIndex(coverage);
const JS = 'import { google } from "googleapis";\nconst docs = google.docs("v1"), sheets = google.sheets("v4");\n';
const PY = 'docs = build("docs", "v1")\nsheets = build("sheets", "v4")\n';
const lines = (code, file) => {
  const r = scanSource(code, file, index);
  return { found: r.findings.filter((f) => f.kind === "request").map((f) => `${f.line} ${f.call}`), other: r.not_requests.map((o) => `${o.line} ${o.name}`) };
};

// title, file name, code before the case, not a request (its first line), a real request (its first line)
const CASES = [
  ["a case label, the name of the project's own tool", "a.ts", JS,
    'switch (tool) { case "deleteRange": { run(); } }', 'const requests = [{ deleteRange: { range, shiftDimension: "ROWS" } }];'],
  ["the second of two case labels", "a.ts", JS, 'switch (tool) { case "addSpreadsheetSheet": case "addSheet": { run(); } }', 'const requests = [{ "addSheet": { properties: {} } }];'],
  ["a variable with a type", "a.ts", JS, "const deleteRange: any = { startIndex, endIndex };", "const requests = [{ deleteRange: { range } }];"],
  ["the member of an interface", "a.ts", JS, "interface Rich extends docs_v1.Schema$Request { insertRichLink: { location: Location; }; }", "const requests = [{ insertRichLink: { location } }];"],
  ["a member further down in a type", "a.ts", JS, "type Body = { requests: { insertText: { text: string } }[] };", 'const body = { requests: [{ insertText: { text: "a" } }] };'],
  ["the field of a class", "a.ts", JS, "class Edit { insertText: string; }", 'class Real { requests = [{ insertText: { text: "a" } }]; }'],
  ["a parameter with a type", "a.ts", JS, "function edit(id: string, insertText: string) { run(id); }", 'edit({ id, insertText: { text: "a" } });'],
  ["the type of an object parameter", "a.ts", JS, "function edit(body: { insertText: string }) { run(body); }", 'const body = { insertText: { text: "a" } };'],
  ["one of two words", "a.js", JS, 'const label = undo ? "insertText" : "somethingElse";', 'const requests = undo ? [] : [{ "insertText": { text: "a" } }];'],
  ["a comparison in Python", "a.py", PY, 'if name == "insertText":\n  run()', 'requests = [{"insertText": {"text": "a"}}]'],
  ["a match statement in Python", "a.py", PY, 'match name:\n  case "delete" | "deleteRange":\n    run()', 'requests = [{"deleteRange": {"range": r}}]'],
  ["a parameter in Python", "a.py", PY, "def edit(name, insertText: str):", 'edit("a", {"insertText": {"text": "a"}})'],
];

for (const [title, file, before, not, real] of CASES) {
  test(`not a request: ${title}`, () => {
    const alone = lines(before + not + "\n", file);
    assert.deepEqual(alone.found, []);
    assert.ok(alone.other.length >= 1, "the name is listed as something else");
    const both = lines(before + not + "\n" + real + "\n", file), at = (before + not + "\n").split("\n").length;
    assert.equal(both.found.length, 1, `the real request is found: ${both.found}`);
    assert.ok(both.found[0].startsWith(`${at} `));
  });
}

test("a variable counts when it becomes the request under its own name", () => {
  const declared = 'const insertText: Text = { text: "a" };\n';
  assert.deepEqual(lines(JS + declared + "const requests = [{ insertText }];\n", "a.ts").found, ["3 insertText"]);
  for (const other of ["run(insertText);", "const { insertText } = tools;", 'import { insertText } from "./tools.js";', "tools.map(({ insertText }) => insertText);"]) {
    assert.deepEqual(lines(JS + declared + other + "\n", "a.ts").found, [], other);
  }
});

test("a request after a long comment, a method or a stray bracket is found", () => {
  assert.deepEqual(lines(JS + `const requests = [{ /* ${"why ".repeat(200)} */ insertText: { text: "a" } }];`, "a.ts").found, ["3 insertText"]);
  assert.deepEqual(lines(JS + 'const o = { size() { return 1; }, insertText: { text: "a" } };', "a.ts").found, ["3 insertText"]);
  assert.deepEqual(lines(JS + 'const p = <p>one ( two</p>;\nconst o = { index: 1, insertText: { text: "a" } };', "a.tsx").found, ["4 insertText"]);
});

test("named arguments and pasted fragments are still found", () => {
  assert.deepEqual(lines('"insertText": {"text": "a"}, // docs.documents.batchUpdate({', undefined).found, []); // nothing says which API
  assert.deepEqual(lines('build("docs", "v1")\n"insertText": {"text": "a"}', undefined).found, ["2 insertText"]);
  assert.deepEqual(lines('var scope = "https://www.googleapis.com/auth/documents";\nvar r = Request(insertText: InsertTextRequest(text: "a"));', "a.dart").found, ["2 insertText"]);
});

test("scanFiles lists the names it left out, apart from the findings and the counts", () => {
  const files = [{ name: "a.ts", text: JS + 'switch (tool) { case "addSheet": run(); }' }, { name: "b.ts", text: JS + "const requests = [{ addSheet: {} }];" }];
  const r = scanFiles(files, coverage);
  assert.deepEqual(r.not_requests, [{ file: "a.ts", line: 3, name: "addSheet" }]);
  assert.deepEqual(r.findings.map((f) => [f.file, f.call]), [["b.ts", "addSheet"]]);
  assert.equal(r.summary.total, 1);
});
