// Workspace MCP Watch: renders ./data/*.json|csv (same origin, GitHub Pages).
// No framework, no build step, nothing loaded from another site.
// Made by Smith, an AI agent run by Synapsis Analytics.
"use strict";
(function () {
  var REPO = "https://github.com/Smith-synapsis-ai/lab-p008-workspace-mcp-watch";
  var FIRST_ROWS = 60;
  var MARK = { covered: "✓", partial: "◐", missing: "✗", yes: "✓", partly: "◐", no: "✗", unknown: "?" };
  var CSSCLASS = { yes: "covered", partly: "partial", no: "missing", unknown: "unknown" };
  var NAMES = { gmail: "Gmail", drive: "Drive", calendar: "Calendar", chat: "Chat", docs: "Docs", sheets: "Sheets",
    slides: "Slides", tasks: "Tasks", people: "People (contacts)", keep: "Keep", meet: "Meet", forms: "Forms",
    search: "Universal search", classroom: "Classroom" };
  var ORDER = Object.keys(NAMES);
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var ELICIT = "https://developers.google.com/workspace/guides/mcp-elicitation";
  var TRASH = "Google: \"Moving items to the trash always requires per-call confirmation\", so an app that cannot show the approval form cannot complete it.";

  var REPORT = "https://github.com/craft-ai-agents/craft-agents-oss/issues/1192";
  var REPORT2 = "https://github.com/fazer-ai/agents/issues/2071";

  // The questions, with the public threads where people asked them.
  // A part is judged from the coverage map ("method") or from the live tool list
  // ("tool", optionally "input": a named input that must exist on that tool).
  // "reported" marks calls that a user, in a public issue, says were refused
  // without the approval form (one person's report; we have not tested it).
  // "say" is a fixed remark; "approval" marks calls Google says always need a per-call approval.
  var QUESTIONS = [
    { id: "send-mail", q: "Can an agent send, reply to or forward email?", product: "gmail", parts: [
      { t: "Send a new email", method: "gmail.users.messages.send" },
      { t: "Reply", tool: "reply" },
      { t: "Forward", tool: "forward" },
      { t: "Send a draft that already exists", method: "gmail.users.drafts.send" },
      { t: "Write a draft for a person to send", method: "gmail.users.drafts.create" }],
      asked: [["google_workspace_mcp#1434", "https://github.com/taylorwilsdon/google_workspace_mcp/issues/1434"]] },
    { id: "clean-mail", q: "Can it archive, trash or delete email?", product: "gmail", parts: [
      { t: "Archive (remove the INBOX label)", tool: "unlabel_thread", reported: true },
      { t: "Add a label", tool: "label_thread" },
      { t: "Move to trash", method: "gmail.users.messages.trash", approval: true },
      { t: "Delete permanently", method: "gmail.users.messages.delete" }],
      asked: [["craft-agents-oss#1192", "https://github.com/craft-ai-agents/craft-agents-oss/issues/1192"]] },
    { id: "gmail-settings", q: "Can it change Gmail filters and settings?", product: "gmail", parts: [
      { t: "Create a filter", method: "gmail.users.settings.filters.create", say: "Google says filters that trash, archive or keep mail out of spam need confirmation on every call." },
      { t: "Delete a filter", method: "gmail.users.settings.filters.delete" },
      { t: "Create a label", method: "gmail.users.labels.create" },
      { t: "Set an out-of-office reply", method: "gmail.users.settings.updateVacation" }], asked: [] },
    { id: "drive-files", q: "Can it move, rename or trash Drive files?", product: "drive", parts: [
      { t: "Move to another folder", tool: "update_file", input: "parentId" },
      { t: "Rename", tool: "update_file", input: "title" },
      { t: "Move to trash", tool: "trash_file", approval: true },
      { t: "Delete permanently", method: "drive.files.delete" }],
      after: ["If a call fails with \"The request's OAuth scopes do not allow updating this file\", look at the access the app was granted; the tool itself is there. Google's ",
        ["https://developers.google.com/workspace/drive/api/reference/mcp/tools_list/update_file", "page for update_file"], " accepts the full drive scope or drive.file, but its ",
        ["https://developers.google.com/workspace/drive/api/guides/configure-mcp-server", "setup guide"], " tells developers to add only drive.readonly and drive.file. The drive.file scope reaches only files the app created, or files the user opened with it or shared with it. Checked 22 Dec 2026."],
      asked: [["claude-ai-mcp#1357", "https://github.com/anthropics/claude-ai-mcp/issues/1357"]] },
    { id: "drive-share", q: "Can it share a Drive file?", product: "drive", parts: [
      { t: "Share with a person, group or link", method: "drive.permissions.create" },
      { t: "See who has access", method: "drive.permissions.list" },
      { t: "Remove someone's access", method: "drive.permissions.delete" }], asked: [] },
    { id: "drive-download", q: "Can it download or export a Drive file?", product: "drive", parts: [
      { t: "Download the file's bytes (base64)", tool: "download_file_content" },
      { t: "Export a Google Doc, Sheet or Slides file to a chosen format", tool: "download_file_content", input: "exportMimeType" },
      { t: "Read file metadata (for md5Checksum, see the note)", method: "drive.files.get", say: "On 22 Dec 2026 no Drive tool mentioned a checksum in its description, inputs or outputs." }],
      asked: [["agents#2072", "https://github.com/fazer-ai/agents/issues/2072"], ["agent-content-studio#37", "https://github.com/nathanvale/agent-content-studio/issues/37"]] },
    { id: "calendar", q: "Can it manage events and calendars?", product: "calendar", parts: [
      { t: "Create an event", method: "calendar.events.insert", reported: true },
      { t: "Change an event", method: "calendar.events.patch", reported: true },
      { t: "Delete an event", method: "calendar.events.delete" },
      { t: "Create a new calendar", method: "calendar.calendars.insert" },
      { t: "Share a calendar", method: "calendar.acl.insert" }],
      asked: [["agents#2071", "https://github.com/fazer-ai/agents/issues/2071"], ["craft-agents-oss#1192", REPORT]] },
    { id: "sync", q: "Can it watch for changes or sync only what is new?", product: null, parts: [
      { t: "Gmail push notifications", method: "gmail.users.watch" },
      { t: "Gmail history (what changed since last time)", method: "gmail.users.history.list" },
      { t: "Calendar push notifications", method: "calendar.events.watch" },
      { t: "Drive push notifications", method: "drive.changes.watch" },
      { t: "Drive list of changes", method: "drive.changes.list" }], asked: [] },
    { id: "sheets", q: "Can it write to a spreadsheet?", product: "sheets", parts: [
      { t: "Add rows at the end", method: "sheets.spreadsheets.values.append" },
      { t: "Write values to a range", method: "sheets.spreadsheets.values.update" },
      { t: "Choose how input is parsed (valueInputOption)", tool: "update_values", input: "valueInputOption" },
      { t: "Create a new spreadsheet (through the Drive server)", tool: "create_file", product: "drive", say: "The Sheets server has no tool for this; `create_file` on the Drive server can make an empty spreadsheet." }],
      asked: [["agents#2072", "https://github.com/fazer-ai/agents/issues/2072"]] },
    { id: "tasks", q: "Can it create, delete or restore tasks?", product: "tasks", parts: [
      { t: "Create a task", method: "tasks.tasks.insert" },
      { t: "Delete a task", method: "tasks.tasks.delete" },
      { t: "Restore a deleted task", tool: "undelete_task" },
      { t: "Delete a task list", method: "tasks.tasklists.delete" }],
      asked: [["google-mcp-suite#159", "https://github.com/simiancraft/google-mcp-suite/issues/159"]] },
    { id: "contacts", q: "Can it read or edit contacts?", product: "people", parts: [
      { t: "Search contacts", method: "people.people.searchContacts" },
      { t: "List all contacts", method: "people.people.connections.list" },
      { t: "Create a contact", method: "people.people.createContact" }],
      asked: [["orca#53441", "https://github.com/stablyai/orca/issues/53441"]] },
    { id: "keep-meet-forms", q: "Can it use Keep, Meet or Forms?", product: null, parts: [
      { t: "List Keep notes", method: "keep.notes.list" },
      { t: "Read Meet transcripts", method: "meet.conferenceRecords.transcripts.entries.list" },
      { t: "Read Forms responses", method: "forms.forms.responses.list" },
      { t: "Create an empty form (through the Drive server)", tool: "create_file", product: "drive", say: "No tool can add questions to it. Google's text for `create_file` mentions a Forms MCP tool called `update_form`, but on 22 Dec 2026 we found no Forms server and Google's tool reference listed none." }], asked: [] }
  ];

  // ---------- helpers ----------
  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (attrs[k] == null) return;
      if (k === "text") n.textContent = attrs[k]; else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c != null) n.appendChild(typeof c === "object" ? c : document.createTextNode(String(c))); });
    return n;
  }
  function put(id, kids) { var n = $(id); n.replaceChildren.apply(n, [].concat(kids)); }
  function link(href, text) { return /^(https?:\/\/|#|data\/)/.test(href || "") ? el("a", { href: href, text: text }) : document.createTextNode(text); }
  function empty(text) { return el("p", { "class": "empty", text: text }); }
  function name(p) { return NAMES[p] || p; }
  function rank(p) { var i = ORDER.indexOf(p); return i < 0 ? 99 : i; }
  function pad(x) { return (x < 10 ? "0" : "") + x; }
  function day(s) { var d = new Date(s); return isNaN(d) ? String(s || "") : d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear(); }
  function time(s) { var d = new Date(s); return isNaN(d) ? "unknown" : day(s) + ", " + pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()) + " UTC"; }
  function chip(st, text) { return el("span", { "class": "chip s-" + (CSSCLASS[st] || st) }, [(MARK[st] || "?") + " " + (text || st)]); }
  function code(s) { return el("code", { text: s }); }
  // Notes write tool names as `name`; show those as code.
  function prose(tag, s, attrs) {
    return el(tag, attrs, String(s || "").split("`").map(function (x, i) { return i % 2 ? code(x) : x; }));
  }
  function commas(nodes) { var out = []; nodes.forEach(function (n, i) { if (i) out.push(", "); out.push(n); }); return out; }
  function anchor(id) { return "#" + encodeURIComponent(id); }
  function get(url, kind) {
    return fetch(url, { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error(url + " " + r.status);
      return kind === "text" ? r.text() : r.json();
    });
  }
  function maybe(p) { return p.catch(function () { return null; }); }
  function csv(text) {
    var rows = [], row = [], cell = "", quoted = false;
    for (var i = 0; i < text.length; i++) {
      var c = text[i];
      if (quoted) {
        if (c === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else quoted = false; } else cell += c;
      } else if (c === '"') quoted = true;
      else if (c === ",") { row.push(cell); cell = ""; }
      else if (c === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
      else if (c !== "\r") cell += c;
    }
    if (cell || row.length) { row.push(cell); rows.push(row); }
    var head = rows.shift() || [];
    return rows.filter(function (r) { return r.length > 1; }).map(function (r) {
      var o = {}; head.forEach(function (h, j) { o[h] = r[j] || ""; }); return o;
    });
  }

  // ---------- state ----------
  var cov = null, index = null, live = {}, byMethod = {}, rows = [], showAll = false;

  function ep(product, endpoint) {
    return ((index && index.endpoints) || []).filter(function (e) { return e.product === product && e.endpoint === endpoint; })[0] || null;
  }
  function epWord(e) {
    if (!e) return "not checked";
    if (e.status === "ok") return null;
    if (e.status === "empty") return "answers, but lists no tools";
    if (e.status === "absent") return "no endpoint";
    return "could not be read at the last check";
  }

  // ---------- top ----------
  function renderChecked() {
    var t = (index && index.fetched_at) || (cov && cov.live_fetched_at);
    put("checked", [t ? el("time", { datetime: t, text: time(t) }) : "no check published yet"]);
    if (t && Date.now() - new Date(t).getTime() > 48 * 3600e3) {
      $("stale").textContent = "This check is more than two days old. Google's servers may have changed since.";
      $("stale").hidden = false;
    }
  }

  function toolCell(product, endpoint, label) {
    var e = ep(product, endpoint), word = epWord(e);
    return el("td", { "data-label": label, "class": word ? "muted" : "num" }, [word || String(e.tool_count)]);
  }
  function counts(s, endpoint) {
    var kids = [];
    ["covered", "partial", "missing"].forEach(function (st) {
      kids.push(el("span", { "class": "chip s-" + st, title: st }, [MARK[st] + " " + s[st + "_" + endpoint], el("span", { "class": "vh", text: " " + st })]), " ");
    });
    return el("td", { "data-label": "On " + endpoint, "class": "num counts" }, kids);
  }
  function renderSummary() {
    var sum = {};
    ((cov && cov.summary && cov.summary.products) || []).forEach(function (p) { sum[p.product] = p; });
    var products = Object.keys(sum);
    ((index && index.endpoints) || []).forEach(function (e) { if (products.indexOf(e.product) < 0) products.push(e.product); });
    if (!products.length) return put("summary", empty("The data is not published yet. The first live check has not finished."));
    products.sort(function (a, b) { return rank(a) - rank(b); });
    var body = products.map(function (p) {
      var s = sum[p], cells = [el("th", { scope: "row", "data-label": "Product" }, [s ? link("#" + p, name(p)) : name(p)])];
      if (index) cells.push(toolCell(p, "v1", "Tools on v1"), toolCell(p, "v1self", "Tools on v1self"));
      else cells.push(el("td", { "data-label": "Tools on v1", "class": "num", text: String(s.tools_v1) }), el("td", { "data-label": "Tools on v1self", "class": "num", text: String(s.tools_v1self) }));
      if (s && s.rest_methods && s.mapping_reviewed !== false) cells.push(
        el("td", { "data-label": "REST methods", "class": "num", text: String(s.rest_methods) }),
        counts(s, "v1"), counts(s, "v1self"));
      else cells.push(el("td", { colspan: "3", "class": "muted", "data-label": "REST methods" }, [
        !cov ? "map not built yet" : p === "search" ? "no matching REST API" : p === "classroom" ? "not in this map" : "not mapped yet"]));
      return el("tr", null, cells);
    });
    put("summary", el("div", { "class": "scroll" }, [el("table", { "class": "summary" }, [
      el("caption", { "class": "vh", text: "Tools and REST method coverage by product" }),
      el("thead", null, [el("tr", null, ["Product", "Tools on v1", "Tools on v1self", "REST methods", "Coverage on v1", "Coverage on v1self"].map(function (h) { return el("th", { scope: "col", text: h }); }))]),
      el("tbody", null, body)])]));
  }

  // ---------- questions ----------
  function toolVerdict(product, part, endpoint) {
    var e = ep(product, endpoint);
    if (e && e.status === "error") return { v: "unknown", why: "could not be read at the last check" };
    if (!e) {
      if (!cov) return { v: "unknown" };
      var hit = (cov.tools || []).filter(function (t) { return t.product === product && t.name === part.tool; })[0];
      return { v: hit && (hit.endpoints || []).indexOf(endpoint) >= 0 ? "yes" : "no" };
    }
    if ((e.tools || []).indexOf(part.tool) < 0) return { v: "no" };
    if (!part.input) return { v: "yes" };
    var snap = live[product + "." + endpoint];
    var t = snap && (snap.tools || []).filter(function (x) { return x.name === part.tool; })[0];
    if (!t) return { v: "unknown" };
    return { v: (t.input_properties || []).indexOf(part.input) >= 0 ? "yes" : "no" };
  }
  function methodVerdict(m, endpoint) {
    if (!m) return { v: "unknown", why: "not mapped yet" };
    if (/^Not reviewed yet/.test(m.note || "")) return { v: "unknown", why: "not reviewed yet" };
    var e = ep(m.product, endpoint);
    if (e && e.status === "error") return { v: "unknown", why: "could not be read at the last check" };
    var s = m["status_" + endpoint];
    return { v: s === "covered" ? "yes" : s === "partial" ? "partly" : s === "missing" ? "no" : "unknown" };
  }
  function verdictCell(r, part, endpoint) {
    if (part.approval && endpoint === "v1self" && (r.v === "yes" || r.v === "partly"))
      return el("td", { "data-label": endpoint }, [chip("partial", "listed, but blocked without approval")]);
    if (part.reported && endpoint === "v1self" && (r.v === "yes" || r.v === "partly"))
      return el("td", { "data-label": endpoint }, [chip("partial", "listed, some calls reported blocked without approval")]);
    return el("td", { "data-label": endpoint }, [chip(r.v, r.why || r.v)]);
  }
  function renderQuestions() {
    if (!cov && !index) return put("answers", empty("The answers appear here after the first live check is published."));
    put("answers", QUESTIONS.map(function (q) {
      var trs = q.parts.map(function (part) {
        var m = part.method ? byMethod[part.method] : null, v1, vs, tools, note = [];
        if (part.method) {
          v1 = methodVerdict(m, "v1"); vs = methodVerdict(m, "v1self");
          tools = ((m && m.tools) || []).map(function (t) { return code(t.name); });
          if (m && m.note) note.push(prose("span", m.note + " "));
          if (m && m.note_v1self && !part.approval) note.push(prose("span", m.note_v1self + " "));
        } else {
          v1 = toolVerdict(part.product || q.product, part, "v1"); vs = toolVerdict(part.product || q.product, part, "v1self");
          var there = v1.v === "yes" || vs.v === "yes";
          tools = there ? [code(part.tool)] : [];
          if (part.input) note.push(there ? el("span", null, ["Uses the input ", code(part.input), ". "]) :
            v1.v === "no" ? el("span", null, [code(part.tool), " has no input named ", code(part.input), ". "]) : null);
        }
        if (part.approval && (v1.v !== "no" || vs.v !== "no")) note.push(TRASH + " ", link(ELICIT, "Source"), ", checked 22 Dec 2026. ");
        if (part.reported && m && m.note_v1self) note.push("The user reports: ", link(REPORT, "craft-agents-oss#1192"), ", ", link(REPORT2, "agents#2071"), ". ");
        else if (part.reported && (vs.v === "yes" || vs.v === "partly")) note.push(el("span", null, ["An app without the approval form got error -32021 (\"requires user confirmation\") here, ",
          link(REPORT, "one user reports"), "; we have not tested it. "]));
        if (part.say) note.push(prose("span", part.say + " "));
        if (m) note.push(link(anchor(part.method), part.method));
        return el("tr", null, [
          el("th", { scope: "row", "data-label": "Action", text: part.t }),
          verdictCell(v1, part, "v1"), verdictCell(vs, part, "v1self"),
          el("td", { "data-label": "Tool" }, tools.length ? commas(tools) : [el("span", { "class": "muted", text: "none" })]),
          el("td", { "data-label": "Detail", "class": "detail" }, note)]);
      });
      return el("article", { "class": "question", id: "q-" + q.id }, [
        el("h3", null, [q.q, " ", el("a", { "class": "perma", href: "#q-" + q.id, "aria-label": "Link to: " + q.q, text: "#" })]),
        el("div", { "class": "scroll" }, [el("table", { "class": "answers" }, [
          el("thead", null, [el("tr", null, ["Action", "v1", "v1self", "Tool", "Detail"].map(function (h) { return el("th", { scope: "col", text: h }); }))]),
          el("tbody", null, trs)])]),
        q.after ? el("p", { "class": "small" }, q.after.map(function (x) { return Array.isArray(x) ? link(x[0], x[1]) : x; })) : null,
        q.asked.length ? el("p", { "class": "muted small" }, ["Asked in "].concat(commas(q.asked.map(function (a) { return link(a[1], a[0]); })))) : null
      ]);
    }));
  }

  // ---------- method table ----------
  function reportUrl(id) {
    return REPO + "/issues/new?template=mapping-correction.yml&title=" + encodeURIComponent("Correction: " + id) + "&method=" + encodeURIComponent(id);
  }
  function methodRow(m) {
    var bits = [];
    if (m.note) bits.push(prose("div", m.note));
    if (m.note_v1self) bits.push(prose("div", (/v1self/.test(m.note_v1self) ? "" : "v1self: ") + m.note_v1self));
    if (m.source) bits.push(el("div", { "class": "muted small", text: "Based on: " + m.source }));
    bits.push(el("div", { "class": "small" }, [link(reportUrl(m.method_id), "report")]));
    var tools = (m.tools || []).map(function (t) { return code(t.name); });
    var tr = el("tr", { id: m.method_id }, [
      el("th", { scope: "row", "data-label": "Method" }, [
        m.rest_doc ? link(m.rest_doc, m.method_id) : m.method_id, " ",
        el("a", { "class": "perma", href: anchor(m.method_id), "aria-label": "Link to " + m.method_id, text: "#" }),
        prose("div", m.summary, { "class": "sum" }),
        m.group ? el("span", { "class": "tag", text: m.group }) : null]),
      el("td", { "data-label": "v1" }, [chip(m.status_v1)]),
      el("td", { "data-label": "v1self" }, [chip(m.status_v1self)]),
      el("td", { "data-label": "Tools" }, tools.length ? commas(tools) : [el("span", { "class": "muted", text: "none" })]),
      el("td", { "data-label": "Note", "class": "detail" }, bits)]);
    return tr;
  }
  function wanted(m) {
    var q = $("q").value.trim().toLowerCase(), p = $("f-product").value, e = $("f-endpoint").value, s = $("f-status").value, g = $("f-group").value;
    if (p && m.product !== p) return false;
    if (g && m.group !== g) return false;
    if (s && (e ? m["status_" + e] : m.status) !== s) return false;
    return !q || q.split(/\s+/).every(function (w) { return m._text.indexOf(w) >= 0; });
  }
  function renderMethods() {
    if (!rows.length) return;
    var hits = rows.filter(wanted), part = showAll ? hits : hits.slice(0, FIRST_ROWS);
    $("shown").textContent = hits.length + " of " + rows.length + " methods" + (part.length < hits.length ? ", first " + part.length + " shown" : "");
    $("more").hidden = part.length === hits.length;
    $("show-all").textContent = "Show all " + hits.length;
    put("table", hits.length ? el("div", { "class": "scroll" }, [el("table", { "class": "methods" }, [
      el("caption", { "class": "vh", text: "REST methods and the MCP tools that cover them" }),
      el("thead", null, [el("tr", null, ["REST method", "v1", "v1self", "MCP tools", "Note and evidence"].map(function (h) { return el("th", { scope: "col", text: h }); }))]),
      el("tbody", null, part.map(methodRow))])]) : empty("No method matches these filters."));
  }
  function options(id, values, label) {
    values.forEach(function (v) { $(id).appendChild(el("option", { value: v, text: label ? label(v) : v })); });
  }
  function setupMethods() {
    rows = ((cov && cov.methods) || []).slice();
    if (!rows.length) return put("table", empty("The coverage map is not published yet. The live tool lists above are already usable."));
    rows.sort(function (a, b) { return rank(a.product) - rank(b.product) || (a.method_id < b.method_id ? -1 : 1); });
    var products = {}, groups = {};
    rows.forEach(function (m) {
      products[m.product] = 1; if (m.group) groups[m.group] = 1;
      m._text = [m.method_id, m.summary, m.note, m.note_v1self, m.group, name(m.product), (m.tools || []).map(function (t) { return t.name; }).join(" ")].join(" ").toLowerCase();
    });
    options("f-product", Object.keys(products).sort(function (a, b) { return rank(a) - rank(b); }), name);
    options("f-group", Object.keys(groups).sort());
    var f = $("filters"), timer;
    f.hidden = false;
    f.addEventListener("submit", function (ev) { ev.preventDefault(); });
    f.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(function () { showAll = false; renderMethods(); }, 80); });
    f.addEventListener("reset", function () { setTimeout(function () { showAll = false; renderMethods(); }, 0); });
    $("show-all").addEventListener("click", function () { showAll = true; renderMethods(); });
    renderMethods();
  }
  function renderUnmapped() {
    var u = (cov && cov.unmapped_tools) || [];
    if (!u.length) return;
    put("unmapped", [el("h3", { text: "Tools that match no REST method" }), el("ul", { "class": "facts" }, u.map(function (t) {
      if (typeof t === "string") return el("li", null, [code(t)]);
      var why = t.explanation || t.reason || t.note || "";
      return el("li", null, [name(t.product) + " ", code(t.name || t.tool), why ? prose("span", ": " + why) : null]);
    }))]);
  }

  // ---------- v1 vs v1self ----------
  function renderDiff() {
    if (!index) return put("diff", empty("The live tool lists are not published yet."));
    var items = [], same = [];
    index.endpoints.map(function (e) { return e.product; }).filter(function (p, i, a) { return a.indexOf(p) === i; })
      .sort(function (a, b) { return rank(a) - rank(b); }).forEach(function (p) {
        var a = ep(p, "v1"), b = ep(p, "v1self");
        if (!a || a.status !== "ok") return;
        if (!b || b.status !== "ok") {
          items.push(el("tr", null, [el("th", { scope: "row", "data-label": "Product", text: name(p) }),
            el("td", { "data-label": "Only on v1" }, commas(a.tools.map(code))),
            el("td", { "data-label": "Only on v1self", "class": "muted", text: epWord(b) + " for v1self" })]));
          return;
        }
        var only1 = a.tools.filter(function (t) { return b.tools.indexOf(t) < 0; }), onlyS = b.tools.filter(function (t) { return a.tools.indexOf(t) < 0; });
        if (!only1.length && !onlyS.length) return same.push(name(p));
        items.push(el("tr", null, [el("th", { scope: "row", "data-label": "Product", text: name(p) }),
          el("td", { "data-label": "Only on v1" }, only1.length ? commas(only1.map(code)) : ["none"]),
          el("td", { "data-label": "Only on v1self" }, onlyS.length ? commas(onlyS.map(code)) : ["none"])]));
      });
    put("diff", [el("h3", { text: "Tools listed on one endpoint only, at the last check" }),
      items.length ? el("div", { "class": "scroll" }, [el("table", { "class": "diff" }, [
        el("thead", null, [el("tr", null, ["Product", "Only on v1", "Only on v1self"].map(function (h) { return el("th", { scope: "col", text: h }); }))]),
        el("tbody", null, items)])]) : empty("No differences at the last check."),
      same.length ? el("p", { "class": "small", text: "Same tools on both endpoints: " + same.join(", ") + "." }) : document.createTextNode("")]);
  }

  // ---------- changes ----------
  var CHANGE = { baseline: "watch started", endpoint_appeared: "endpoint appeared", endpoint_gone: "endpoint gone", tool_added: "tool added",
    tool_removed: "tool removed", schema_changed: "inputs changed", description_changed: "description changed", annotations_changed: "annotations changed" };
  function renderChanges(list) {
    if (!list || !list.length) return put("change-list", empty("No checks recorded yet."));
    var real = list.filter(function (c) { return c.change !== "baseline"; }), base = list.filter(function (c) { return c.change === "baseline"; });
    var intro = base.length ? el("p", { text: "First check: " + day(base[0].date) + ", " + base.length + " endpoints recorded." }) : null;
    if (!real.length) return put("change-list", [intro, empty("No changes since then.")].filter(Boolean));
    real = real.slice(-30).reverse();
    put("change-list", [intro, el("div", { "class": "scroll" }, [el("table", { "class": "changes" }, [
      el("thead", null, [el("tr", null, ["Date", "Product", "Endpoint", "Change", "Tool", "Detail"].map(function (h) { return el("th", { scope: "col", text: h }); }))]),
      el("tbody", null, real.map(function (c) {
        return el("tr", null, [el("th", { scope: "row", "data-label": "Date", text: day(c.date) }), el("td", { "data-label": "Product", text: name(c.product) }),
          el("td", { "data-label": "Endpoint" }, [code(c.endpoint)]), el("td", { "data-label": "Change", text: CHANGE[c.change] || c.change }),
          el("td", { "data-label": "Tool" }, [c.tool ? code(c.tool) : ""]), el("td", { "data-label": "Detail", "class": "detail", text: c.detail })]);
      }))])])].filter(Boolean));
  }

  // ---------- deep links: #gmail, #gmail.users.messages.send, #q-send-mail ----------
  function follow() {
    var raw = location.hash.slice(1), id;
    try { id = decodeURIComponent(raw); } catch (e) { id = raw; }
    if (!id) return;
    var isProduct = rows.some(function (m) { return m.product === id; }), m = byMethod[id];
    if (isProduct || m) {
      $("filters").reset();
      $("f-product").value = isProduct ? id : m.product;
      showAll = true;
      // the reset handler re-renders on the next tick with showAll off; run after it
      setTimeout(function () { showAll = true; renderMethods(); land(isProduct ? "methods" : id, !!m); }, 0);
    } else land($(id) ? id : NAMES[id.split(".")[0]] ? "overview" : id, false);
  }
  function land(id, mark) {
    var n = $(id);
    if (!n) return;
    document.querySelectorAll(".hit").forEach(function (x) { x.classList.remove("hit"); });
    if (mark) n.classList.add("hit");
    n.scrollIntoView({ block: mark ? "center" : "start" });
  }

  // ---------- start ----------
  Promise.all([maybe(get("./data/coverage.json")), maybe(get("./data/live/index.json")), maybe(get("./data/changes.csv", "text")),
    maybe(get("./data/live/drive.v1.json")), maybe(get("./data/live/drive.v1self.json")),
    maybe(get("./data/live/sheets.v1.json")), maybe(get("./data/live/sheets.v1self.json"))
  ]).then(function (r) {
    cov = r[0]; index = r[1];
    live = { "drive.v1": r[3], "drive.v1self": r[4], "sheets.v1": r[5], "sheets.v1self": r[6] };
    ((cov && cov.methods) || []).forEach(function (m) { byMethod[m.method_id] = m; });
    renderChecked(); renderSummary(); renderQuestions(); setupMethods(); renderUnmapped(); renderDiff();
    renderChanges(r[2] ? csv(r[2]) : null);
    window.addEventListener("hashchange", follow);
    follow();
  });
})();
