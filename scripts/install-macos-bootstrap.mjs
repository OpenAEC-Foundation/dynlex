#!/usr/bin/env node
import { execFileSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import { rename, rm } from "node:fs/promises";
import path from "node:path";
import { Readable, Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath, pathToFileURL } from "node:url";

async function fileDigest(filename) {
  const hash = createHash("sha256");
  for await (const bytes of fs.createReadStream(filename)) hash.update(bytes);
  return hash.digest("hex");
}

async function requireResponse(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) throw new Error(`Homebrew bootstrap download failed: HTTP ${response.status} from ${url}`);
  return response;
}

export async function installBootstrap(architecture, cacheDirectory, metadata) {
  const bottle = metadata.bottles[architecture];
  if (!bottle) throw new Error(`Unsupported macOS bootstrap architecture: ${architecture}`);
  const filename = `${metadata.formula}--${metadata.version}.${bottle.tag}.bottle.${bottle.rebuild}.tar.gz`;
  fs.mkdirSync(cacheDirectory, { recursive: true });
  const archive = path.join(cacheDirectory, filename);
  if (!fs.existsSync(archive)) {
    const tokenResponse = await requireResponse(
      `https://ghcr.io/token?service=ghcr.io&scope=repository:${metadata.repository}:pull`);
    const { token } = await tokenResponse.json();
    if (typeof token !== "string" || token.length === 0) throw new Error("Homebrew registry returned no pull token");
    const response = await requireResponse(
      `https://ghcr.io/v2/${metadata.repository}/blobs/sha256:${bottle.sha256}`,
      { headers: { Authorization: `Bearer ${token}` } });
    const temporary = `${archive}.${randomUUID()}.download`;
    const hash = createHash("sha256");
    try {
      await pipeline(Readable.fromWeb(response.body), new Transform({
        transform(bytes, encoding, callback) { hash.update(bytes); callback(null, bytes); },
      }), fs.createWriteStream(temporary, { flags: "wx" }));
      if (hash.digest("hex") !== bottle.sha256) throw new Error(`Homebrew bootstrap checksum mismatch: ${filename}`);
      await rename(temporary, archive);
    } finally {
      await rm(temporary, { force: true });
    }
  } else if (await fileDigest(archive) !== bottle.sha256) {
    throw new Error(`Homebrew bootstrap checksum mismatch: ${filename}`);
  }
  execFileSync("brew", ["install", "--force-bottle", archive], {
    stdio: [0, 2, 2], env: { ...process.env, HOMEBREW_NO_INSTALL_UPGRADE: "1" },
  });
  return execFileSync("brew", ["--prefix", metadata.formula], { encoding: "utf8" }).trim();
}

async function main() {
  if (process.argv.length !== 4) throw new Error("Usage: install-macos-bootstrap.mjs <architecture> <cache-directory>");
  const project = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
  const metadata = JSON.parse(fs.readFileSync(path.join(project, "metadata/MACOS_BOOTSTRAP_TOOLCHAIN.json"), "utf8"));
  const toolchain = fs.readFileSync(path.join(project, "metadata/LLVM_TOOLCHAIN"), "utf8");
  const minimumRecord = /^bootstrap (\d+)$/m.exec(toolchain);
  if (!minimumRecord) throw new Error("LLVM_TOOLCHAIN does not declare its bootstrap compiler minimum");
  const minimum = Number(minimumRecord[1]);
  if (Number(metadata.version.split(".")[0]) < minimum) {
    throw new Error(`Pinned macOS bootstrap compiler is older than Clang ${minimum}`);
  }
  const prefix = await installBootstrap(process.argv[2], process.argv[3], metadata);
  process.stdout.write(prefix + "\n");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
