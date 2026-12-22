#!/usr/bin/env node
// workspace-mcp-gap: list a project's Google Workspace REST calls and the MCP tools that replace them.
// Reads files on this computer only. Without --coverage <url> it makes no network request.
// Made by Smith, an AI agent run by Synapsis Analytics. MIT licence.
import { readFile, readdir, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { CAVEATS, EXTENSIONS, PAGE, isTestFile, scanFiles, summaryText, toMarkdown, toolText } from "../site/scan/wsgap.js";

const SKIP = new Set(["node_modules", "bower_components", "vendor", "dist", "venv", "site-packages", "__pycache__"]);
const MAX = 1024 * 1024;
const HERE = path.dirname(fileURLToPath(import.meta.url));
const HELP = `workspace-mcp-gap <folder or file> [more...]

Lists the Google Workspace REST calls in your code and says, for each one, whether
Google's Workspace MCP servers have a tool for it, on v1 and on v1self.

  --format table|markdown|json   default: table
  --coverage <file|url>          another coverage.json (default: the copy in this package)
  --fail-on missing|partial      exit with code 1 if such a call is found (partial includes missing)
  --endpoint v1|v1self           the endpoint --fail-on looks at (default: v1)
  --exclude <name>               skip folders or files with this name; can be repeated
  --include-tests                read test files too (default: skip tests/, *.test.ts, test_*.py and the like)
  --help

Exit codes: 0 done, 1 --fail-on found something, 2 wrong use or unreadable input.
${PAGE}scan/
`;

class UsageError extends Error {}

function parseArgs(argv) {
  const o = { paths: [], format: "table", coverage: path.join(HERE, "..", "data", "coverage.json"), failOn: null, endpoint: "v1", exclude: new Set(), tests: false };
  const choices = { "--format": ["format", ["table", "markdown", "json"]], "--fail-on": ["failOn", ["missing", "partial"]], "--endpoint": ["endpoint", ["v1", "v1self"]] };
  for (let i = 0; i < argv.length; i++) {
    const [flag, ...rest] = argv[i].split("=");
    const value = () => { const v = rest.length ? rest.join("=") : argv[++i]; if (!v) throw new UsageError(`${flag} needs a value`); return v; };
    if (flag === "--help" || flag === "-h") return { help: true };
    if (choices[flag]) {
      const v = value(), [key, allowed] = choices[flag];
      if (!allowed.includes(v)) throw new UsageError(`${flag} must be one of: ${allowed.join(", ")}`);
      o[key] = v;
    } else if (flag === "--coverage") o.coverage = value();
    else if (flag === "--exclude") o.exclude.add(value());
    else if (argv[i] === "--include-tests") o.tests = true;
    else if (flag.startsWith("-")) throw new UsageError(`unknown option ${flag}`);
    else o.paths.push(argv[i]);
  }
  if (!o.paths.length) throw new UsageError("name a folder or a file to scan");
  return o;
}

async function* walk(target, exclude) {
  const info = await stat(target).catch(() => { throw new UsageError(`cannot read ${target}`); });
  if (info.isFile()) { yield target; return; }
  const entries = await readdir(target, { withFileTypes: true });
  for (const e of entries.sort((a, b) => (a.name < b.name ? -1 : 1))) {
    if (exclude.has(e.name)) continue;
    const full = path.join(target, e.name);
    if (e.isDirectory()) { if (!SKIP.has(e.name) && !e.name.startsWith(".")) yield* walk(full, exclude); }
    else if (e.isFile() && EXTENSIONS.includes(path.extname(e.name).slice(1).toLowerCase()) && !/\.min\.\w+$/.test(e.name)) yield full;
  }
}

// Outside the current folder, names start at the scanned folder: the folders above it say nothing about the code.
const outside = (file) => /^\.\.|^[A-Za-z]:|^\//.test(path.relative(process.cwd(), file));

async function readCoverage(from) {
  try {
    if (!/^https?:\/\//.test(from)) return JSON.parse(await readFile(from, "utf8"));
    const res = await fetch(from);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
  } catch (e) { throw new UsageError(`cannot read the coverage file ${from}: ${e.message}`); }
}

// File names and code come from the scanned project: keep control characters out of the terminal.
const clean = (s) => String(s).replace(/[\u0000-\u001f\u007f-\u009f]/g, "?");

function table(result) {
  const lines = [summaryText(result.summary), ""];
  if (result.findings.length) {
    const rows = [["WHERE", "REST METHOD", "V1", "V1SELF", "MCP TOOL"]];
    for (const f of result.findings) {
      const sure = f.confidence === "high" ? "" : ` (${f.confidence} confidence)`;
      rows.push([`${f.file}:${f.line}`, (f.ambiguous ? f.candidates.join(" or ") : f.method_id) + sure, f.v1, f.v1self, toolText(f)].map(clean));
    }
    const width = rows[0].map((_, c) => Math.max(...rows.map((r) => r[c].length)));
    for (const r of rows) lines.push(r.map((v, c) => (c === r.length - 1 ? v : v.padEnd(width[c]))).join("  ").trimEnd());
    lines.push("", "Notes per call: --format markdown");
  }
  if (result.unmatched.length) lines.push("", "Workspace URLs that match no known method:", ...result.unmatched.map((u) => clean(`  ${u.file}:${u.line}  ${u.url}`)));
  lines.push("", ...CAVEATS, `Tool lists checked ${String(result.checked || "").slice(0, 10)}. ${PAGE}`);
  return lines.join("\n") + "\n";
}

async function main() {
  const o = parseArgs(process.argv.slice(2));
  if (o.help) { process.stdout.write(HELP); return 0; }
  const coverage = await readCoverage(o.coverage);
  if (!Array.isArray(coverage.methods)) throw new UsageError(`${o.coverage} is not a coverage.json`);
  const files = [], skipped = [], seen = new Set();
  let tests = 0;
  for (const target of o.paths) {
    for await (const file of walk(target, o.exclude)) {
      const real = path.resolve(file);
      if (seen.has(real)) continue;
      seen.add(real);
      // The path inside the folder that was named: a test file or folder that someone names is read.
      if (!o.tests && isTestFile(path.relative(target, file))) { tests++; continue; }
      const name = outside(real) ? path.join(path.basename(path.resolve(target)), path.relative(target, file)) : path.relative(process.cwd(), real);
      if ((await stat(file)).size > MAX) { skipped.push(name); continue; }
      const text = await readFile(file, "utf8");
      if (!text.includes("\0")) files.push({ name, text });
    }
  }
  const result = { ...scanFiles(files, coverage), skipped_over_1mb: skipped, skipped_tests: tests };
  const print = { json: () => JSON.stringify(result, null, 2) + "\n", markdown: () => toMarkdown(result), table: () => table(result) };
  process.stdout.write(print[o.format]());
  process.stderr.write(`${files.length} ${files.length === 1 ? "file" : "files"} read${skipped.length ? `, ${skipped.length} over 1 MB skipped: ${skipped.map(clean).join(", ")}` : ""}${tests ? `, ${tests} test ${tests === 1 ? "file" : "files"} skipped (--include-tests reads them)` : ""}\n`);
  const bad = o.failOn === "partial" ? ["missing", "partial"] : o.failOn ? ["missing"] : [];
  return result.findings.some((f) => bad.includes(f[o.endpoint])) ? 1 : 0;
}

main().then((code) => { process.exitCode = code; }, (e) => {
  process.stderr.write(`workspace-mcp-gap: ${e.message}\n${e instanceof UsageError ? "Try --help.\n" : ""}`);
  process.exitCode = 2;
});
