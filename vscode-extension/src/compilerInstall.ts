import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants, createReadStream, createWriteStream } from 'node:fs';
import { access, mkdir, mkdtemp, rename, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import * as path from 'node:path';
import { pipeline } from 'node:stream/promises';
import { promisify } from 'node:util';

export type InstallScope = 'user' | 'system';

interface CompilerRelease {
    portable: string;
    system: string;
}

interface CompilerLocations {
    configuredPath?: string;
    workspacePath?: string;
    extensionPath: string;
    storagePath: string;
    version: string;
    preferredScope?: InstallScope;
}

const run = promisify(execFile);
const repository = 'OpenAEC-Foundation/dynlex';
const compilerName = process.platform === 'win32' ? 'dynlex.exe' : 'dynlex';
const windowsAppPath = 'HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\dynlex.exe';

export function compilerRelease(platform: string, architecture: string): CompilerRelease | undefined {
    if (architecture !== 'x64' && architecture !== 'arm64') {
        return undefined;
    }
    switch (platform) {
        case 'win32':
            return { portable: `windows-${architecture}-tar`, system: `windows-${architecture}-msi` };
        case 'darwin':
            return { portable: 'macos-universal-tar', system: 'macos-universal-pkg' };
        case 'linux':
            return { portable: `linux-${architecture}-tar`, system: `linux-${architecture}-deb` };
    }
}

function windowsTool(...segments: string[]): string {
    return path.join(process.env.SystemRoot!, 'System32', ...segments);
}

function hasErrorCode(error: unknown, ...codes: (string | number)[]): boolean {
    return error instanceof Error && codes.includes((error as NodeJS.ErrnoException).code ?? '');
}

async function executable(file: string): Promise<string | undefined> {
    try {
        await access(file, constants.X_OK);
        return (await stat(file)).isFile() ? file : undefined;
    } catch (error) {
        if (!hasErrorCode(error, 'ENOENT', 'ENOTDIR', 'EACCES')) {
            throw error;
        }
    }
}

function managedPrefix(storagePath: string, version: string): string {
    return path.join(storagePath, 'compiler', version);
}

function compilerInPrefix(prefix: string): string {
    return path.join(prefix, 'bin', compilerName);
}

async function systemCompiler(): Promise<string | undefined> {
    switch (process.platform) {
        case 'win32': {
            let result;
            try {
                result = await run(windowsTool('reg.exe'), ['query', windowsAppPath, '/ve', '/reg:64'], {
                    timeout: 5000,
                    windowsHide: true,
                });
            } catch (error) {
                if (hasErrorCode(error, 1)) {
                    return undefined;
                }
                throw error;
            }
            const registered = result.stdout.match(/^\s*.*?\s+REG_SZ\s+([^\r\n]+)$/m)?.[1].trim();
            return registered && path.isAbsolute(registered) ? executable(registered) : undefined;
        }
        case 'darwin':
            return executable('/usr/local/bin/dynlex');
        case 'linux':
            return executable('/usr/bin/dynlex');
    }
}

async function compilerOnPath(): Promise<string | undefined> {
    for (const entry of (process.env.PATH ?? '').split(path.delimiter)) {
        const directory = process.platform === 'win32' ? entry.replace(/^"(.*)"$/, '$1') : entry;
        if (path.isAbsolute(directory)) {
            const found = await executable(path.join(directory, compilerName));
            if (found) {
                return found;
            }
        }
    }
}

export async function findCompiler(locations: CompilerLocations): Promise<string | undefined> {
    const { configuredPath, workspacePath, extensionPath, storagePath, version, preferredScope } = locations;
    if (configuredPath) {
        return workspacePath && !path.isAbsolute(configuredPath)
            ? path.join(workspacePath, configuredPath)
            : configuredPath;
    }

    const development = await executable(path.join(extensionPath, '..', 'build', compilerName))
        ?? await executable(compilerInPrefix(extensionPath));
    if (development) {
        return development;
    }

    const managed = compilerInPrefix(managedPrefix(storagePath, version));
    if (preferredScope === 'user') {
        const preferred = await executable(managed);
        if (preferred) {
            return preferred;
        }
    }
    if (preferredScope === 'system') {
        const preferred = await systemCompiler();
        if (preferred) {
            return preferred;
        }
    }
    return await compilerOnPath()
        ?? (preferredScope === 'system' ? undefined : await systemCompiler())
        ?? (preferredScope === 'user' ? undefined : await executable(managed));
}

export async function systemInstallAvailable(): Promise<boolean> {
    switch (process.platform) {
        case 'win32':
            return Boolean(await executable(windowsTool('msiexec.exe')));
        case 'darwin':
            return Boolean(await executable('/usr/bin/osascript'));
        case 'linux':
            return Boolean(await executable('/usr/bin/pkexec') && await executable('/usr/bin/apt-get'));
        default:
            return false;
    }
}

async function downloadPackage(
    version: string,
    assetId: string,
    directory: string,
    fetchRelease: typeof fetch,
): Promise<string> {
    const releaseUrl = `https://github.com/${repository}/releases/download/v${version}`;
    const get = async (name: string) => {
        const response = await fetchRelease(`${releaseUrl}/${name}`, {
            signal: AbortSignal.timeout(15 * 60 * 1000),
        });
        if (!response.ok || !response.body) {
            throw new Error(`DynLex ${version} release download failed for ${name} (HTTP ${response.status}).`);
        }
        return response;
    };

    const manifestName = 'release-manifest.txt';
    const [checksums, manifest] = await Promise.all([
        get('SHA256SUMS').then(response => response.text()),
        get(manifestName).then(response => response.text()),
    ]);
    const checksumFor = (name: string) => {
        const entries = checksums.split(/\r?\n/)
            .map(line => /^([0-9a-f]{64}) [ *](.+)$/.exec(line))
            .filter(entry => entry?.[2] === name);
        if (entries.length !== 1) {
            throw new Error(`Expected one checksum for ${name} in the DynLex ${version} release.`);
        }
        return entries[0]![1];
    };

    if (createHash('sha256').update(manifest).digest('hex') !== checksumFor(manifestName)) {
        throw new Error(`Checksum mismatch for the DynLex ${version} release manifest.`);
    }
    const lines = manifest.split(/\r?\n/);
    const assets = lines.map(line => line.split(/\s+/))
        .filter(fields => fields[0] === 'asset' && fields[1] === assetId);
    if (lines[0] !== 'schema 1' || lines[1] !== `repository ${repository}` || assets.length !== 1
        || assets[0].length !== 6 || !/^dynlex-[a-z0-9.-]+$/.test(assets[0][5])) {
        throw new Error(`Invalid DynLex ${version} release manifest entry for ${assetId}.`);
    }

    const name = assets[0][5];
    const expectedChecksum = checksumFor(name);
    const asset = path.join(directory, name);
    const response = await get(name);
    await pipeline(response.body!, createWriteStream(asset, { flags: 'wx' }));
    const actualChecksum = createHash('sha256');
    for await (const chunk of createReadStream(asset)) {
        actualChecksum.update(chunk);
    }
    if (actualChecksum.digest('hex') !== expectedChecksum) {
        throw new Error(`Checksum mismatch for ${name} from the DynLex ${version} release.`);
    }
    return asset;
}

async function verifyCompiler(file: string, version: string): Promise<void> {
    const { stdout } = await run(file, ['--version'], {
        cwd: path.dirname(file),
        timeout: 15000,
        windowsHide: true,
    });
    if (stdout.trim() !== version) {
        throw new Error(`Expected DynLex ${version} at ${file}, received ${stdout.trim()}.`);
    }
}

async function installSystemPackage(asset: string): Promise<boolean> {
    try {
        switch (process.platform) {
            case 'win32':
                await run(windowsTool('msiexec.exe'), ['/i', asset, '/norestart']);
                return true;
            case 'darwin':
                await run('/usr/bin/osascript', [
                    '-e', 'on run argv',
                    '-e', 'do shell script "/usr/sbin/installer -pkg " & quoted form of item 1 of argv & " -target /" with administrator privileges',
                    '-e', 'end run', asset,
                ]);
                return true;
            case 'linux':
                await run('/usr/bin/pkexec', [
                    '--disable-internal-agent', '/usr/bin/apt-get', 'install', '--yes', asset,
                ]);
                return true;
            default:
                throw new Error(`System installation is unavailable on ${process.platform}.`);
        }
    } catch (error) {
        if (process.platform === 'win32' && hasErrorCode(error, 3010)) {
            return true;
        }
        if ((process.platform === 'win32' && hasErrorCode(error, 1602))
            || (process.platform === 'linux' && hasErrorCode(error, 126))
            || (process.platform === 'darwin' && error instanceof Error && error.message.includes('(-128)'))) {
            return false;
        }
        throw error;
    }
}

export async function installCompiler(
    scope: InstallScope,
    storagePath: string,
    version: string,
    release: CompilerRelease,
    fetchRelease: typeof fetch = fetch,
): Promise<string | undefined> {
    if (!/^\d{4}\.\d{1,2}\.\d+$/.test(version)) {
        throw new Error(`Invalid DynLex release version: ${version}.`);
    }

    const prefix = managedPrefix(storagePath, version);
    const managed = compilerInPrefix(prefix);
    const existing = scope === 'system' ? await systemCompiler() : await executable(managed);
    if (existing) {
        return existing;
    }

    const parent = scope === 'user' ? path.dirname(prefix) : tmpdir();
    await mkdir(parent, { recursive: true });
    const staging = await mkdtemp(path.join(parent, '.dynlex-install-'));
    try {
        const asset = await downloadPackage(version, scope === 'user' ? release.portable : release.system,
            staging, fetchRelease);
        if (scope === 'system') {
            if (!await installSystemPackage(asset)) {
                return undefined;
            }
            const installed = await systemCompiler();
            if (!installed) {
                throw new Error('The system installer finished without registering the DynLex executable.');
            }
            await verifyCompiler(installed, version);
            return installed;
        }

        const payload = path.join(staging, 'payload');
        await mkdir(payload);
        const tar = process.platform === 'win32' ? windowsTool('tar.exe') : '/usr/bin/tar';
        const options = ['-xzf', asset, '-C', payload, '--no-same-owner'];
        if (process.platform === 'linux') {
            // CPack TGZ wraps its install tree in a single directory.
            options.push('--strip-components=1');
        }
        await run(tar, options, { windowsHide: true });
        await verifyCompiler(compilerInPrefix(payload), version);
        try {
            await rename(payload, prefix);
        } catch (error) {
            // An independent editor window may already have published this version.
            if (!hasErrorCode(error, 'EEXIST', 'ENOTEMPTY', 'EPERM') || !await executable(managed)) {
                throw error;
            }
        }
        return managed;
    } finally {
        await rm(staging, { recursive: true, force: true });
    }
}
