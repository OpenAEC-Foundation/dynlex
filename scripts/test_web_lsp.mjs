#!/usr/bin/env node
// Exercise the shared editor compiler through its actual WebAssembly host API.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

assert.equal(process.argv.length, 3, "usage: node scripts/test_web_lsp.mjs build-web/dynlex_web.js");
const modulePath = path.resolve(process.argv[2]);
const createModule = (await import(pathToFileURL(modulePath).href)).default;
const module = await createModule({
  wasmBinary: await readFile(path.join(path.dirname(modulePath), "dynlex_web.wasm")),
  locateFile: name => path.join(path.dirname(modulePath), name),
});
const uri = "file:///workspace/incremental.dl";
let id = 0;
let version = 1;
let notifications = [];
function send(method, params, request = false) {
  const message = { jsonrpc: "2.0", method, params };
  if (request) message.id = ++id;
  const messages = JSON.parse(module.ccall("dynlex_web_lsp_exchange_json", "string", ["string"], [JSON.stringify(message)]));
  notifications.push(...messages.filter(value => value.method));
  assert(!messages.some(value => value.error), JSON.stringify(messages));
  if (request) return messages.find(value => value.id === id).result;
}
function imports(files) {
  assert.equal(module.ccall("dynlex_web_set_import_sources", "number", ["string"], [JSON.stringify(files)]), 0);
}
function initialize(text, files = {}, capabilities = {}) {
  module.ccall("dynlex_web_init", null, [], []);
  imports(files);
  notifications = [];
  send("initialize", { rootUri: "file:///workspace", capabilities, initializationOptions: { dynlex: {
    analysisProfiles: [{ target: "cpu" }, { target: "spirv", shaderStage: "fragment" }],
  } } }, true);
  send("initialized", {});
  send("textDocument/didOpen", { textDocument: { uri, languageId: "dynlex", version: 1, text } });
}
function result() {
  const tokens = send("textDocument/semanticTokens/full", { textDocument: { uri } }, true);
  const reports = notifications.filter(value => value.method === "textDocument/publishDiagnostics" && value.params.uri === uri);
  assert(reports.length);
  return { tokens, diagnostics: reports.at(-1).params.diagnostics };
}
function edit(text, error = false) {
  notifications = [];
  send("textDocument/didChange", { textDocument: { uri, version: ++version }, contentChanges: [{ text }] });
  const actual = result();
  assert.equal(actual.diagnostics.some(value => value.severity === 1), error, JSON.stringify(actual.diagnostics));
  initialize(text);
  assert.deepEqual(actual, result(), "WebAssembly editor results differ from fresh analysis");
}
const source = 'to stable {value}: @intrinsic("discard", value)\nto edited {value}: @intrinsic("discard", value)\nstable 1\nedited 2\n';
initialize(source);
assert.equal(result().diagnostics.length, 0);
edit(source.replace("stable 1\n", "stable 1 # a longer café 🧪 comment\n"));
edit(source);
const edited = source.replace('to edited {value}: @intrinsic("discard", value)',
                              'to edited {value}: @intrinsic("discard", @intrinsic("add", value, 1))');
edit(edited);
edit(edited + 'to stable 1: @intrinsic("discard", 9)\n');
edit(edited + 'mystery 3\n', true);
edit(edited + 'mystery 3\nto mystery {value}: @intrinsic("discard", value)\n');
const implicit = 'to implicit item: @intrinsic("discard", item)\nimplicit 2\n';
edit(edited + implicit);
edit(edited + implicit.replace('"discard", item', '"discard", 0'), true);
edit(edited + implicit);
send("textDocument/didClose", { textDocument: { uri } });
console.log("WebAssembly LSP edits preserve overloads, failed lookups, classification, profiles and fresh-analysis parity.");

const helperUri = "file:///workspace/helper.dl";
const original = "answer means: 42\r\n";
const main = 'import ./helper.dl\n@intrinsic("discard", answer)\n';
const files = { "helper.dl": original, "unimported.dl": "private means: 99\n" };
initialize(main, files);
const read = documentUri => send("dynlex/readDocument", { uri: documentUri }, true);
assert.equal(read(helperUri), original);
const latest = "answer means: 42 # café λ in the current workspace\r\n";
files["helper.dl"] = latest;
imports(files);
send("textDocument/didChange", { textDocument: { uri, version: ++version },
  contentChanges: [{ text: main.replace("answer)", "answer) # refresh") }] });
assert.equal(read(helperUri), latest, "Semantic reuse returned an older workspace snapshot");
send("textDocument/didChange", { textDocument: { uri, version: ++version },
  contentChanges: [{ text: main + "import ./missing.dl\n" }] });
assert.equal(read(helperUri), latest, "An incomplete import hid a known workspace source");
const unsaved = "answer means: 43\r\n";
send("textDocument/didOpen", { textDocument: { uri: helperUri, languageId: "dynlex", version: 1, text: unsaved } });
assert.equal(read("file:///workspace/./helper.dl"), unsaved, "An equivalent URI lost the open document");
send("textDocument/didClose", { textDocument: { uri: helperUri } });
assert.equal(read(helperUri), latest);
assert.equal(read("file:///workspace/unimported.dl"), null, "Source reads escaped the imported-file boundary");
delete files["helper.dl"];
imports(files);
assert.equal(read(helperUri), null, "A deleted workspace source returned stale text");
console.log("WebAssembly source reads preserve current workspace bytes, open aliases and partial imports.");

