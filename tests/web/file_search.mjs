import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  buildRuntimeImports,
  createRuntimeFilesystem,
  inspectRuntimeWasmLayout,
  isSupportedRuntimeImport
} from "../../src/web/ide/public/compiler/runtimeImports.js";
import { observeAllocations } from "./allocation_probe.mjs";

const project = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const shippedOnly = process.argv[2] === "--shipped-only";
const compiler = shippedOnly ? null : path.resolve(process.argv[2]);
const names = ["file_search", "file_search_long_literal"];
const temporary = mkdtempSync(path.join(tmpdir(), "dynlex-file-search-wasm-"));
async function check(bytes, name, target) {
  const module = await WebAssembly.compile(bytes);
  assert.ok(WebAssembly.Module.imports(module).every(isSupportedRuntimeImport));
  const output = [];
  const imports = buildRuntimeImports(output, createRuntimeFilesystem(), inspectRuntimeWasmLayout(bytes));
  const allocations = observeAllocations(imports, 32 * 1024 * 1024);
  const instance = await WebAssembly.instantiate(module, imports);
  instance.exports.main();
  const expected = readFileSync(path.join(project, "tests/integration", name, "expected.txt"), "utf8");
  assert.equal(output.join(""), expected, `${name}: ${target}`);
  assert.equal(allocations.live, 0, `${name}: retained program allocations`);
  console.log(`${name}: ${target} passed (${allocations.peak} peak bytes, zero retained)`);
}
try {
  if (!shippedOnly) {
    for (const name of names) {
      const fixture = path.join(project, "tests/integration", name);
      const wasm = path.join(temporary, `${name}.wasm`);
      execFileSync(compiler, [path.join(fixture, "main.dl"), "--emit-wasm", "-o", wasm], { cwd: project });
      await check(readFileSync(wasm), name, "native compiler/WebAssembly");
    }
  }
  if (shippedOnly || process.argv.includes("--shipped")) {
    const sources = Object.fromEntries(names.map(name => {
      const entry = `tests/integration/${name}/main.dl`;
      return [entry, readFileSync(path.join(project, entry), "utf8")];
    }));
    const request = path.join(temporary, "request.json");
    writeFileSync(request, JSON.stringify({sources, jobs: names.map(name => ({
      entry: `tests/integration/${name}/main.dl`, kind: "wasm", output: `${name}.wasm`
    }))}));
    const environment = {...process.env};
    delete environment.DYNLEX_PROJECT_COMPILER;
    execFileSync(process.execPath, [path.join(project, "scripts/compile_project.mjs"), request, temporary],
      {cwd: project, stdio: "inherit", env: environment});
    for (const name of names) {
      await check(readFileSync(path.join(temporary, `${name}.wasm`)), name, "shipped compiler/WebAssembly");
    }
  }
} finally {
  rmSync(temporary, { recursive: true, force: true });
}
