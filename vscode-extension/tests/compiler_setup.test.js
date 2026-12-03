const assert = require('node:assert/strict');
const Module = require('node:module');
const test = require('node:test');

function setupFixture({ selection = 'user', existing, systemAvailable = true } = {}) {
    const invocations = [];
    let installed = existing;
    let selectedScope;
    const installer = {
        compilerRelease: () => ({ portable: 'portable', system: 'system' }),
        findCompiler: async () => installed,
        installCompiler: async (scope, storagePath, version, release) => {
            invocations.push({ scope, storagePath, version, asset: scope === 'system' ? release.system : release.portable });
            installed = '/installed/dynlex';
            return installed;
        },
        systemInstallAvailable: async () => systemAvailable,
    };
    const prompts = [];
    const vscode = {
        ProgressLocation: { Notification: 1 },
        window: {
            showQuickPick: async choices => {
                prompts.push(choices.map(choice => choice.label));
                return choices.find(choice => choice.scope === selection);
            },
            withProgress: async (_options, task) => task(),
        },
        workspace: {
            getConfiguration: () => ({ get: () => undefined }),
            workspaceFolders: [],
        },
    };
    const originalLoad = Module._load;
    const setupModule = require.resolve('../out/compilerSetup');
    let createCompilerSetup;
    delete require.cache[setupModule];
    try {
        Module._load = function (request, ...args) {
            if (request === 'vscode') {
                return vscode;
            }
            if (request === './compilerInstall') {
                return installer;
            }
            return originalLoad.call(this, request, ...args);
        };
        ({ createCompilerSetup } = require(setupModule));
    } finally {
        Module._load = originalLoad;
    }

    const setup = createCompilerSetup({
        extension: { packageJSON: { version: '2026.50.0' } },
        extensionPath: '/extension',
        globalStorageUri: { fsPath: '/storage' },
        globalState: {
            get: () => selectedScope,
            update: async (_key, scope) => { selectedScope = scope; },
        },
    }, error => assert.fail(error));
    return { setup, prompts, invocations, selectedScope: () => selectedScope };
}

test('simultaneous language and debug startup share the prompt and system installation', async () => {
    const fixture = setupFixture({ selection: 'system' });
    const [language, debug] = await Promise.all([fixture.setup.resolve(), fixture.setup.resolve()]);
    assert.equal(language, '/installed/dynlex');
    assert.equal(debug, language);
    assert.deepEqual(fixture.prompts, [['Install for me', 'Install for all users']]);
    assert.deepEqual(fixture.invocations, [{
        scope: 'system', storagePath: '/storage', version: '2026.50.0', asset: 'system',
    }]);
    assert.equal(fixture.selectedScope(), 'system');
});

test('dismissing the prompt leaves installation available from the command', async () => {
    const fixture = setupFixture({ selection: 'dismiss', systemAvailable: false });
    assert.equal(await fixture.setup.resolve(), undefined);
    assert.equal(await fixture.setup.resolve(), undefined);
    assert.deepEqual(fixture.prompts, [['Install for me']]);
    assert.equal(await fixture.setup.install(), false);
    assert.deepEqual(fixture.prompts, [['Install for me'], ['Install for me']]);
    assert.deepEqual(fixture.invocations, []);
    assert.equal(fixture.selectedScope(), undefined);
});

test('an installed compiler can start the language server without showing the installer', async () => {
    const fixture = setupFixture({ existing: '/project/compiler' });
    assert.equal(await fixture.setup.resolve(), '/project/compiler');
    assert.deepEqual(fixture.prompts, []);
});
