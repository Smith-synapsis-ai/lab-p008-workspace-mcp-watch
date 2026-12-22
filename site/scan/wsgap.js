// wsgap: find Google Workspace REST API calls in source text and look each one up in
// the Workspace MCP Watch coverage map. One ES module, no dependencies; the page
// (scan.js) and the command line (scanner/cli.mjs) both use it.
// It matches patterns. It is not a compiler, so it misses calls built at run time.
// Made by Smith, an AI agent run by Synapsis Analytics. MIT licence.

const PRODUCTS = ["gmail", "drive", "calendar", "chat", "sheets", "docs", "slides", "tasks", "people", "meet", "keep", "forms"];
const P = PRODUCTS.join("|");

const LANG = {
  py: "py", pyw: "py", js: "js", mjs: "js", cjs: "js", jsx: "js", ts: "js", tsx: "js", mts: "js", cts: "js",
  gs: "js", vue: "js", svelte: "js", html: "js", htm: "js", go: "go", java: "java", kt: "java", kts: "java",
  scala: "java", cs: "cs", php: "php", rb: "rb", sh: "sh", bash: "sh", zsh: "sh", http: "sh", rs: "c", dart: "c", swift: "c",
};
export const EXTENSIONS = Object.keys(LANG);

// Test code, by its path inside the scanned folder. The same rule as TEST_FILE in tools/compare.py.
const TEST_FILE = /(^|\/)(tests?|__tests__|testdata)\/|(^|\/)(test_[^/]*|conftest)\.py$|_test\.(py|go)$|\.(test|spec)\.[cm]?[jt]sx?$/;
export const isTestFile = (name) => TEST_FILE.test(name.replaceAll("\\", "/"));

// Words in a variable name that point to a product.
const NAME_WORDS = {
  gmail: "gmail", drive: "drive", gdrive: "drive", calendar: "calendar", gcal: "calendar", gcalendar: "calendar",
  sheets: "sheets", gsheets: "sheets", spreadsheets: "sheets", docs: "docs", gdocs: "docs", slides: "slides",
  gslides: "slides", tasks: "tasks", gtasks: "tasks", people: "people", contacts: "people", chat: "chat",
  gchat: "chat", forms: "forms", gforms: "forms", keep: "keep", gkeep: "keep", meet: "meet", gmeet: "meet",
};
const SCOPE_WORDS = {
  gmail: "gmail", drive: "drive", calendar: "calendar", spreadsheets: "sheets", documents: "docs",
  presentations: "slides", tasks: "tasks", contacts: "people", directory: "people", chat: "chat",
  forms: "forms", keep: "keep", meetings: "meet",
};
const HOSTS = {
  gmail: "gmail", sheets: "sheets", docs: "docs", slides: "slides", people: "people", chat: "chat", tasks: "tasks",
  forms: "forms", keep: "keep", meet: "meet", "calendar-json": "calendar", drive: "drive", calendar: "calendar",
  www: null, content: null,
};
// Other vendors' clients share names such as files.list with Drive.
const FOREIGN_WORDS = new Set(["openai", "anthropic", "slack", "dropbox", "onedrive", "graph", "notion", "stripe",
  "github", "octokit", "s3", "azure", "supabase", "genai", "gemini", "mistral", "groq", "cohere", "outlook"]);
