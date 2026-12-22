// Which MCP tools of a TypeScript or JavaScript project lead to a line of code? Used by tools/compare.py.
//
//     echo '{"files": ["src/a.ts"], "sites": [{"file": "src/a.ts", "line": 3, "call": "gmail.users.stop("}]}' | node tools/tsmap.mjs <checkout> [folder with the tsconfig.json]
//
// Prints {"tools": [names], "sites": [{"tools", "function", "direct", "callers", "key"}]}, one entry per site.
// A site can carry a "name", such as the batchUpdate request type "deleteRange": "key" is false when no
// object on that line has a property of that name, so it is a label, a comment or a variable, not a request.
// A variable counts when the code later puts it in an object under its own name: requests: [{ deleteRange }].
// Needs the `typescript` package (npm install --no-save typescript). It reads the code with the
// compiler's own symbol tables and never runs it.
//
// A tool is one of these:
//   x.registerTool("name", ..., fn), x.tool("name", ..., fn), x.addTool({ name: "name", ... })
//   { name: "name", ..., handler: fn or Class } (also `execute`), in a list that the project registers
//   switch (toolName) { case "name": ... }, when each label is the name of a { name, inputSchema } definition
// A helper is linked to a tool only through names that resolve to one declaration in the project.
// What does not resolve (a call through an interface, for example) is left out: it never gets a guessed tool.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

const root = path.resolve(process.argv[2]);
const base = path.join(root, process.argv[3] || "");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const REGISTER = new Set(["registerTool", "tool", "addTool"]);

const config = path.join(base, "tsconfig.json");
const given = fs.existsSync(config) ? ts.readConfigFile(config, ts.sys.readFile).config?.compilerOptions ?? {} : {};
const options = {
  allowJs: true, noEmit: true, skipLibCheck: true, types: [], target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.Bundler, jsx: ts.JsxEmit.Preserve,
  ...(given.paths ? { paths: given.paths, baseUrl: path.resolve(base, given.baseUrl || ".") } : {}),
};
const names = new Map(input.files.map((f) => [path.join(root, f), f]));
const program = ts.createProgram([...names.keys()], options);
const checker = program.getTypeChecker();
const sources = program.getSourceFiles().filter((s) => names.has(path.resolve(s.fileName)));

const isText = (n) => n && (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n));
const isFunction = (n) => ts.isFunctionLike(n) && !!n.body;
const keyOf = (p) => (p.name && (ts.isIdentifier(p.name) || ts.isStringLiteral(p.name)) ? p.name.text : null);
const property = (o, key) => o.properties.find((p) => keyOf(p) === key);
const textOf = (o, key) => { const v = property(o, key)?.initializer; return isText(v) ? v.text : null; };
const each = (n, visit) => { visit(n); ts.forEachChild(n, (c) => each(c, visit)); };

// ---- the project's tools: node -> names

const defined = new Set();           // names of { name, inputSchema } definitions
for (const s of sources) each(s, (n) => { if (ts.isObjectLiteralExpression(n) && textOf(n, "name") && property(n, "inputSchema")) defined.add(textOf(n, "name")); });

const tools = new Map();
for (const s of sources) each(s, (n) => {
  if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression) && REGISTER.has(n.expression.name.text)) {
    const [first] = n.arguments;
    if (isText(first) && n.arguments.length > 1) tools.set(n, [first.text]);
    else if (first && ts.isObjectLiteralExpression(first) && textOf(first, "name")) tools.set(first, [textOf(first, "name")]);
  } else if (ts.isObjectLiteralExpression(n) && textOf(n, "name") && property(n, "description") && (property(n, "handler") || property(n, "execute"))) {
    tools.set(n, [textOf(n, "name")]);
  } else if (ts.isSwitchStatement(n)) {
    const cases = n.caseBlock.clauses.filter(ts.isCaseClause);
    if (cases.length < 2 || !cases.every((c) => isText(c.expression) && defined.has(c.expression.text))) return;
    let labels = [];                 // case "a": case "b": { ... } is one body for two tools
    for (const c of cases) {
      labels.push(c.expression.text);
      if (c.statements.length) { tools.set(c, labels); labels = []; }
    }
  }
});

// ---- units: what a name can refer to. Code inside a function belongs to that function, except the code of a tool.

const container = (n) => {
  for (let p = n.parent; p; p = p.parent) if (isFunction(p) || tools.has(p)) return p;
  return null;
};
const isUnit = (n) => tools.has(n) || ((ts.isFunctionDeclaration(n) || ts.isMethodDeclaration(n) || ts.isConstructorDeclaration(n) || ts.isAccessor(n)) ? !!n.body && !container(n)
  : (ts.isVariableDeclaration(n) || ts.isPropertyDeclaration(n) || ts.isPropertyAssignment(n)) && !!n.initializer && !container(n));
const unitOf = (n) => { for (let p = n; p; p = p.parent) if (isUnit(p)) return p; return n.getSourceFile(); };

const symbolAt = (id) => {
  let s = ts.isShorthandPropertyAssignment(id.parent) ? checker.getShorthandAssignmentValueSymbol(id.parent) : checker.getSymbolAtLocation(id);
  if (s && s.flags & ts.SymbolFlags.Alias) s = checker.getAliasedSymbol(s);
  return s;
};
const inside = (n, outer) => { for (let p = n; p; p = p.parent) if (p === outer) return true; return false; };
const abstractNames = (cls) => {
  const out = new Set();
  for (let c = cls, hops = 6; c && hops; hops--) {
    const parent = c.heritageClauses?.find((h) => h.token === ts.SyntaxKind.ExtendsKeyword)?.types[0]?.expression;
    c = parent && ts.isIdentifier(parent) ? symbolAt(parent)?.declarations?.find(ts.isClassDeclaration) : null;
    for (const m of c?.members ?? []) if (m.modifiers?.some((x) => x.kind === ts.SyntaxKind.AbstractKeyword) && keyOf(m)) out.add(keyOf(m));
  }
  return out;
};

