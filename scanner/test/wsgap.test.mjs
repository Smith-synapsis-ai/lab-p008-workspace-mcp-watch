// Each fixture says at the end of a line what must be found there: `=> method_id` or, when the
// scanner should not choose, `=> id|id`. Any other finding fails the test.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildIndex, productHints, scanFiles, scanSource, summaryText, toMarkdown } from "../../site/scan/wsgap.js";

const coverage = JSON.parse(readFileSync(new URL("../../data/coverage.json", import.meta.url), "utf8"));
const index = buildIndex(coverage);
const dir = new URL("./fixtures/", import.meta.url);
const read = (f) => readFileSync(new URL(f, dir), "utf8");
const ids = (code, name) => scanSource(code, name, index).findings.map((f) => f.candidates.join("|"));

for (const file of readdirSync(fileURLToPath(dir))) {
  test(`fixture ${file}`, () => {
    const text = read(file);
    const want = text.split("\n").flatMap((l, i) => { const m = /=> ([\w.#|]+)$/.exec(l); return m ? [`${i + 1} ${m[1]}`] : []; });
    const got = scanSource(text, file, index).findings.map((f) => `${f.line} ${f.candidates.join("|")}`);
    assert.deepEqual(got.sort(), want.sort());
  });
}

test("statuses, tools and notes come from the coverage map", () => {
  const [f] = scanSource(read("gmail_client.py"), "a.py", index).findings;
  const row = coverage.methods.find((m) => m.method_id === "gmail.users.messages.send");
  assert.equal(f.v1, row.status_v1);
  assert.equal(f.v1self, row.status_v1self);
  assert.deepEqual(f.tools.map((t) => t.name), row.tools.map((t) => t.name));
  assert.equal(f.confidence, "high");
});

test("when Google changes a tool, the answer changes", () => {
  const changed = structuredClone(coverage);
  Object.assign(changed.methods.find((m) => m.method_id === "gmail.users.messages.send"), { status_v1: "missing", tools: [] });
  const r = scanFiles([{ name: "a.js", text: "gmail.users.messages.send({})" }], changed);
  assert.equal(r.findings[0].v1, "missing");
  assert.equal(r.summary.v1.missing, 1);
});

test("a call that fits two APIs lists both and counts as neither", () => {
  const r = scanFiles([{ name: "ambiguous.py", text: read("ambiguous.py") }], coverage);
  assert.equal(r.findings[0].method_id, null);
  assert.equal(r.summary.v1.ambiguous, 1);
  assert.equal(r.summary.v1.covered + r.summary.v1.partial + r.summary.v1.missing, 1);
  assert.match(summaryText(r.summary), /1 could be more than one method/);
});

test("pasted snippets without a file name", () => {
  assert.deepEqual(ids("service.users().messages().send(userId='me', body=m).execute()"), ["gmail.users.messages.send"]);
  assert.deepEqual(ids("drive.files.list({ q })"), ["drive.files.list"]);
  assert.deepEqual(ids("curl -X DELETE https://www.googleapis.com/drive/v3/files/abc"), ["drive.files.delete"]);
  assert.deepEqual(ids("service.files().list(q='x').execute()"), ["drive.files.list"]);
  assert.deepEqual(ids("client.files.list()"), []);
  assert.deepEqual(ids(""), []);
});

test("a match on the method name alone is low confidence", () => {
  const [f] = scanSource("service.files().list(q='x').execute()", undefined, index).findings;
  assert.equal(f.confidence, "low");
});

test("a helper file is judged with the products of its project", () => {
  const files = [{ name: "auth.js", text: 'const { drive } = require("@googleapis/drive");' }, { name: "x.js", text: "client.files.list()" }];
  const r = scanFiles(files, coverage);
  assert.deepEqual(r.findings.map((f) => [f.file, f.method_id, f.confidence]), [["x.js", "drive.files.list", "low"]]);
});

test("Drive v2 calls say that they are v2", () => {
  const r = scanSource("const d = google.drive('v2'); d.files.insert({}); fetch('https://www.googleapis.com/drive/v2/files/x', {method: 'PUT'})", "a.js", index);
  assert.deepEqual(r.findings.map((f) => f.method_id), ["drive.files.create", "drive.files.update"]);
  assert.ok(r.findings.every((f) => /v2/.test(f.remark)));
});

test("an unknown Workspace URL is listed, not dropped", () => {
  const r = scanSource('fetch("https://gmail.googleapis.com/gmail/v1/users/me/nonsense/x/y?key=SECRET")', "a.js", index);
  assert.equal(r.findings.length, 0);
  assert.deepEqual(r.unmatched.map((u) => u.url), ["gmail.googleapis.com/gmail/v1/users/me/nonsense/x/y"]);
});

test("reports carry no query strings and no arguments, which may hold secrets", () => {
  const code = 'google.drive({ version: "v3", auth: "SECRET1" }).files.list({ key: "SECRET2" });\nfetch("https://www.googleapis.com/drive/v3/files?key=SECRET3");';
  const r = scanFiles([{ name: "a.js", text: code }], coverage);
  assert.equal(r.findings.length, 2);
  assert.doesNotMatch(toMarkdown(r) + JSON.stringify(r), /SECRET/);
});

test("Markdown keeps the table intact when a file name holds a pipe or a tag", () => {
  const md = toMarkdown(scanFiles([{ name: "a|b<img>.js", text: "gmail.users.messages.send({})" }], coverage));
  const row = md.split("\n").find((l) => l.includes("gmail.users.messages.send"));
  assert.equal(row.replace(/\\\|/g, "").split("|").length, 9);
  assert.doesNotMatch(md, /<img>/);
});

test("every REST method in the map is found through its URL and through a client call", () => {
  const lost = [];
  for (const m of coverage.methods.filter((x) => !x.method_id.includes("#"))) {
    const host = ["calendar", "drive"].includes(m.product) ? "www" : m.product;
    const url = `https://${host}.googleapis.com/${m.path.replace(/\{[^}]*\}/g, "abc")}`;
    const a = ids(`fetch("${url}", { method: "${m.http_method}" })`, "a.js"), b = ids(`${m.product}.${m.method_id.split(".").slice(1).join(".")}({})`, "a.js");
    if (a.join() !== m.method_id) lost.push(`url ${m.method_id}: ${a}`);
    if (b.join() !== m.method_id) lost.push(`call ${m.method_id}: ${b}`);
  }
  assert.deepEqual(lost, []);
});

test("every batchUpdate request type in the map is found", () => {
  const lost = [];
  for (const m of coverage.methods.filter((x) => x.method_id.includes("#"))) {
    const [id, type] = m.method_id.split("#");
    if (!ids(`${id}({ requests: [{ ${type}: {} }] })`, "a.js").includes(m.method_id)) lost.push(m.method_id);
  }
  assert.deepEqual(lost, []);
});

test("a large file is scanned in reasonable time", () => {
  const big = (read("node_client.ts") + read("raw_urls.js")).repeat(120), t = Date.now();
  assert.ok(scanSource(big, "big.ts", index).findings.length > 1000);
  assert.ok(Date.now() - t < 15000, `${Date.now() - t} ms for ${big.length} characters`);
});

test("hints read imports and scopes", () => {
  assert.deepEqual([...productHints('import "google.golang.org/api/people/v1"; x("https://www.googleapis.com/auth/spreadsheets")')].sort(), ["people", "sheets"]);
});

test("a request type that Docs and Slides share is settled by the file's path, with less confidence", () => {
  const edit = "edits = [{'insertText': {'text': 'a'}}]\n";
  const files = [{ name: "auth.py", text: "build('docs', 'v1')\nbuild('slides', 'v1')" }, { name: "gdocs/write.py", text: edit }, { name: "write.py", text: edit }];
  const r = scanFiles(files, coverage).findings;
  assert.deepEqual(r.map((f) => [f.file, f.candidates.length, f.confidence]), [["gdocs/write.py", 1, "low"], ["write.py", 2, "low"]]);
});
