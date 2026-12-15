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
function initialize(text, files = {}) {
  module.ccall("dynlex_web_init", null, [], []);
  imports(files);
  notifications = [];
  send("initialize", { rootUri: "file:///workspace", capabilities: {}, initializationOptions: { dynlex: {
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

initialize("import lib/std.dl\nset counter to 1\nprint line counter\n");
const hover = send("textDocument/hover", { textDocument: { uri }, position: { line: 2, character: 13 } }, true);
assert.deepEqual(hover.dynlexVariable, {
  name: "counter", uri, range: { start: { line: 1, character: 4 }, end: { line: 1, character: 11 } }
}, "A paused hover must identify the declaration in the debugger's frame");
console.log("WebAssembly variable hovers include the declaration URI and range.");