const links = new Map();
const link = (from, to) => { if (from !== to) (links.get(from) ?? links.set(from, new Set()).get(from)).add(to); };
const references = (n, visit) => { if (ts.isTypeNode(n) && !ts.isExpressionWithTypeArguments(n)) return; if (ts.isIdentifier(n)) visit(n); ts.forEachChild(n, (c) => references(c, visit)); };
for (const s of sources) references(s, (id) => {
  if (ts.isImportSpecifier(id.parent) || ts.isImportClause(id.parent) || ts.isExportSpecifier(id.parent)) return;
  const from = unitOf(id);
  for (const d of symbolAt(id)?.declarations ?? []) {
    if (!names.has(path.resolve(d.getSourceFile().fileName)) || d.name === id) continue;
    if (ts.isClassDeclaration(d)) {
      for (const m of d.members) if (ts.isConstructorDeclaration(m) && m.body || ts.isPropertyDeclaration(m) && m.initializer) link(from, m);
      // { handler: SomeHandler }: the project makes the object and calls what the base class leaves open.
      if (tools.has(from) && ts.isPropertyAssignment(id.parent)) {
        const open = abstractNames(d);
        for (const m of d.members) if (open.has(keyOf(m)) && isUnit(m)) link(from, m);
      }
    } else if (isUnit(d) && !(inside(id, d) && !tools.has(from))) link(from, d);
  }
});

const reached = new Map();
for (const [start, labels] of tools) {
  const seen = new Set(), todo = [start];
  while (todo.length) {
    const u = todo.pop();
    if (seen.has(u)) continue;
    seen.add(u);
    for (const next of links.get(u) ?? []) if (!tools.has(next)) todo.push(next);
  }
  for (const u of seen) for (const t of labels) (reached.get(u) ?? reached.set(u, new Set()).get(u)).add(t);
}

// ---- answers

const label = (n) => {
  for (let p = n; p; p = p.parent) {
    if (tools.has(p)) return null;                       // the tool's own function; its name is the tool's
    if (ts.isConstructorDeclaration(p)) return `${p.parent.name?.text ?? "class"}.constructor`;
    if (!isFunction(p)) continue;
    if (tools.has(p.parent) || tools.has(p.parent?.parent)) return null;
    const named = p.name ? p : ts.isVariableDeclaration(p.parent) || ts.isPropertyAssignment(p.parent) || ts.isPropertyDeclaration(p.parent) ? p.parent : null;
    const name = named?.name && (ts.isIdentifier(named.name) || ts.isPrivateIdentifier(named.name)) ? named.name.text : null;
    if (name) return ts.isClassLike(named.parent) && named.parent.name ? `${named.parent.name.text}.${name}` : name;
  }
  return null;
};
const describe = (u) => { const s = u.getSourceFile(); return `${names.get(path.resolve(s.fileName))}:${s.getLineAndCharacterOfPosition(u.getStart()).line + 1}`; };
const callers = new Map();
for (const [from, all] of links) for (const to of all) (callers.get(to) ?? callers.set(to, new Set()).get(to)).add(describe(from));

const keyLines = new Map();          // file -> Set("line name") for each property of an object literal, and for the variable a { shorthand } takes
const keysOf = (s) => {
  if (!keyLines.has(s)) {
    const found = new Set();
    const add = (n) => found.add(`${s.getLineAndCharacterOfPosition(n.name.getStart()).line + 1} ${keyOf(n)}`);
    each(s, (n) => {
      if ((ts.isPropertyAssignment(n) || ts.isShorthandPropertyAssignment(n)) && keyOf(n)) add(n);
      if (ts.isShorthandPropertyAssignment(n)) for (const d of symbolAt(n.name)?.declarations ?? []) if (ts.isVariableDeclaration(d) && d.getSourceFile() === s) add(d);
    });
    keyLines.set(s, found);
  }
  return keyLines.get(s);
};

const sites = input.sites.map(({ file, line, call, name }) => {
  const s = program.getSourceFile(path.join(root, file));
  if (!s) return { tools: [], function: null, direct: false, callers: [], key: true };
  const start = s.getPositionOfLineAndCharacter(line - 1, 0), text = s.text.slice(start).split("\n", 1)[0];
  const word = (call ?? "").match(/([\w$]+)\W*$/)?.[1], at = word ? text.search(new RegExp(`(?<![\\w$])${word.replaceAll("$", "\\$")}(?![\\w$])`)) : -1;
  const pos = start + (at < 0 ? text.length - text.trimStart().length : at);      // the call itself: a line can hold more than the call
  let node = s;
  for (let next = s; next; ) { node = next; next = ts.forEachChild(node, (c) => (c.getStart() <= pos && pos < c.end ? c : undefined)); }
  const unit = unitOf(node);
  return { tools: [...(reached.get(unit) ?? [])].sort(), function: label(node), direct: tools.has(unit), callers: [...(callers.get(unit) ?? [])].sort(),
    key: !name || keysOf(s).has(`${line} ${name}`) };
});
process.stdout.write(JSON.stringify({ tools: [...new Set([...tools.values()].flat())].sort(), sites }));
