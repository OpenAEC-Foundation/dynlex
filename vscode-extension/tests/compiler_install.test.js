const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const {
    compilerRelease,
    findCompiler,
    installCompiler,
} = require('../out/compilerInstall');

const version = '2026.50.0';
const releaseUrl = `https://github.com/OpenAEC-Foundation/dynlex/releases/download/v${version}`;
const manifest = 'schema 1\nrepository OpenAEC-Foundation/dynlex\n'
    + 'asset linux-x64-tar linux x64 tar.gz dynlex-linux-x64.tar.gz\n';
const digest = data => createHash('sha256').update(data).digest('hex');

async function temporaryDirectory(t) {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), 'dynlex extension test '));
    t.after(() => fs.rm(root, { recursive: true, force: true }));
    return root;
}

function compilerFixture(download, { checksum = digest(download), manifestText = manifest } = {}) {
    const fetched = [];
    async function fetchRelease(url) {
        assert.ok(url.startsWith(`${releaseUrl}/`), url);
        const name = url.slice(releaseUrl.length + 1);
        fetched.push(name);
        switch (name) {
            case 'SHA256SUMS':
                return new Response(`${checksum}  dynlex-linux-x64.tar.gz\n`
                    + `${digest(manifestText)}  release-manifest.txt\n`);
            case 'release-manifest.txt':
                return new Response(manifestText);
            case 'dynlex-linux-x64.tar.gz':
                return new Response(download);
            default:
                return new Response(null, { status: 404 });
        }
    }
    return { fetchRelease, fetched };
}

test('selects release assets for both scopes and supported native architectures', () => {
    assert.deepEqual(compilerRelease('win32', 'arm64'), {
        portable: 'windows-arm64-tar',
        system: 'windows-arm64-msi',
    });
    assert.deepEqual(compilerRelease('darwin', 'x64'), {
        portable: 'macos-universal-tar',
        system: 'macos-universal-pkg',
    });
    assert.deepEqual(compilerRelease('linux', 'arm64'), {
        portable: 'linux-arm64-tar',
        system: 'linux-arm64-deb',
    });
    assert.equal(compilerRelease('win32', 'ia32'), undefined);
    assert.equal(compilerRelease('freebsd', 'x64'), undefined);
});

test('configured paths override compiler discovery even when the file is missing', async t => {
    const root = await temporaryDirectory(t);
    const workspacePath = path.join(root, 'workspace');
    const config = {
        workspacePath,
        extensionPath: path.join(root, 'extension'),
        storagePath: root,
        version,
    };
    assert.equal(await findCompiler({ ...config, configuredPath: 'build/dynlex.exe' }),
        path.join(workspacePath, 'build', 'dynlex.exe'));
    const absolute = path.join(root, 'a pinned compiler');
    assert.equal(await findCompiler({ ...config, configuredPath: absolute }), absolute);
});

test('Windows development installs resolve the executable with its suffix', {
    skip: process.platform !== 'win32',
}, async t => {
    const root = await temporaryDirectory(t);
    const extensionPath = path.join(root, 'vscode-extension');
    const build = path.join(root, 'build');
    await fs.mkdir(build);
    const compiler = path.join(build, 'dynlex.exe');
    await fs.writeFile(compiler, '');
    assert.equal(await findCompiler({ extensionPath, storagePath: root, version }), compiler);
});

test('a verified portable install publishes a complete relocatable compiler and is reused', {
    skip: process.platform !== 'linux',
}, async t => {
    const root = await temporaryDirectory(t);
    const payload = path.join(root, 'source', 'dynlex-linux-x64');
    await fs.mkdir(path.join(payload, 'bin'), { recursive: true });
    await fs.mkdir(path.join(payload, 'share'), { recursive: true });
    await fs.writeFile(path.join(payload, 'bin', 'dynlex'), `#!/bin/sh\nprintf '%s\\n' '${version}'\n`, { mode: 0o755 });
    await fs.writeFile(path.join(payload, 'share', 'syntax.dl'), 'fixture');
    const archive = path.join(root, 'compiler.tar.gz');
    execFileSync('/usr/bin/tar', ['-czf', archive, '-C', path.dirname(payload), path.basename(payload)]);
    const fixture = compilerFixture(await fs.readFile(archive));
    const storage = path.join(root, 'managed install');
    const install = () => installCompiler('user', storage, version, compilerRelease('linux', 'x64'), fixture.fetchRelease);

    // Independent windows can extract the same version concurrently.
    const [compiler, concurrent] = await Promise.all([install(), install()]);
    assert.equal(concurrent, compiler);
    assert.equal(compiler, path.join(storage, 'compiler', version, 'bin', 'dynlex'));
    assert.equal(await fs.readFile(path.join(path.dirname(compiler), '..', 'share', 'syntax.dl'), 'utf8'), 'fixture');
    assert.equal(await findCompiler({
        storagePath: storage, version, extensionPath: path.join(root, 'extension'), preferredScope: 'user',
    }), compiler);
    assert.deepEqual(await fs.readdir(path.join(storage, 'compiler')), [version]);
    const fetches = fixture.fetched.length;
    assert.equal(await install(), compiler);
    assert.equal(fixture.fetched.length, fetches);
});

test('an incorrect package checksum leaves no install and no partial download', {
    skip: process.platform !== 'linux',
}, async t => {
    const root = await temporaryDirectory(t);
    const fixture = compilerFixture('corrupt archive', { checksum: digest('original archive') });
    await assert.rejects(installCompiler('user', root, version,
        compilerRelease('linux', 'x64'), fixture.fetchRelease), /checksum/i);
    assert.deepEqual(await fs.readdir(path.join(root, 'compiler')), []);
});

test('release metadata cannot select a package outside the download directory', {
    skip: process.platform !== 'linux',
}, async t => {
    const root = await temporaryDirectory(t);
    const fixture = compilerFixture('archive', {
        manifestText: manifest.replace('dynlex-linux-x64.tar.gz', '../unexpected.tar.gz'),
    });
    await assert.rejects(installCompiler('user', root, version,
        compilerRelease('linux', 'x64'), fixture.fetchRelease), /release manifest/i);
    assert.ok(!fixture.fetched.includes('dynlex-linux-x64.tar.gz'));
    assert.deepEqual(await fs.readdir(path.join(root, 'compiler')), []);
});
