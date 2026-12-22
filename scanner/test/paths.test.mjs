// An HTTP verb and the path of an API method, passed to a helper that adds the host somewhere else.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { buildIndex, scanFiles, scanSource } from "../../site/scan/wsgap.js";

const coverage = JSON.parse(readFileSync(new URL("../../data/coverage.json", import.meta.url), "utf8"));
const index = buildIndex(coverage);
const found = (code, file = "a.ts") => scanSource(code, file, index).findings.map((f) => `${f.method_id} ${f.confidence}`);

test("a full API path after the verb is a call, and the same words elsewhere are not", () => {
  assert.deepEqual(found("await googleApiRequest.call(this, 'POST', requestPath`/gmail/v1/users/me/messages/send`, body);"), ["gmail.users.messages.send medium"]);
  assert.deepEqual(found("api.request<File>('PATCH', `/drive/v3/files/${encodeURIComponent(id)}`, body);"), ["drive.files.update medium"]);
  assert.deepEqual(found('client._request("DELETE", f"/calendar/v3/calendars/{cal}/events/{event}")', "a.py"), ["calendar.events.delete medium"]);
  assert.deepEqual(found("call('GET', `/v4/spreadsheets/${id}/values/${range}`)"), ["sheets.spreadsheets.values.get medium"]);
  for (const not of [
    "const row = ['POST', '/gmail/v1/users/me/messages/send'];",       // a list, not the arguments of a call
    "log(\"use 'POST', '/gmail/v1/users/me/messages/send' here\");",   // text
    "// call('POST', '/gmail/v1/users/me/messages/send')",
    "app.get('/gmail/v1/users/me/messages', handler);",                // the app's own route
    "call('POST', '/mail/v1/users/me/messages/send');",
  ]) assert.deepEqual(found(not), [], not);
});

test("a path with a verb that no method has is listed, not matched", () => {
  const r = scanSource("call('DELETE', `/v4/spreadsheets/${id}`)", "a.ts", index);
  assert.deepEqual([r.findings.length, r.unmatched.map((u) => u.url)], [0, ["/v4/spreadsheets/{…}"]]);
});

test("/v1/documents is the Docs API only where the file or the project uses it", () => {
  const call = "call('GET', `/v1/documents/${id}`);", scope = 'const SCOPE = "https://www.googleapis.com/auth/documents";\n';
  assert.deepEqual(found(call), []);
  assert.deepEqual(found(scope + call), ["docs.documents.get medium"]);
  assert.deepEqual(found(call, "google/docs/read.ts"), ["docs.documents.get medium"]);
  const r = scanFiles([{ name: "auth.ts", text: scope }, { name: "read.ts", text: call }], coverage);
  assert.deepEqual(r.findings.map((f) => [f.file, f.method_id, f.confidence]), [["read.ts", "docs.documents.get", "low"]]);
});

test("a short path counts in a file that puts the API's path in front of it", () => {
  const request = "async request(method, path) { return fetch(new URL(`${this.base()}/gmail/v1/users/me/${path}`), { method }); }\n";
  const calls = 'list() { return this.request<Page>("GET", "threads", { query }); }\nstop(id) { return this.request("POST", `threads/${id}/trash`); }\n';
  assert.deepEqual(found(`class Gmail {\n${request}${calls}}`), ["gmail.users.threads.list medium", "gmail.users.threads.trash medium"]);
  assert.deepEqual(found(`class Forum {\n${calls}}`), []);
  assert.deepEqual(found(`class Gmail {\n${request}open() { return this.request("GET", "boards"); }\n}`), []);
});

test("a short path counts, with low confidence, in a file that imports the client that adds the API's path", () => {
  const client = "export class Gmail { async request(method, path) { return fetch(new URL(`${this.base()}/gmail/v1/users/me/${path}`), { method }); } }\n";
  const use = (from) => `import { Gmail } from "${from}";\nexport const check = (c) => c.request("GET", "profile");\nexport const photo = (g) => g.request("GET", "photo/$value");\n`;
  const at = (...files) => scanFiles(files.map(([name, text]) => ({ name, text })), coverage).findings.map((f) => `${f.file}:${f.line} ${f.method_id} ${f.confidence}`);
  const hit = (file) => [`${file}:2 gmail.users.getProfile low`];
  assert.deepEqual(at(["p/src/gmail.ts", client], ["p/src/hub.ts", use("./gmail")]), hit("p/src/hub.ts"));
  assert.deepEqual(at(["p/src/gmail.ts", client], ["p/src/jobs/hub.ts", use("../gmail.js")]), hit("p/src/jobs/hub.ts"));
  assert.deepEqual(at(["p/src/gmail.ts", client], ["p/src/hub.ts", use("./graph")]), []);          // another client
  assert.deepEqual(at(["p/src/gmail.ts", client], ["p/other/hub.ts", use("./gmail")]), []);        // another file with that name
  const drive = client.replace("gmail/v1/users/me", "drive/v3");
  assert.deepEqual(at(["p/gmail.ts", client], ["p/drive.ts", drive], ["p/hub.ts", use("./gmail") + 'import { Drive } from "./drive";\n']), []); // which of the two?
});
