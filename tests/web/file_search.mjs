import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  buildRuntimeImports,
  createRuntimeFilesystem,
  inspectRuntimeWasmLayout,
  isSupportedRuntimeImport
} from "../../src/web/ide/public/compiler/runtimeImports.js";

const project = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const compiler = path.resolve(process.argv[2]);
const temporary = mkdtempSync(path.join(tmpdir(), "dynlex-file-search-wasm-"));
try {
  for (const name of ["file_search", "file_search_long_literal"]) {
    const fixture = path.join(project, "tests/integration", name);
    const wasm = path.join(temporary, `${name}.wasm`);
    execFileSync(compiler, [path.join(fixture, "main.dl"), "--emit-wasm", "-o", wasm], { cwd: project });
    const bytes = readFileSync(wasm);
    const module = await WebAssembly.compile(bytes);
    assert.ok(WebAssembly.Module.imports(module).every(isSupportedRuntimeImport));
    const output = [];
    const imports = buildRuntimeImports(output, createRuntimeFilesystem(), inspectRuntimeWasmLayout(bytes));
    const instance = await WebAssembly.instantiate(module, imports);
    instance.exports.main();
    assert.equal(output.join("").trim(), readFileSync(path.join(fixture, "expected.txt"), "utf8").trim(), name);
    console.log(`${name}: DynLex WebAssembly search passed`);
  }
} finally {
  rmSync(temporary, { recursive: true, force: true });
}