const FOREIGN_CTOR = /([A-Za-z_$][\w$]*)\s*(?::[^=\n]{1,60})?=\s*(?:await\s+)?(?:new\s+)?(?:(?:Async)?(?:Azure)?OpenAI|(?:Async)?Anthropic|GoogleGenAI|genai\.Client|Dropbox|Octokit|WebClient|Groq|Mistral)\s*\(/g;

// Drive API v2 names that changed in v3 (the map covers v3).
const DRIVE_V2 = {
  "files.insert": "files.create", "files.patch": "files.update", "files.trash": "files.update",
  "files.untrash": "files.update", "files.touch": "files.update", "children.list": "files.list",
  "children.insert": "files.update", "children.delete": "files.update", "parents.insert": "files.update",
  "parents.delete": "files.update", "permissions.insert": "permissions.create", "permissions.patch": "permissions.update",
  "comments.insert": "comments.create", "comments.patch": "comments.update", "replies.insert": "replies.create",
  "replies.patch": "replies.update", "revisions.patch": "revisions.update", "drives.insert": "drives.create", "teamdrives.insert": "teamdrives.create",
};
// Two-part names that no other common library uses.
const DISTINCT = new Set(["spreadsheets", "presentations", "conferencerecords", "contactgroups", "othercontacts",
  "calendarlist", "accessproposals", "freebusy"]);
const NOT_A_CLIENT = new Set(["this", "self", "cls", "super", "base"]);
const VERBS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
const HOLE = "\u0001"; // stands for an interpolated value in a URL

// ---------- the index built from coverage.json ----------

export function buildIndex(coverage) {
  const byId = new Map(), tails = new Map(), paths = [], requests = new Map(), resources = new Set();
  const add = (key, entry) => { if (!tails.has(key)) tails.set(key, []); tails.get(key).push(entry); };
  for (const m of coverage.methods) {
    byId.set(m.method_id, m);
    const [id, type] = m.method_id.split("#");
    if (type) {
      const k = type.toLowerCase();
      if (!requests.has(k)) requests.set(k, { name: type, methods: [] });
      requests.get(k).methods.push(m);
      continue;
    }
    const parts = id.split(".").slice(1).map((s) => s.toLowerCase()), last = parts[parts.length - 1];
    const sibling = (name) => [...parts.slice(0, -1), name].join(".");
    add(parts.join("."), { m });
    if (last === "delete") add(sibling("remove"), { m }); // Apps Script
    if (last === "import") add(sibling(m.product + "import"), { m }); // Java
    for (let n = 1; n < parts.length; n++) resources.add(parts.slice(0, n).join("."));
    paths.push({ m, segs: m.path.split("/") });
  }
  for (const [v2, v3] of Object.entries(DRIVE_V2)) {
    const m = byId.get("drive." + v3);
    if (m && !byId.has("drive." + v2)) {
      add(v2, { m, v2: true });
      resources.add(v2.split(".")[0]);
    }
  }
  return { byId, tails, paths, requests, resources, checked: coverage.live_fetched_at || coverage.built_at || null };
}

// ---------- a small lexer: where are the comments and strings? ----------

function guessLang(src) {
  if (/^\s*\$?\s*curl\s/m.test(src)) return "sh";
  if (/^\s*<\?php/.test(src)) return "php";
  if (/^\s*package \w+\s*$/m.test(src) || /\bfunc \w*\(|, err :?= /.test(src)) return "go";
  if (/^\s*(def \w+\(|from [\w.]+ import |import [\w.]+( as \w+)?\s*$|elif |with .+:\s*$)|\bNone\b|\bself\./m.test(src)) return "py";
  return "any";
}

export function languageOf(name, src) {
  const ext = /\.([A-Za-z0-9]+)$/.exec(name || "");
  return (ext && LANG[ext[1].toLowerCase()]) || guessLang(src);
}

function lex(src, lang) {
  const hash = lang === "py" || lang === "rb" || lang === "sh" || lang === "php";
  const slash = !(lang === "py" || lang === "rb" || lang === "sh");
  const triple = lang !== "js" && lang !== "go" && lang !== "php" && lang !== "sh";
  const comments = [], strings = [], n = src.length;
  const holes = []; // code inside `${...}`: stack of brace depths
  let i = 0, depth = 0, prev = ""; // prev: last significant character, to tell a regex from a division

  const template = (start) => { // i is after the backtick, or after a hole's closing brace
    while (i < n) {
      if (src[i] === "\\") { i += 2; continue; }
      if (src[i] === "`") { strings.push([start, i, "`"]); i++; prev = "`"; return; }
      if (src[i] === "$" && src[i + 1] === "{" && lang !== "go") {
        strings.push([start, i, "`"]); i += 2; holes.push(depth); depth = 0; prev = "{"; return;
      }
      i++;
    }
    strings.push([start, n, "`"]);
  };
  const until = (mark, from) => { const e = src.indexOf(mark, from); return e < 0 ? n : e; };

  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (c === "\n" || c === " " || c === "\t") { i++; continue; }
    if ((hash && c === "#" && (lang !== "sh" || i === 0 || /\s/.test(src[i - 1])))
      || (slash && c === "/" && d === "/" && src[i - 1] !== ":")) {
      const e = until("\n", i);
      comments.push([i, e]); i = e; continue;
    }
    if (slash && c === "/" && d === "*") {
      const e = Math.min(n, until("*/", i + 2) + 2);
      comments.push([i, e]); i = e; continue;
    }
    if (lang === "js" && c === "<" && src.startsWith("<!--", i)) {
      const e = Math.min(n, until("-->", i) + 3);
      comments.push([i, e]); i = e; continue;
    }
    if ((lang === "js" || lang === "any") && c === "/" && (prev === "" || "(,=:[!&|?{};".includes(prev))) {
      const m = /^\/(?:[^\/\\\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+\/[a-z]*/.exec(src.slice(i, i + 400));
      if (m) { i += m[0].length; prev = "/"; continue; }
    }
    if (c === '"' || c === "'") {
      prev = c;
      if (triple && src[i + 1] === c && src[i + 2] === c) {
        const e = until(c + c + c, i + 3), line = src.slice(src.lastIndexOf("\n", i - 1) + 1, i);
        // A string that stands alone is a docstring: it documents, it does not call.
        if (lang === "py" && /^\s*[rRuU]?$/.test(line)) comments.push([i, Math.min(n, e + 3)]);
        else strings.push([i + 3, e, c]);
        i = Math.min(n, e + 3); continue;
      }
      let e = i + 1;
      const multi = lang === "sh" || lang === "php";
      while (e < n && src[e] !== c && (multi || src[e] !== "\n")) e += src[e] === "\\" ? 2 : 1;
      if (e < n && src[e] === c) { strings.push([i + 1, e, c]); i = e + 1; } else i++; // an apostrophe in text
      continue;
    }
    if (c === "`" && lang !== "py" && lang !== "sh") { i++; template(i); continue; }
    if (holes.length) {
      if (c === "{") depth++;
      else if (c === "}") {
        if (depth === 0) { depth = holes.pop(); i++; template(i); continue; }
        depth--;
      }
    }
    prev = c; i++;
  }
  strings.sort((a, b) => a[0] - b[0]);
  const text = blank(src, comments);
  return { src, lang, text, code: blank(text, strings), strings };
}

function blank(src, ranges) {
  const out = []; let at = 0;
  for (const [a, b] of [...ranges].sort((x, y) => x[0] - y[0])) {
    if (a < at) continue;
    out.push(src.slice(at, a), src.slice(a, b).replace(/[^\n]/g, " ")); at = b;
  }
  out.push(src.slice(at));
  return out.join("");
}

function matchParens(code) {
  const close = new Map(), stack = [], opener = { ")": "(", "]": "[", "}": "{" };
  for (let i = 0; i < code.length; i++) {
    const c = code[i];
    if (c === "(" || c === "[" || c === "{") stack.push(i);
    else if ((c === ")" || c === "]" || c === "}") && stack.length && code[stack[stack.length - 1]] === opener[c]) close.set(stack.pop(), i);
  }
  return close;
}

// A function: position -> the bracket it is in, or -1. It reads the file when it is first asked.
function brackets(code) {
  let opener = null;
  return (pos) => {
    if (!opener) {
      opener = new Int32Array(code.length + 1);
      const stack = [], pair = { ")": "(", "]": "[", "}": "{" };
      for (let i = 0; i < code.length; i++) {
        const c = code[i];
        if (pair[c]) { const at = stack.findLastIndex((o) => code[o] === pair[c]); if (at >= 0) stack.length = at; }
        opener[i] = stack.length ? stack[stack.length - 1] : -1;
        if (c === "(" || c === "[" || c === "{") stack.push(i);
      }
    }
    return opener[pos];
  };
}

// ---------- what the file says about which API it uses ----------

const words = (name) => name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);

function productFromName(name) {
  if (/one_?drive/i.test(name)) return null;
  const found = new Set(words(name).filter((w) => Object.hasOwn(NAME_WORDS, w)).map((w) => NAME_WORDS[w]));
  if (!found.size && /gmail/i.test(name)) return "gmail";
  return found.size === 1 ? [...found][0] : null;
}

const asProduct = (s) => {
  const p = String(s).toLowerCase().replace(/^hangoutschat$/, "chat").replace(/^peopleservice$/, "people");
  return PRODUCTS.includes(p) ? p : null;
};

export function productHints(text) {
  const hints = new Set();
  const take = (re, map) => { for (const m of text.matchAll(re)) { const p = map ? map[m[1]] : asProduct(m[1]); if (p) hints.add(p); } };
  take(/\bbuild(?:_from_document)?\(\s*(?:serviceName\s*=\s*)?['"](\w+)['"]/g);
  take(new RegExp(`\\bgoogle\\.(${P})\\s*\\(`, "g"));
  take(/@googleapis\/(\w+)/g);
  take(new RegExp(`\\b(${P})_v\\d\\w*\\b`, "g"));
  take(/google\.golang\.org\/api\/(\w+)\//g);
  take(/com\.google\.api\.services\.(\w+)/g);
  take(/Google\.Apis\.(\w+)/g);
  take(/Google(?:_Service_|\\Service\\)(\w+)/g);
  take(new RegExp(`\\bgapi\\.client\\.(${P})\\b`, "g"));
  take(/googleapis\.com\/auth\/([a-z]+)/g, SCOPE_WORDS);
  return hints;
}

const usesGoogleClient = (text) =>
  /googleapiclient|googleapis|google\.golang\.org\/api|com\.google\.api|Google\.Apis|Google\\Service|gapi\.client/.test(text);

function enclosingFunction(code, pos) {
  const before = code.slice(Math.max(0, pos - 2500), pos);
  let name = null;
  const re = /(?:\b(?:def|function|func|fun)\s+(?:\([^)\n]*\)\s*)?([A-Za-z_$][\w$]*)\s*\()|(?:^[ \t]*(?:(?:async|public|private|protected|static|final|get)\s+)*(?:[\w<>.\[\]]+\s+)?([A-Za-z_$][\w$]*)\s*\([^()\n]*\)[^;{}\n]*\{)/gm;
  for (const m of before.matchAll(re)) {
    const n = m[1] || m[2];
    if (n && !/^(if|for|while|switch|catch|function|return|with)$/.test(n)) name = n;
  }
  return name;
}

function nearest(list, pos) {
  let best = null;
  for (const b of list) if (b.pos <= pos && (!best || b.pos >= best.pos)) best = b;
  return best || list[0];
}

function collectBindings(lx) {
  const { text, code } = lx, map = new Map();
  const bind = (name, pos, b) => { if (!name) return; if (!map.has(name)) map.set(name, []); map.get(name).push({ ...b, pos }); };
  const maker = "(?:new\\s+)?(?:" +
    "(?:[\\w.]*\\.)?build(?:_from_document)?\\(\\s*(?:serviceName\\s*=\\s*)?['\"](?<py>\\w+)['\"](?:\\s*,\\s*(?:version\\s*=\\s*)?['\"](?<pyv>v\\d+)\\w*['\"])?" +
    `|google\\.(?<js>${P})\\s*\\(\\s*(?:\\{[^}]*?version\\s*:\\s*)?(?:['"](?<jsv>v\\d+))?` +
    `|(?<jsn>${P})_(?<jsnv>v\\d+)\\w*\\.\\w+\\(` +
    `|(?<go>${P})\\.New(?:Service)?\\(` +
    "|(?:[\\w.]+\\.)?(?<cs>\\w+?)Service\\(" +
    "|\\\\?Google(?:_Service_|\\\\Service\\\\)(?<php>\\w+)\\()";
  const made = (g) => ({ product: asProduct(g.py || g.js || g.jsn || g.go || g.cs || g.php || ""), version: g.pyv || g.jsv || g.jsnv || null });
  const id = "([A-Za-z_$][\\w$]*)";
  const assign = new RegExp(`${id}\\s*(?::[^=\\n;{}()]{1,60}|(?:\\s*,\\s*\\w+))?\\s*(?::=|=|:)\\s*(?:async\\s*)?(?:(?:\\([^()\\n]*\\)|\\w+)\\s*=>\\s*)?(?:await\\s+)?${maker}`, "g");
  for (const m of text.matchAll(assign)) if (made(m.groups).product) bind(m[1], m.index, made(m.groups));
  for (const m of text.matchAll(new RegExp(`\\bwith\\s+${maker}[^\\n]*?\\)\\s*as\\s+(?<as>\\w+)`, "g"))) {
    if (made(m.groups).product) bind(m.groups.as, m.index, made(m.groups));
  }
  for (const m of text.matchAll(new RegExp(`\\breturn\\s+(?:await\\s+)?${maker}`, "g"))) {
    if (made(m.groups).product) bind(enclosingFunction(code, m.index), m.index, made(m.groups));
  }
  // Declared types: `srv *gmail.Service` (Go), `Gmail service` (Java), `DriveService drive` (C#), `x: drive_v3.Drive` (TypeScript)
  for (const m of code.matchAll(new RegExp(`${id}\\s+\\*(${P})\\.Service\\b`, "g"))) bind(m[1], m.index, { product: m[2] });
  for (const m of code.matchAll(/\b(Gmail|Drive|Calendar|Sheets|Docs|Slides|Tasks|PeopleService|HangoutsChat|Forms|Keep)(?:Service)?\s+(_?[a-z]\w*)\s*[=;,)]/g)) {
    bind(m[2], m.index, { product: asProduct(m[1]) });
  }
  for (const m of code.matchAll(new RegExp(`${id}\\??\\s*:\\s*(${P})_(v\\d+)\\w*\\.\\w+`, "g"))) bind(m[1], m.index, { product: m[2], version: m[3] });
  for (const m of text.matchAll(FOREIGN_CTOR)) bind(m[1], m.index, { foreign: true });
  // service = get_service()
  for (let round = 0; round < 2; round++) {
    for (const m of code.matchAll(new RegExp(`${id}\\s*:?=\\s*(?:await\\s+)?(?:(?:self|this|cls)\\.)?${id}\\s*(?=[(;\\n])`, "g"))) {
      const from = map.get(m[2]);
      if (from && m[1] !== m[2] && !(map.get(m[1]) || []).some((b) => b.pos === m.index)) bind(m[1], m.index, nearest(from, m.index));
    }
  }
  return { get: (name, pos) => (map.has(name) ? nearest(map.get(name), pos) : null), bind };
}

// ---------- client library calls ----------

function* chains(lx, close) {
  const { code } = lx, start = /[A-Za-z_$][\w$]*/g;
  const ident = /[A-Za-z_$][\w$]*/y, link = /(?:\s|\\\n)*[!?]?(?:\.|->)(?:\s|\\\n)*/y;
  let m;
  while ((m = start.exec(code))) {
    if (/(?:\.|->)\s*$/.test(code.slice(Math.max(0, m.index - 120), m.index))) continue; // the middle of a chain
    const segs = []; let at = m.index;
    while (segs.length < 40) {
      ident.lastIndex = at;
      const w = ident.exec(code); if (!w) break;
      const seg = { name: w[0], pos: at, end: at + w[0].length, called: false, empty: false };
      at = seg.end;
      let p = at; while (code[p] === " " || code[p] === "\t") p++;
      if (code[p] === "(") {
        seg.called = true;
        if (close.has(p)) { seg.empty = !lx.text.slice(p + 1, close.get(p)).trim(); at = close.get(p) + 1; }
      }
      segs.push(seg);
      while (code[at] === "[" && close.has(at)) at = close.get(at) + 1;
      link.lastIndex = at;
      if (!link.exec(code)) break;
      at = link.lastIndex;
    }
    if (segs.length > 1) yield segs;
  }
}

const norm = (s) => s.toLowerCase().replace(/_$/, "");

function clientCalls(lx, ctx) {
  const { index, bindings } = ctx, found = [], all = [...chains(lx, ctx.close)];
  const style = lx.lang === "py" || lx.lang === "java" ? "called" : lx.lang === "any" ? "either" : "plain";
  const expand = (chain) => {
    // `sheet = service.spreadsheets()` and later `sheet.values().get(...)`
    const b = bindings.get(chain[0].name, chain[0].pos);
    if (!b || !b.prefix) return { segs: chain, first: 1, bound: null };
    const extra = b.prefix.map((name) => ({ name, virtual: true, called: true, empty: true, pos: chain[0].pos }));
    return { segs: [...extra, ...chain.slice(1)], first: 0, bound: b };
  };
  for (const chain of all) {
    const pre = /([A-Za-z_$][\w$]*)\s*:?=\s*$/.exec(lx.code.slice(Math.max(0, chain[0].pos - 80), chain[0].pos));
    if (!pre) continue;
    const { segs, first, bound } = expand(chain);
    for (let i = first; i < segs.length; i++) {
      const rest = segs.slice(i);
      if (!index.resources.has(rest.map((s) => norm(s.name)).join(".")) || rest.some((s) => s.called && !s.empty)) continue;
      const rec = bound || resolveReceiver(segs[i - 1], ctx);
      // An unknown client (often a parameter) still counts when the resource is called, as in service.events()
      if (rec ? rec.product : style === "called" && rest.every((s) => s.called)) bindings.bind(pre[1], chain[0].pos, { product: rec ? rec.product : null, version: rec ? rec.version : null, prefix: rest.map((s) => norm(s.name)) });
      break;
    }
  }
  for (const chain of all) {
    const { segs, first, bound } = expand(chain);
    const f = findMethod(segs, first, bound);
    if (f) found.push({ via: "client", start: chain[0].pos, pos: f.last.pos, call: shorten(lx.text.slice(chain[0].pos, f.last.end)) + (f.last.called ? "(" : ""), ...f.hit });
  }
  return found;

  function findMethod(segs, first, bound) {
    for (let i = first; i < segs.length; i++) {
      for (let len = Math.min(6, segs.length - i); len >= 2; len--) {
        const part = segs.slice(i, i + len), last = part[len - 1], res = part.slice(0, -1);
        // PHP: $service->users_messages->listUsersMessages(
        const key = lx.lang === "php"
          ? [...res.flatMap((s) => norm(s.name).split("_")), /^list[A-Z]/.test(last.name) ? "list" : norm(last.name)].join(".")
          : part.map((s) => norm(s.name)).join(".");
        const entries = index.tails.get(key);
        if (!entries) continue;
        const real = res.filter((s) => !s.virtual);
        const allCalled = real.every((s) => s.called && s.empty), noneCalled = real.every((s) => !s.called);
        if (!(style === "called" ? allCalled : style === "plain" ? noneCalled : allCalled || noneCalled)) continue;
        const hit = decide(entries, key, bound, bound ? null : segs[i - 1], ctx, real.length > 0 && allCalled);
        // Not called: `drive.files.list` passed as a value counts, a type name (Gmail.Users.Messages.Send) does not.
        if (!hit || (!last.called && (hit.confidence !== "high" || /^[A-Z]/.test(last.name)))) return null;
        return { last, hit };
      }
    }
    return null;
  }
}

// Arguments of helper calls can hold anything, so they are not repeated in the report.
function shorten(call) {
  let out = "", depth = 0;
  for (const c of call) {
    if (c === "(" && depth++ === 0) { out += "("; continue; }
    if (c === ")" && --depth === 0) { out += ")"; continue; }
    if (depth === 0) out += c;
    else if (out.endsWith("(") && /\S/.test(c)) out += "…";
  }
  return out.replace(/\\\n/g, "").replace(/\s+/g, "");
}

function resolveReceiver(seg, ctx) {
  if (!seg) return null;
  const b = ctx.bindings.get(seg.name, seg.pos);
  if (b) return b;
  if (NOT_A_CLIENT.has(seg.name)) return { notClient: true };
  if (words(seg.name).some((w) => FOREIGN_WORDS.has(w))) return { foreign: true };
  const p = productFromName(seg.name);
  return p ? { product: p, byName: true } : null;
}

function decide(entries, key, bound, seg, ctx, calledStyle) {
  const { hints, projectHints, google, pathProduct } = ctx, rec = bound || resolveReceiver(seg, ctx);
  if (rec && (rec.foreign || rec.notClient)) return null;
  const pack = (list, confidence, why) => ({
    methods: list.map((e) => e.m), confidence: list.length > 1 && confidence === "high" ? "medium" : confidence, why,
    v2: list.some((e) => e.v2) || Boolean(rec && rec.version === "v2" && list[0].m.product === "drive"),
  });
  if (rec && rec.product) {
    const c = entries.filter((e) => e.m.product === rec.product);
    if (c.length) {
      const sure = !rec.byName || hints.has(rec.product) || google || /^[A-Z]/.test(seg.name);
      return pack(c, sure ? "high" : "medium", rec.byName ? `the client is named "${seg.name}"` : `the client was created for ${rec.product}`);
    }
    if (!rec.byName) return null; // another product's client, so not this call
  }
  const parts = key.split("."), hinted = entries.filter((e) => hints.has(e.m.product));
  // users.messages.send exists in one API only; with called resources, as in users().messages(), that settles it.
  if (parts.length >= 3 && entries.length === 1 && calledStyle) return pack(entries, "high", "only this API has the method");
  if (hinted.length) return pack(hinted, "medium", "the file uses this API");
  if (parts.length >= 3 || DISTINCT.has(parts[0]) || key === "users.getprofile") return pack(entries, "medium", "the method name is distinctive");
  const inProject = entries.filter((e) => projectHints.has(e.m.product));
  const byPath = inProject.filter((e) => e.m.product === pathProduct);
  if (byPath.length) return pack(byPath, "medium", "the project uses this API and the file's path names it");
  if (inProject.length) return pack(inProject, "low", "another file in this project uses this API");
  if (calledStyle && seg && /^(service|svc|srv|client|api)$/i.test(seg.name)) return pack(entries, "low", "only the method name matches");
  return null;
}

// ---------- raw REST URLs ----------

// Read a URL from `at`. Interpolated values become HOLE.
function readUrl(lx, at) {
  const { text, strings } = lx, inString = strings.find(([a, b]) => a <= at && at <= b);
  const from = (pos) => strings.find(([a]) => a === pos);
  let out = "", i = at, end = inString ? inString[1] : text.length;
  for (let guard = 0; guard < 3000; guard++) {
    if (i >= end) {
      if (!inString) break;
      let next = null;
      if (text.startsWith("${", i)) { // a template hole; the literal goes on after it
        let depth = 0, j = i + 1;
        for (; j < text.length && j < i + 500; j++) { if (text[j] === "{") depth++; else if (text[j] === "}" && --depth === 0) break; }
        out += HOLE; i = j + 1; next = from(i);
      } else { // "…/files/" + id + "/copy"
        const m = /^["'`]\s*(?:\+|\.(?=\s*\$))\s*(?:[\w$.]|->)+(?:\((?:[^()]|\([^()]*\))*\))?(?:\[[^\]]*\])?\s*(?:(?:\+|\.)\s*["'`])?/.exec(text.slice(i, i + 300));
        if (!m) break;
        out += HOLE; i += m[0].length; next = /["'`]$/.test(m[0]) ? from(i) : null;
      }
      if (!next) break;
      end = next[1]; continue;
    }
    const c = text[i];
    if (/[\s<>"'`\\]/.test(c) || (!inString && /[),;]/.test(c))) break;
    const hole = /^(?:\$\{[^}]*\}|\{\{[^}]*\}\}|\{[^}]*\}|%[sdv](?![0-9A-Fa-f])|\$(?!discovery\b)[A-Za-z_]\w*)/.exec(text.slice(i, Math.min(end, i + 200)));
    if (hole) { out += HOLE; i += hole[0].length; continue; }
    out += c; i++;
  }
  return { url: out, end: i };
}

const PARAM = /^\{[^}]*\}(:\w+)?$/;

function matchPath(path, product, index) {
  let p = path.replace(/[?#].*$/, "").replace(/^\/+|\/+$/g, "").replace(/^(?:resumable\/)?upload\//, "");
  if (!p || /(^|\/)(mcp|auth|\$?discovery|batch|oauth2)(\/|$)/.test(p)) return null;
  const v2 = p.startsWith("drive/v2/"); if (v2) p = "drive/v3/" + p.slice(9);
  const url = p.split("/").map((s) => s.replace(/^:[A-Za-z]\w*/, HOLE));
  // `…/messages${query}`: a value glued to the last word is a query string
  const tail = url[url.length - 1];
  if (!tail.startsWith(HOLE)) url[url.length - 1] = tail.replace(/\u0001+$/, "");
  let best = -1, out = [], partial = false;
  const fit = (t, ti, ui, literal, loose) => {
    if (ui === url.length) { if (ti === t.length) return literal * 10 - loose; partial = true; return null; }
    if (ti === t.length) return null;
    const a = t[ti], b = url[ui], par = PARAM.exec(a);
    if (par) {
      if (par[1]) return b.endsWith(par[1]) ? fit(t, ti + 1, ui + 1, literal + 1, loose) : null;
      return /:[a-z][A-Za-z]{3,}$/.test(b) ? null : fit(t, ti + 1, ui + 1, literal, loose);
    }
    if (a === b) return fit(t, ti + 1, ui + 1, literal + 1, loose);
    // One value can hold "spaces/AAA": let it stand for a word and its id.
    const id = b.startsWith(HOLE) && ti + 1 < t.length && PARAM.exec(t[ti + 1]);
    return id && b.slice(1) === (id[1] || "") ? fit(t, ti + 2, ui + 1, literal, loose + 1) : null;
  };
  for (const { m, segs } of index.paths) {
    if (product && m.product !== product) continue;
    const score = fit(segs, 0, 0, 0, 0);
    if (score === null || score < best) continue;
    if (score > best) { best = score; out = [m]; } else out.push(m);
  }
  return { methods: out, base: partial && !out.length, v2 };
}

const CALL_VERB = /^(?:(get|post|put|patch|delete)|(Get|Post|Put|Patch|Delete)(?:[A-Z]\w*)?)$/;

function verbNear(lx, close, pos, follow = true) {
  const { code, text } = lx, lineStart = text.lastIndexOf("\n", pos - 1) + 1;
  let a = lineStart, b = text.indexOf("\n", pos); if (b < 0) b = text.length;
  // curl, over lines joined with a backslash
  while (a > 1 && text[a - 2] === "\\") a = text.lastIndexOf("\n", a - 2) + 1;
  while (b < text.length && text[b - 1] === "\\") { const e = text.indexOf("\n", b + 1); b = e < 0 ? text.length : e; }
  const cmd = text.slice(a, b);
  if (/\bcurl\b/.test(cmd)) {
    const x = /(?:-X|--request)[ =]?['"]?([A-Z]+)/.exec(cmd);
    return x ? x[1] : /\s(?:-d|--data(?:-\w+)?|--json|-F|--form)\b/.test(cmd) ? "POST" : /\s(?:-T|--upload-file)\b/.test(cmd) ? "PUT" : "GET";
  }
  const http = /^\s*(GET|POST|PUT|PATCH|DELETE)\s+$/.exec(text.slice(lineStart, pos)); // .http files
  if (http) return http[1];
  let depth = 0;
  for (let i = pos - 1, seen = 0; i >= 0 && i > pos - 3000 && seen < 3; i--) {
    const c = code[i];
    if (c === ")") depth++;
    else if (c === "(" && depth) depth--;
    else if (c === "(") {
      seen++;
      const fn = (/([A-Za-z_$][\w$]*)\s*(?:<[^<>()]*>)?\s*$/.exec(code.slice(Math.max(0, i - 80), i)) || [])[1] || "";
      if (/^(if|for|while|function)$/.test(fn)) break;
      const v = CALL_VERB.exec(fn);
      if (v) return (v[1] || v[2]).toUpperCase();
      const e = close.has(i) ? close.get(i) : Math.min(text.length, i + 1500), args = text.slice(i, e);
      const named = /\bmethod['"]?\s*[:=]\s*['"](\w+)['"]/i.exec(args) || /\b(?:HttpMethod\.|http\.Method)(\w+)/.exec(args) || /['"](GET|POST|PUT|PATCH|DELETE)['"]/.exec(args);
      if (named && VERBS.includes(named[1].toUpperCase())) return named[1].toUpperCase();
      if (/^(fetch|urlopen|axios)$/.test(fn)) {
        // Nothing but the URL, or an options object written out here without a method, means GET.
        const rest = code.slice(pos, e), named = /,\s*([A-Za-z_$][\w$]*)\s*$/.exec(rest);
        if (named) return verbOfOptions(lx, close, named[1], pos);
        return !rest.includes(",") || (/^[^,]*,\s*\{/.test(rest) && !/\.\.\.|\bmethod\b/.test(rest)) ? "GET" : null;
      }
    } else if ((c === ";" || c === "}") && !depth) break;
  }
  if (!follow) return null;
  // url = "https://…"; requests.post(url)
  const v = /([A-Za-z_$][\w$]*)\s*(?::\s*[\w<>.]+\s*)?:?=\s*(?:new\s+URL\(\s*)?[frFR$@]*["'`(\s]*$/.exec(text.slice(Math.max(0, pos - 120), pos));
  if (!v) return null;
  const use = new RegExp(`(?<![\\w$.])${v[1].replace(/\$/g, "\\$")}(?![\\w$])`, "g");
  use.lastIndex = pos;
  for (let k = 0, m; k < 6 && (m = use.exec(code)) && m.index < pos + 3000; k++) {
    if (/^\s*:?=[^=]/.test(code.slice(use.lastIndex, use.lastIndex + 6))) break; // assigned again
    const verb = verbNear(lx, close, m.index, false);
    if (verb) return verb;
  }
  return null;
}

function verbOfOptions(lx, close, name, pos) {
  const all = [...lx.code.slice(0, pos).matchAll(new RegExp(`(?<![\\w$.])${name.replace(/\$/g, "\\$")}\\s*(?::[^=\\n]{1,40})?=\\s*\\{`, "g"))];
  if (!all.length) return null;
  const m = all[all.length - 1], open = m.index + m[0].length - 1;
  if (!close.has(open)) return null;
  const body = lx.text.slice(open, close.get(open)), verb = /\bmethod['"]?\s*:\s*['"](\w+)['"]/i.exec(body);
  if (verb) return verb[1].toUpperCase();
  return /\bmethod\b|\.\.\./.test(body) || new RegExp(`${name.replace(/\$/g, "\\$")}\\.method`).test(lx.code) ? null : "GET";
}

const NEAR_BASE = { level: "low", why: "a path next to a Workspace base URL" };

// api.call(this, "POST", "/gmail/v1/users/me/messages/send"): a helper in another file adds the host.
// this.request("GET", "threads"), where the same file builds `${host}/gmail/v1/users/me/${path}`.
const API_PATH = /^\/?(?:(gmail)\/v1|(drive)\/v[23]|(calendar)\/v3|(tasks)\/v1|v4\/(spreadsheets))(?=[/:?\u0001]|$)/;
const V1_PATH = /^\/?v1\/(documents|presentations|people|contactGroups|otherContacts|forms|spaces|notes)(?=[/:?\u0001]|$)/;
const V1_PRODUCT = { documents: "docs", presentations: "slides", people: "people", contactGroups: "people", otherContacts: "people", forms: "forms", spaces: "chat", notes: "keep" };

// What the file puts in front of a short path, or null.
const SHORT_BASE = /\/(gmail\/v1\/users\/(?:me|\$\{[^}`]*\})|drive\/v3|calendar\/v3|tasks\/v1|v4\/spreadsheets)\/?\$?\{[^}`"']*\}["'`]/;
const shortBase = (text) => (SHORT_BASE.exec(text) || [])[1] || null;

// client.request("GET", "profile") in a file that imports the client from "./gmail", where the other file adds the API's path.
function importedBase(file, bases) {
  const dir = file.name.split("/").slice(0, -1), found = new Set();
  for (const m of file.text.matchAll(/\b(?:from|require\()\s*(["'])(\.{1,2}\/[^"'\n]+)\1/g)) {
    const to = [...dir];
    for (const part of m[2].split("/")) if (part === "..") to.pop(); else if (part !== ".") to.push(part);
    const base = bases.get(to.join("/").replace(SCRIPT_END, ""));
    if (base) found.add(base);
  }
  return found.size === 1 ? [...found][0] : null; // two APIs: the path does not say which one
}
const SCRIPT_END = /\.[cm]?[jt]sx?$/;

function verbAndPath(lx, ctx, report) {
  const { text, code, strings } = lx, starts = new Set(strings.map(([a]) => a));
  const own = shortBase(text), base = own || ctx.importedBase;
  for (const m of text.matchAll(/(["'`])(GET|POST|PUT|PATCH|DELETE)\1\s*,\s*(?:[A-Za-z_$][\w$.]*)?(["'`])/g)) {
    const at = m.index + m[0].length;
    if (!starts.has(m.index + 1) || !starts.has(at) || code[ctx.around(m.index)] !== "(") continue; // the arguments of a call
    const { url } = readUrl(lx, at);
    if (/^[a-z]+:/i.test(url)) continue;
    const full = API_PATH.exec(url), v1 = V1_PATH.exec(url);
    if (full) report(at, m[2], url, asProduct(full.slice(1).find(Boolean)) || "sheets", "medium", true);
    else if (v1) { // many servers have a /v1/documents of their own
      const product = V1_PRODUCT[v1[1]], here = ctx.hints.has(product) || ctx.pathProduct === product;
      if (here || ctx.projectHints.has(product)) report(at, m[2], url, product, here ? "medium" : "low", false);
    } else if (base) report(at, m[2], base.replace(/\$?\{.*/, HOLE) + "/" + url.replace(/^\//, ""), asProduct(base.split("/")[0]) || "sheets", own ? "medium" : "low", false);
  }
}

function urlCalls(lx, ctx) {
  const { index, close } = ctx, { text } = lx, found = [], unmatched = [], bases = [];
  const report = (pos, product, path, guess, given) => {
    const r = matchPath(path, product, index);
    if (!r || r.base) return "skip";
    const verb = given || verbNear(lx, close, pos), wanted = r.v2 && verb === "PUT" ? "PATCH" : verb;
    const methods = verb ? r.methods.filter((m) => m.http_method === wanted) : r.methods;
    if (!methods.length) return "none";
    const shown = path.replace(/[?#].*$/, "").replace(/\u0001/g, "{…}");
    found.push({ via: "url", pos, start: pos, call: (verb ? verb + " " : "") + shown, methods, v2: r.v2,
      confidence: guess ? guess.level : verb && !r.v2 ? "high" : "medium",
      why: guess ? guess.why : verb ? "REST URL and HTTP verb" : "REST URL; the HTTP verb was not visible" });
    return "ok";
  };
  const join = (path, rest) => path.replace(/\/$/, "") + rest;
  for (const m of text.matchAll(/https?:\/\/([a-z-]+)\.googleapis\.com(?=\/)/g)) {
    if (!Object.hasOwn(HOSTS, m[1])) continue;
    const { url, end } = readUrl(lx, m.index), path = url.slice(m[0].length);
    const product = HOSTS[m[1]] || asProduct((/^\/(?:(?:resumable\/)?upload\/)?(\w+)(?:\/|$)/.exec(path) || [])[1] || "");
    if (!product) continue;
    const name = /["'`]/.test(text[end] || "") && !path.includes("?")
      && /([A-Za-z_$][\w$]*)['"]?\s*(?::\s*[\w<>.]+\s*)?(?::=|=|:|=>)\s*[frFR$@]*["'`]$/.exec(text.slice(Math.max(0, m.index - 120), m.index));
    if (name) {
      bases.push({ product, path });
      const uses = baseUses(lx, name[1], end);
      for (const u of uses) if (report(u.pos, product, join(path, u.rest)) === "none") unmatched.push({ pos: u.pos, url: join(path, u.rest) });
      if (uses.length) continue;
    }
    if (report(m.index, product, path) === "none") unmatched.push({ pos: m.index, url: m[1] + ".googleapis.com" + path });
  }
  verbAndPath(lx, ctx, (at, verb, path, product, level, sure) => {
    const answer = report(at, product, path, { level, why: "an HTTP verb and the path of an API method, without the host" }, verb);
    if (answer === "none" && sure) unmatched.push({ pos: at, url: path });
  });
  // request("/messages/send") next to BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
  for (const [a, , q] of bases.length ? lx.strings : []) {
    if (text[a] !== "/" || text[a - 1] !== q || !/[(,]\s*[frFR$@]*$/.test(text.slice(Math.max(0, a - 12), a - 1))) continue;
    if (/(?:app|router|server)\.\w+\(\s*["'`]$/.test(text.slice(Math.max(0, a - 40), a))) continue; // the app's own route
    const { url } = readUrl(lx, a);
    for (const { product, path } of bases) if (report(a, product, join(path, url), NEAR_BASE) === "ok") break;
  }
  return { found, unmatched };
}

// Where a constant that holds the start of a URL is used: `${BASE}/x`, f"{BASE}/x", BASE + "/x", fetch(BASE)
function baseUses(lx, name, after) {
  const { text, code } = lx, n = name.replace(/\$/g, "\\$"), out = [];
  const own = "(?:(?:self|this|cls|[A-Za-z_]\\w*)\\.)?";
  // A name such as `url` is often assigned again: only what lies between two assignments counts.
  const again = [...code.matchAll(new RegExp(`(?<![\\w$])${n}\\s*(?::\\s*[\\w<>.]+\\s*)?:?=(?![=>])`, "g"))].map((m) => m.index);
  const next = again.find((i) => i > after), mine = (i) => again.length < 2 || (i > after && (next === undefined || i < next));
  for (const m of text.matchAll(new RegExp(`\\$?\\{${own}${n}\\}`, "g"))) {
    const at = m.index + m[0].length, rest = lx.strings.some(([a, b]) => a <= at && at <= b) ? readUrl(lx, at).url : "";
    if (rest.startsWith("/") || /["'`]/.test(text[m.index - 1])) out.push({ pos: m.index, rest });
  }
  for (const m of text.matchAll(new RegExp(`(?<![\\w$])${n}\\s*\\+\\s*[frFR$@]*["'\`]`, "g"))) out.push({ pos: m.index, rest: readUrl(lx, m.index + m[0].length).url });
  for (const m of code.matchAll(new RegExp(`\\b(?:fetch|get|post|put|patch|delete|request|axios|urlopen|Get|Post)\\(\\s*${own}${n}\\s*[,)]`, "g"))) {
    out.push({ pos: m.index + m[0].length - 1, rest: "" });
  }
  return out.filter((u) => mine(u.pos));
}

// ---------- batchUpdate request types ----------

// Is the name at `pos`, which a colon follows, the key of an object? A tool, a variable or a type can
// have the name of a request type too: case "addSheet": · const deleteRange: Range = … ·
// interface R { insertText: Text } · if name == "insertText": · copy ? "deleteText" : "insertText"
function keyTest(lx, close, around) {
  const { code, lang } = lx;
  const before = (i) => { // the code before `i`, over a long comment too
    let end = i; while (end > 0 && /\s/.test(code[end - 1])) end--;
    return code.slice(Math.max(0, end - 300), end) + (end < i ? " " : "");
  };
  // `{` of a type: nothing in it is a value
  const inType = (open) => {
    for (let o = open, first = true; o >= 0; o = around(o), first = false) {
      if (code[o] !== "{") continue;
      const head = before(o);
      if (/\binterface\s+[\w$][^;{}()=]*$/.test(head) || /\btype\s+[\w$]+\s*(?:<[^{}=]*>)?\s*=[^;{}()]*$/.test(head) || (first && /\bclass\b[^;{}()]*$/.test(head))
        || /\b(?:const|let|var)\s+[\w$]+\s*:[^=;{}()]*$/.test(head)
        || (around(o) >= 0 && code[around(o)] === "(" && /[(,]\s*[\w$]+\??\s*:\s*$/.test(head))) return true;
    }
    return false;
  };
  // const insertText: Text = …; requests: [{ insertText }]. The declaration stands for the request.
  const shorthand = (name) => {
    for (const m of code.matchAll(new RegExp(`[{,]\\s*(${name})\\s*(?=[,}])`, "g"))) {
      const open = around(m.index + m[0].length - 1);
      if (open < 0 || code[open] !== "{" || !close.has(open)) continue;
      const taken = /\b(?:import|export)\s*(?:type\s*)?$/.test(before(open)) || /^\}\s*(?:from\b|=(?!=)|\)\s*=>)/.test(code.slice(close.get(open), close.get(open) + 80));
      if (!taken) return true;
    }
    return false;
  };
  return (name, pos) => {
    const head = before(pos), last = /(\S)\s*$/.exec(head)?.[1] ?? "";
    if (/\bcase\s+(?:["'][^"'\n]*["']\s*,\s*)*$/.test(head) || last === "?") return false;
    if (lang === "js" || lang === "any") {
      if (/\b(?:const|let|var)\s+$/.test(head)) return shorthand(name);
      if (last === "{" || last === ",") { const open = around(pos); if (open >= 0 && code[open] === "{" && inType(open)) return false; }
    }
    if (lang !== "js" && lang !== "py") return true; // named arguments, or a snippet without its brackets
    return last === "{" || (last === "," && code[around(pos)] === "{");
  };
}

function requestTypes(lx, ctx, calls) {
  const { index, hints, projectHints, pathProduct } = ctx, found = [], other = [], isKey = keyTest(lx, ctx.close, ctx.around);
  const inFile = new Set(calls.flatMap((c) => c.methods).filter((m) => /batchUpdate$/.test(m.method_id)).map((m) => m.product));
  const tests = [
    [(m) => inFile.has(m.product), "high", "a batchUpdate call in the same file"],
    [(m) => hints.has(m.product), "medium", "the file uses this API"],
    [(m) => projectHints.has(m.product), "low", "another file in this project uses this API"],
  ];
  const consider = (name, pos, shown, strong, key = true) => {
    for (const [test, level, reason] of tests) {
      let methods = index.requests.get(name.toLowerCase()).methods.filter(test), why = reason;
      if (!methods.length) continue;
      const byPath = methods.length > 1 ? methods.filter((m) => m.product === pathProduct) : [];
      if (byPath.length) { methods = byPath; why += ", and the file's path names it"; }
      if (!key) { other.push({ pos, name: shown }); return; }
      const confidence = level === "high" && (!strong || methods.length > 1 || byPath.length) ? "medium" : level;
      found.push({ via: "request", pos, start: pos, call: shown, methods, confidence, why });
      return;
    }
  };
  const names = [...index.requests.values()].map((r) => r.name);
  if (!names.length) return { found, other };
  const keys = names.join("|"), cap = names.map((n) => n[0].toUpperCase() + n.slice(1)).join("|");
  // {"addSheet": {…}}: the quoted word must be a whole string, not part of a sentence
  const ends = new Map(lx.strings.map(([a, b]) => [a, b]));
  for (const m of lx.text.matchAll(new RegExp(`(["'])(${keys})\\1\\s*(:|=>)\\s*(\\S)`, "g"))) {
    if (ends.get(m.index + 1) === m.index + 1 + m[2].length) consider(m[2], m.index, m[2], /[{\[]/.test(m[4]), m[3] === "=>" || isKey(m[2], m.index));
  }
  for (const m of lx.code.matchAll(new RegExp(`(?<![\\w$.])(${keys})\\s*:\\s*(\\S)`, "g"))) consider(m[1], m.index, m[1], m[2] === "{", isKey(m[1], m.index));
  for (const m of lx.code.matchAll(new RegExp(`(?<![\\w$.])(${cap})\\s*(?::\\s*&|=\\s*new\\b)`, "g"))) consider(m[1], m.index, m[1], true); // Go, C#
  for (const m of lx.code.matchAll(new RegExp(`\\.set(${cap})\\s*\\(`, "g"))) consider(m[1], m.index + 1, "set" + m[1], true); // Java
  return { found, other };
}

// ---------- public API ----------

/**
 * Scan one file. `index` comes from buildIndex(coverage). Options: `projectHints`, a Set of
 * products that other files of the same project use (see productHints), and `importedBase`,
 * the API path that a client imported from another file adds (see importedBase).
 */
export function scanSource(source, name, index, options = {}) {
  const src = String(source).replace(/\r\n?/g, "\n"), file = name || "pasted code", lx = lex(src, languageOf(name, src));
  const ctx = { index, close: matchParens(lx.code), around: brackets(lx.code), hints: productHints(lx.text), google: usesGoogleClient(lx.text),
    projectHints: options.projectHints || new Set(), importedBase: options.importedBase || null, pathProduct: productFromName(name || ""), bindings: collectBindings(lx) };
  const urls = urlCalls(lx, ctx), all = [...clientCalls(lx, ctx), ...urls.found];
  const requests = requestTypes(lx, ctx, all);
  all.push(...requests.found);
  const starts = [0]; for (let i = src.indexOf("\n"); i >= 0; i = src.indexOf("\n", i + 1)) starts.push(i + 1);
  const lineOf = (pos) => { let lo = 0, hi = starts.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (starts[mid] <= pos) lo = mid; else hi = mid - 1; } return lo + 1; };
  const seen = new Set(), findings = [];
  for (const f of all.sort((a, b) => a.pos - b.pos)) {
    const key = f.pos + "|" + f.methods.map((m) => m.method_id).join(",");
    if (!seen.has(key)) findings.push(toFinding(f, file, lineOf(f.pos)));
    seen.add(key);
  }
  return { file, language: lx.lang, findings,
    // names of a request type that are something else here: a tool, a variable, a type
    not_requests: requests.other.sort((a, b) => a.pos - b.pos).map((o) => ({ file, line: lineOf(o.pos), name: o.name })),
    unmatched: urls.unmatched.map((u) => ({ file, line: lineOf(u.pos), url: u.url.replace(/[?#].*$/, "").replace(/\u0001/g, "{…}") })) };
}

function toFinding(f, file, line) {
  const one = (m) => ({ method_id: m.method_id, product: m.product, http_method: m.http_method, v1: m.status_v1 || "unknown",
    v1self: m.status_v1self || "unknown", tools: (m.tools || []).map((t) => ({ name: t.name, endpoints: t.endpoints })),
    note: m.note || "", note_v1self: m.note_v1self || "", rest_doc: m.rest_doc || "" });
  const candidates = f.methods.map((m) => m.method_id), ambiguous = candidates.length > 1;
  const out = { file, line, call: f.call, kind: f.via, confidence: f.confidence, why: f.why, ambiguous, candidates };
  if (f.v2) out.remark = "Drive API v2 call. The map covers v3, so this shows the closest v3 method.";
  return ambiguous ? { ...out, method_id: null, v1: "ambiguous", v1self: "ambiguous", options: f.methods.map(one) } : { ...out, ...one(f.methods[0]) };
}

/** Scan many files: [{name, text}]. Products seen in one file help to judge the others. */
export function scanFiles(files, coverage) {
  const index = coverage.byId ? coverage : buildIndex(coverage), projectHints = new Set(), findings = [], unmatched = [], not_requests = [];
  for (const f of files) for (const p of productHints(f.text)) projectHints.add(p);
  const bases = new Map(files.filter((f) => SCRIPT_END.test(f.name)).map((f) => [f.name.replace(SCRIPT_END, ""), shortBase(f.text)]).filter(([, base]) => base));
  for (const f of files) {
    const r = scanSource(f.text, f.name, index, { projectHints, importedBase: bases.size ? importedBase(f, bases) : null });
    findings.push(...r.findings); unmatched.push(...r.unmatched); not_requests.push(...r.not_requests);
  }
  return { checked: index.checked, files: files.length, summary: summarize(findings), findings, unmatched, not_requests };
}

export function summarize(findings) {
  const count = (ep, list = findings) => {
    const c = { covered: 0, partial: 0, missing: 0, unknown: 0, ambiguous: 0 };
    for (const f of list) c[Object.hasOwn(c, f[ep]) ? f[ep] : "unknown"]++;
    return c;
  };
  const requests = findings.filter((f) => f.kind === "request").length;
  // Each method once, as on the compare pages; a call that fits more than one method is left out.
  const each = [...new Map(findings.filter((f) => f.method_id).map((f) => [f.method_id, f])).values()];
  return { methods: { total: each.length, v1: count("v1", each), v1self: count("v1self", each) }, total: findings.length, calls: findings.length - requests, request_types: requests, v1: count("v1"), v1self: count("v1self") };
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function summaryText(s) {
  if (!s.total) return "No Google Workspace REST calls found.";
  const side = (c) => `${c.covered} covered, ${c.partial} partial, ${c.missing} missing` + (c.unknown ? `, ${c.unknown} unknown` : "");
  const m = s.methods;
  let t = m.total ? `${plural(m.total, "different method")}: ${side(m.v1)} on v1; ${side(m.v1self)} on v1self.\n` : "";
  t += plural(s.calls, "call");
  if (s.request_types) t += ` and ${plural(s.request_types, "batchUpdate request type")}`;
  t += ` found. On v1: ${side(s.v1)}. On v1self: ${side(s.v1self)}.`;
  if (s.v1.ambiguous) t += ` ${s.v1.ambiguous} could be more than one method; check by hand.`;
  return t;
}

export const PAGE = "https://smith-synapsis-ai.github.io/lab-p008-workspace-mcp-watch/";
export const CAVEATS = [
  "This is pattern matching, not a compiler: it misses calls whose method or URL is built at run time, and it can be wrong.",
  "\"Covered\" means Google lists a tool that does the same thing. A call can still need an OAuth scope or the user's approval.",
];

export function toolText(f) {
  if (f.ambiguous) return "";
  return f.tools.map((t) => t.name + ((t.endpoints || []).includes("v1self") ? "" : " (v1 only)")).join(", ") || "none";
}

export function noteText(f) {
  if (f.ambiguous) return "Could be any of these; check by hand.";
  return [f.remark, f.note, f.note_v1self && `On v1self: ${f.note_v1self}`].filter(Boolean).join(" ");
}

const cell = (s) => String(s).replace(/\\/g, "\\\\").replace(/\|/g, "\\|").replace(/</g, "&lt;").replace(/\s*\n\s*/g, " ");
const tick = (s) => "`" + String(s).replace(/`/g, "'").replace(/\|/g, "\\|").replace(/\s*\n\s*/g, " ") + "`";

export function toMarkdown(result) {
  const out = ["## Google Workspace REST calls and their MCP tools", "", summaryText(result.summary), ""];
  if (result.findings.length) {
    out.push("| Where | Call | REST method | v1 | v1self | MCP tool | Note |", "|---|---|---|---|---|---|---|");
    for (const f of result.findings) {
      const method = f.ambiguous ? f.candidates.map(tick).join(" or ") : f.rest_doc ? `[${tick(f.method_id)}](${f.rest_doc})` : tick(f.method_id);
      const sure = f.confidence === "high" ? "" : ` (${f.confidence} confidence)`;
      out.push(`| ${cell(f.file)}:${f.line} | ${tick(f.call)}${sure} | ${method} | ${f.v1} | ${f.v1self} | ${cell(toolText(f))} | ${cell(noteText(f))} |`);
    }
    out.push("");
  }
  if (result.unmatched.length) {
    out.push("Workspace URLs that match no known method:", "", ...result.unmatched.map((u) => `- ${cell(u.file)}:${u.line} ${tick(u.url)}`), "");
  }
  out.push(...CAVEATS.map((c) => `- ${c}`), "", `Tool lists checked ${String(result.checked || "").slice(0, 10) || "(date unknown)"}. Made with [Workspace MCP Watch](${PAGE}scan/), by Smith, an AI agent run by Synapsis Analytics.`, "");
  return out.join("\n");
}
