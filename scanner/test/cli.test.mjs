import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const CLI = fileURLToPath(new URL("../cli.mjs", import.meta.url));
const dir = mkdtempSync(path.join(tmpdir(), "wsgap-"));
after(() => rmSync(dir, { recursive: true, force: true }));
const put = (name, text) => { const f = path.join(dir, name); mkdirSync(path.dirname(f), { recursive: true }); writeFileSync(f, text); };
const run = (...args) => spawnSync(process.execPath, [CLI, ...args], { encoding: "utf8", cwd: dir });

put("app/send.js", "gmail.users.messages.send({});\n");
put("app/node_modules/x/a.js", "gmail.users.messages.trash({});\n");
put("app/.git/a.js", "gmail.users.messages.trash({});\n");
put("app/big.js", "gmail.users.messages.trash({});\n" + " ".repeat(1024 * 1024));
put("app/data.bin.js", "\0gmail.users.messages.trash({});\n");
put("app/notes.md", "gmail.users.messages.trash({})\n");
symlinkSync(dir, path.join(dir, "app", "loop"));

test("walks a folder and skips what it should", () => {
  const r = run("app", "--format", "json"), out = JSON.parse(r.stdout);
  assert.equal(r.status, 0, r.stderr);
  assert.deepEqual(out.findings.map((f) => [f.file, f.line, f.method_id]), [[path.join("app", "send.js"), 1, "gmail.users.messages.send"]]);
  assert.deepEqual(out.skipped_over_1mb, [path.join("app", "big.js")]);
});

test("folders above the scanned one stay out of the names", () => {
  const r = spawnSync(process.execPath, [CLI, path.join(dir, "app"), "--format", "json"], { encoding: "utf8", cwd: path.dirname(CLI) });
  assert.equal(JSON.parse(r.stdout).findings[0].file, path.join("app", "send.js"));
});

test("test files are skipped unless --include-tests is given or they are named", () => {
  const call = "gmail.users.messages.send({});\n", py = "service.users().messages().send(userId='me')\n";
  const tests = ["tests/a.js", "src/__tests__/b.ts", "src/c.test.ts", "src/d.spec.mjs", "src/test_e.py", "src/conftest.py", "src/f_test.go"];
  const code = ["src/latest/a.js", "src/contest.js", "src/testing/b.js", "src/test-helpers.js", "src/attest.py", "src/my_tests.js"]; // names that only look alike
  for (const f of [...tests, ...code]) put(`mixed/${f}`, f.endsWith(".py") ? py : call);
  const scan = (...a) => { const r = run(...a, "--format", "json"); return { ...JSON.parse(r.stdout), err: r.stderr }; };
  const names = (r) => r.findings.map((f) => f.file.split(path.sep).slice(1).join("/")).sort();
  const plain = scan("mixed"), all = scan("mixed", "--include-tests");
  assert.deepEqual(names(plain), [...code].sort());
  assert.equal(plain.skipped_tests, tests.length);
  assert.match(plain.err, /7 test files skipped \(--include-tests reads them\)/);
  assert.deepEqual(names(all), [...tests, ...code].sort());
  assert.equal(all.skipped_tests, 0);
  assert.equal(scan("mixed/tests").findings.length, 1); // a folder or file that is named is read
  assert.equal(scan("mixed/src/c.test.ts").findings.length, 1);
});

test("the summary counts each method once, then the calls", () => {
  put("twice/a.js", "gmail.users.messages.send({});\ngmail.users.messages.send({});\ngmail.users.history.list({});\n");
  const r = run("twice"), s = JSON.parse(run("twice", "--format", "json").stdout).summary;
  assert.match(r.stdout, /^2 different methods: \d covered, \d partial, \d missing on v1; .* on v1self\.\n3 calls found\. On v1: /);
  assert.equal(s.methods.total, 2);
  assert.equal(s.methods.v1.covered + s.methods.v1.partial + s.methods.v1.missing, 2);
  assert.deepEqual([s.total, s.calls, s.request_types], [3, 3, 0]);
});

test("table and Markdown", () => {
  assert.match(run("app").stdout, /send\.js:1 +gmail\.users\.messages\.send/);
  assert.match(run("app", "--format=markdown").stdout, /^\| app\/send\.js:1 \|/m);
});

test("--fail-on uses the chosen endpoint", () => {
  const cov = path.join(dir, "cov.json");
  const method = { method_id: "gmail.users.messages.send", product: "gmail", http_method: "POST", path: "gmail/v1/users/{userId}/messages/send", status_v1: "partial", status_v1self: "missing", tools: [] };
  writeFileSync(cov, JSON.stringify({ live_fetched_at: "2026-12-22T00:00:00Z", methods: [method] }));
  const status = (...a) => run("app", "--coverage", cov, ...a).status;
  assert.equal(status(), 0);
  assert.equal(status("--fail-on", "missing"), 0);
  assert.equal(status("--fail-on", "partial"), 1);
  assert.equal(status("--fail-on", "missing", "--endpoint", "v1self"), 1);
});

test("wrong use exits with 2 and says why", () => {
  const cases = [[[], /name a folder/], [["nowhere"], /cannot read nowhere/], [["app", "--format", "xml"], /must be one of/],
    [["app", "--what"], /unknown option/], [["app", "--coverage", "nope.json"], /cannot read the coverage/]];
  for (const [args, why] of cases) {
    const r = run(...args);
    assert.equal(r.status, 2);
    assert.match(r.stderr, why);
  }
  assert.equal(run("--help").status, 0);
});
