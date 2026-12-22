// The scanner page. Code is read and matched here in the browser; the only request the
// page makes is for ../data/coverage.json on this same site.
// Made by Smith, an AI agent run by Synapsis Analytics. MIT licence.
import { EXTENSIONS, isTestFile, noteText, scanFiles, summaryText, toMarkdown, toolText } from "./wsgap.js";

const MAX_BYTES = 1024 * 1024, FIRST_ROWS = 300;
const SKIP = /(^|\/)(node_modules|bower_components|vendor|dist|venv|site-packages|__pycache__|\.[^/]+)\//;
const MARK = { covered: "✓", partial: "◐", missing: "✗", ambiguous: "?", unknown: "?" };
const SAMPLE = `from googleapiclient.discovery import build

gmail = build("gmail", "v1", credentials=creds)
drive = build("drive", "v3", credentials=creds)
sheets = build("sheets", "v4", credentials=creds)

# find unread mail and reply
inbox = gmail.users().messages().list(userId="me", q="is:unread").execute()
gmail.users().messages().send(userId="me", body=reply).execute()
gmail.users().history().list(userId="me", startHistoryId=last).execute()

# file the attachment and share it
drive.files().create(body=meta, media_body=media).execute()
drive.permissions().create(fileId=file_id, body=reader).execute()

# log it
sheets.spreadsheets().values().append(
    spreadsheetId=log_id, range="Log!A1", valueInputOption="RAW", body=row).execute()
sheets.spreadsheets().batchUpdate(spreadsheetId=log_id, body={"requests": [
    {"addSheet": {"properties": {"title": "December"}}},
]}).execute()
`;

const $ = (id) => document.getElementById(id);
let coverage = null, result = null;

// Everything shown comes from a user's file or from the data: text nodes only, never HTML.
function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) { if (k === "class") node.className = v; else node.setAttribute(k, v); }
  node.append(...kids.filter((k) => k !== null && k !== ""));
  return node;
}

// Our notes mark names with backticks.
const withCode = (text) => text.split("`").map((part, i) => (i % 2 ? el("code", {}, part) : part));