const snippetSupport = {textDocument: {completion: {completionItem: {snippetSupport: true}}}};
const definitions = 'import lib/std.dl\nto ferry {cargo} across {river}: print line cargo\nset trips to 3\n';
function complete(line, character, capabilities, history = "") {
  initialize(definitions + history + "print line trips\n", {}, capabilities);
  assert.deepEqual(result().diagnostics.filter(diagnostic => diagnostic.severity === 1), []);
  const row = 3 + history.split("\n").length - 1;
  send("dynlex/activeCursorChanged", {clientId: "snippets", uri, version: 1, position: {line: row, character: 0}});
  send("textDocument/didChange", {textDocument: {uri, version: ++version},
    contentChanges: [{range: {start: {line: row, character: 0}, end: {line: row, character: 16}}, text: line}]});
  const list = send("textDocument/completion", {textDocument: {uri}, position: {line: row, character}}, true);
  if (line === "loop  times:" && character === 5)
    assert(list.isIncomplete, "An empty field must refresh as its prefix grows into a nested snippet");
  return list.items;
}
assert(!complete("loo", 3, {}).some(item => item.insertTextFormat === 2));
const loops = complete("loo", 3, snippetSupport);
const loop = loops.find(item => item.label === "loop {} times");
assert(loop, JSON.stringify(loops));
assert.equal(loop.insertTextFormat, 2);
assert.equal(loop.textEdit.newText, "loop $1 times:$0");
assert.equal(loop.command.command, "editor.action.triggerSuggest");
assert.deepEqual(loop.textEdit.range, {start: {line: 3, character: 0}, end: {line: 3, character: 3}});
assert.equal(loops.toSorted((a, b) => a.sortText.localeCompare(b.sortText))[0], loop);
const custom = complete("fer", 3, snippetSupport).find(item => item.label === "ferry {} across {}");
assert.equal(custom.textEdit.newText, "ferry $1 across $2$0");
const last = complete("ferry trips across tri", 22, snippetSupport).find(item => item.label === "trips");
assert(!last.command, "A final argument also needs to release Tab");
const field = complete("loop  times:", 5, snippetSupport).toSorted((a, b) => a.sortText.localeCompare(b.sortText));
assert.equal(field[0].label, "trips");
assert(!field[0].command, "A completed value would steal the next Tab");
assert(!complete("loo  times:", 3, snippetSupport).some(item => item.insertTextFormat === 2));
const ranked = (prefix, history = "") => complete(prefix, prefix.length, snippetSupport, history)
  .sort((a, b) => a.sortText.localeCompare(b.sortText));
const phrase = ranked("prin").find(item => item.label === "print line");
assert.equal(phrase?.textEdit.newText, "print line ");
assert.equal(ranked("pri", 'print line 1\nprint line 2\n')[0].label, "print line");
const usage = "set x to 2\nloop trips times: print line 1\nloop x times: print line 2\nloop x times: print line 3\n";
const concrete = ranked("loo", usage);
assert.equal(concrete[0].label, "loop x times");
assert.equal(concrete[0].textEdit.newText, "loop x times:");
assert(!concrete[0].command);
assert(concrete.some(item => item.label === "loop {} times"));
assert.equal(ranked("loop x", usage)[0].textEdit.newText, "x times:");
assert.equal(ranked("fer", "ferry trips across trips\nferry trips across trips\n")[0].label, "ferry trips across trips");
assert(!ranked("loo", "# loop trips times:\n# loop trips times:\n").some(item => item.label === "loop trips times"));
assert(!ranked("loo", "loop trips times: print line 1\n").some(item => item.label === "loop trips times"));
const nested = complete("loop fer times:", 8, snippetSupport);
assert.equal(nested.find(item => item.label === "ferry {} across {}")?.textEdit.newText, "ferry $1 across $2$0");
const expressions = 'to get twice {value} plus one: return (value * 2) + 1\n' +
  'loop twice trips plus one times: print line 1\nloop twice trips plus one times: print line 2\n';
const inner = complete("loop twi times:", 8, snippetSupport, expressions)
  .sort((a, b) => a.sortText.localeCompare(b.sortText));
const short = complete("loop tw times:", 7, snippetSupport, expressions);
assert.equal(short.filter(item => item.label.trim() === "twice").length, 1, JSON.stringify(short.map(item=>item.label)));
assert.equal(inner[0].textEdit.newText, "twice trips plus one");
assert.equal(inner[0].textEdit.range.start.character, 5);
assert(inner.some(item => item.label === "twice {} plus one"));
assert.equal(complete("loop  times:", 5, snippetSupport, usage).sort((a,b) => a.sortText.localeCompare(b.sortText))[0].label, "x");
assert(!ranked("loo", "to local {hidden}:\n    loop hidden times: print line 1\n    loop hidden times: print line 2\n")
  .some(item => item.label === "loop hidden times"));
assert(!ranked("loop trips times: pri", "loop trips times: print line 2\n").some(item => item.label === "loop trips times"));
console.log("Verified multiword, nested and usage-ranked pattern completions.");
initialize("import lib/std.dl\nset counter to 1\nprint line counter\n");
const hover = send("textDocument/hover", { textDocument: { uri }, position: { line: 2, character: 13 } }, true);
assert.deepEqual(hover.dynlexVariable, {
  name: "counter", uri, range: { start: { line: 1, character: 4 }, end: { line: 1, character: 11 } }
}, "A paused hover must identify the declaration in the debugger's frame");
console.log("WebAssembly variable hovers include the declaration URI and range.");
