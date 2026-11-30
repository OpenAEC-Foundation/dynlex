import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { mock, test } from "node:test";
import { installBootstrap } from "../../scripts/install-macos-bootstrap.mjs";

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "dynlex-macos-bootstrap-"));
  const bin = path.join(root, "bin");
  fs.mkdirSync(bin);
  const log = path.join(root, "brew.log");
  const prefix = path.join(root, "compiler");
  const brew = path.join(bin, "brew");
  fs.writeFileSync(brew, '#!/bin/sh\nprintf "%s\\n" "$*" >> "$DYNLEX_TEST_BREW_LOG"\nif [ "$1" = --prefix ]; then printf "%s\\n" "$DYNLEX_TEST_BOOTSTRAP_PREFIX"; fi\n', { mode: 0o755 });
  const previous = { PATH: process.env.PATH, DYNLEX_TEST_BREW_LOG: process.env.DYNLEX_TEST_BREW_LOG,
    DYNLEX_TEST_BOOTSTRAP_PREFIX: process.env.DYNLEX_TEST_BOOTSTRAP_PREFIX };
  Object.assign(process.env, { PATH: bin + path.delimiter + process.env.PATH,
    DYNLEX_TEST_BREW_LOG: log, DYNLEX_TEST_BOOTSTRAP_PREFIX: prefix });
  t.after(() => {
    for (const [name, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[name]; else process.env[name] = value;
    }
    mock.restoreAll();
    fs.rmSync(root, { recursive: true, force: true });
  });
  const bytes = Buffer.from("verified test bottle");
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  const metadata = { formula: "llvm@20", version: "20.1.8", repository: "homebrew/core/llvm/20",
    bottles: { x86_64: { tag: "sonoma", rebuild: 2, sha256 }, arm64: { tag: "arm64_sequoia", rebuild: 3, sha256 } } };
  const requests = [];
  mock.method(globalThis, "fetch", async (url, options) => {
    requests.push(String(url));
    if (String(url).includes("/token?")) return Response.json({ token: "public-test-token" });
    assert.equal(options.headers.Authorization, "Bearer public-test-token");
    return new Response(bytes);
  });
  return { root, log, prefix, bytes, metadata, requests };
}

test("installs the checksum-pinned vendor bottle for each native architecture", async t => {
  const f = fixture(t);
  for (const architecture of ["x86_64", "arm64"]) {
    assert.equal(await installBootstrap(architecture, f.root, f.metadata), f.prefix);
  }
  const commands = fs.readFileSync(f.log, "utf8");
  assert.match(commands, /install --force-bottle .*llvm@20--20\.1\.8\.sonoma\.bottle\.2\.tar\.gz/);
  assert.match(commands, /install --force-bottle .*llvm@20--20\.1\.8\.arm64_sequoia\.bottle\.3\.tar\.gz/);
  assert.equal(f.requests.length, 4);
});

test("reuses only a verified cached bottle", async t => {
  const f = fixture(t);
  await installBootstrap("x86_64", f.root, f.metadata);
  f.requests.length = 0;
  await installBootstrap("x86_64", f.root, f.metadata);
  assert.deepEqual(f.requests, []);
});

test("a bad download is rejected before installation and leaves no partial archive", async t => {
  const f = fixture(t);
  f.metadata.bottles.x86_64.sha256 = "0".repeat(64);
  await assert.rejects(installBootstrap("x86_64", f.root, f.metadata), /checksum mismatch/);
  assert.equal(fs.existsSync(f.log), false);
  assert.deepEqual(fs.readdirSync(f.root).sort(), ["bin"]);
});

test("an altered cached archive fails without downloading a replacement", async t => {
  const f = fixture(t);
  fs.writeFileSync(path.join(f.root, "llvm@20--20.1.8.sonoma.bottle.2.tar.gz"), "altered");
  await assert.rejects(installBootstrap("x86_64", f.root, f.metadata), /checksum mismatch/);
  assert.deepEqual(f.requests, []);
  assert.equal(fs.existsSync(f.log), false);
});

test("unsupported architectures fail before download or installation", async t => {
  const f = fixture(t);
  await assert.rejects(installBootstrap("unsupported", f.root, f.metadata), /Unsupported macOS bootstrap architecture/);
  assert.deepEqual(f.requests, []);
});

test("vendor failures stop installation", async t => {
  const f = fixture(t);
  mock.method(globalThis, "fetch", async () => new Response("unavailable", { status: 503 }));
  await assert.rejects(installBootstrap("x86_64", f.root, f.metadata), /503/);
  assert.equal(fs.existsSync(f.log), false);
});