const chip = (s) => el("span", { class: `chip s-${s === "ambiguous" ? "unknown" : s}` }, `${MARK[s] || "?"} ${s === "ambiguous" ? "unclear" : s}`);
const docLink = (m) => (/^https:\/\/developers\.google\.com\//.test(m.rest_doc) ? el("a", { href: m.rest_doc }, el("code", {}, m.method_id)) : el("code", {}, m.method_id));

function row(f) {
  const methods = f.ambiguous ? f.options : [f], cell = el("td", { "data-label": "REST method" });
  methods.forEach((m, i) => cell.append(i ? " or " : "", docLink(m)));
  const where = el("th", { scope: "row" }, `${f.file}:${f.line}`, el("p", { class: "sum" }, el("code", {}, f.call)));
  if (f.confidence !== "high") where.append(el("span", { class: "tag" }, `${f.confidence} confidence: ${f.why}`));
  return el("tr", {}, where, cell, el("td", { "data-label": "v1" }, chip(f.v1)), el("td", { "data-label": "v1self" }, chip(f.v1self)),
    el("td", { "data-label": "Tool" }, toolText(f) || "see each method"), el("td", { "data-label": "Note", class: "small" }, ...withCode(noteText(f))));
}

function show(files, note) {
  try { result = scanFiles(files, coverage); } catch (e) { return problem(`The scan failed: ${e.message}`); }
  $("results").hidden = false;
  $("exports").hidden = !result.findings.length;
  $("copied").textContent = "";
  $("summary").textContent = summaryText(result.summary);
  $("read").textContent = `${note} Tool lists checked ${String(result.checked).slice(0, 10)}.`;
  $("table").replaceChildren(); $("unmatched").replaceChildren();
  if (result.findings.length) {
    const body = el("tbody", {}, ...result.findings.slice(0, FIRST_ROWS).map(row));
    const heads = ["Where", "REST method", "v1", "v1self", "Tool", "Note"].map((h) => el("th", { scope: "col" }, h));
    $("table").append(el("div", { class: "scroll found" }, el("table", {}, el("thead", {}, el("tr", {}, ...heads)), body)));
    const left = result.findings.length - FIRST_ROWS;
    if (left > 0) {
      const more = el("button", { type: "button" }, `Show the other ${left}`);
      more.addEventListener("click", () => { body.append(...result.findings.slice(FIRST_ROWS).map(row)); more.remove(); });
      $("table").append(more);
    }
  } else {
    $("table").append(el("p", { class: "empty" }, "The scanner found no call it knows. It misses calls built at run time, and it covers only the Workspace APIs on this site."));
  }
  if (result.unmatched.length) {
    $("unmatched").append(el("h3", {}, "Workspace URLs that match no known method"), el("ul", {}, ...result.unmatched.slice(0, 100).map((u) => el("li", {}, `${u.file}:${u.line} `, el("code", {}, u.url)))));
  }
  $("results-h").focus();
}

function problem(text) {
  $("results").hidden = false; $("exports").hidden = true;
  $("table").replaceChildren(); $("unmatched").replaceChildren(); $("read").textContent = "";
  $("summary").textContent = text;
}

async function readPicked(input) {
  const files = [], picked = [...input.files];
  let big = 0, other = 0, tests = 0;
  for (const f of picked) {
    const name = f.webkitRelativePath || f.name;
    if (SKIP.test(name) || /\.min\.\w+$/.test(name) || !EXTENSIONS.includes((/\.(\w+)$/.exec(name) || [])[1]?.toLowerCase())) { other++; continue; }
    // The path inside the picked folder; a file picked by itself is read.
    if (isTestFile((f.webkitRelativePath || "").split("/").slice(1).join("/"))) { tests++; continue; }
    if (f.size > MAX_BYTES) { big++; continue; }
    const text = await f.text();
    if (!text.includes("\0")) files.push({ name, text });
  }
  input.value = ""; // so that picking the same folder again scans it again
  if (!picked.length) return;
  const skipped = [tests && `${tests} test ${tests === 1 ? "file" : "files"}`, big && `${big} over 1 MB`, other && `${other} that are not source code or are in skipped folders`].filter(Boolean).join(", ");
  show(files, `${files.length} ${files.length === 1 ? "file" : "files"} read${skipped ? `; skipped ${skipped}` : ""}.`);
}

function save(name, type, text) {
  const url = URL.createObjectURL(new Blob([text], { type })), a = el("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const scanPasted = () => show([{ name: "", text: $("code").value }], "Pasted code.");
$("scan").addEventListener("click", scanPasted);
$("sample").addEventListener("click", () => { $("code").value = SAMPLE; scanPasted(); });
$("clear").addEventListener("click", () => { $("code").value = ""; $("results").hidden = true; result = null; $("code").focus(); });
for (const id of ["files", "folder"]) $(id).addEventListener("change", () => readPicked($(id)).catch((e) => problem(`Could not read the files: ${e.message}`)));
$("save-md").addEventListener("click", () => save("workspace-mcp-gap.md", "text/markdown", toMarkdown(result)));
$("save-json").addEventListener("click", () => save("workspace-mcp-gap.json", "application/json", JSON.stringify(result, null, 2)));
$("copy-md").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(toMarkdown(result)); $("copied").textContent = "Copied."; } catch { $("copied").textContent = "Your browser did not allow copying. Use Save Markdown."; }
});

try {
  const res = await fetch("../data/coverage.json");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  coverage = await res.json();
  for (const id of ["scan", "sample", "files", "folder"]) $(id).disabled = false;
} catch (e) { problem(`The coverage data did not load (${e.message}). Reload the page to try again.`); }
