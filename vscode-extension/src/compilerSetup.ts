import * as vscode from 'vscode';
import {
    compilerRelease,
    findCompiler,
    installCompiler,
    InstallScope,
    systemInstallAvailable,
} from './compilerInstall';

export function createCompilerSetup(context: vscode.ExtensionContext, logError: (message: string) => void) {
    const version: string = context.extension.packageJSON.version;
    const storagePath = context.globalStorageUri.fsPath;
    const release = compilerRelease(process.platform, process.arch);
    const scopeKey = 'compiler.installScope';
    let installation: Promise<boolean> | undefined;
    let offeredInstall = false;

    const discover = () => findCompiler({
        configuredPath: vscode.workspace.getConfiguration('dynlex').get<string>('server.path'),
        workspacePath: vscode.workspace.workspaceFolders?.[0]?.uri.fsPath,
        extensionPath: context.extensionPath,
        storagePath,
        version,
        preferredScope: context.globalState.get<InstallScope>(scopeKey),
    });

    async function selectAndInstall(): Promise<boolean> {
        if (!release) {
            void vscode.window.showWarningMessage('Set dynlex.server.path to use an installed compiler on this platform.');
            return false;
        }
        const choices: (vscode.QuickPickItem & { scope: InstallScope })[] = [{
            label: 'Install for me',
            description: 'Store DynLex in the editor’s user storage',
            scope: 'user',
        }];
        if (await systemInstallAvailable()) {
            choices.push({
                label: 'Install for all users',
                description: 'Run the system installer with administrator approval',
                scope: 'system',
            });
        }
        const selected = await vscode.window.showQuickPick(choices, {
            title: 'Install DynLex',
            placeHolder: `Choose where to install DynLex ${version}`,
        });
        if (!selected) {
            return false;
        }
        const installed = await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: `Installing DynLex ${version}…`,
        }, () => installCompiler(selected.scope, storagePath, version, release));
        if (!installed) {
            return false;
        }
        await context.globalState.update(scopeKey, selected.scope);
        return true;
    }

    function install(): Promise<boolean> {
        offeredInstall = true;
        return installation ??= selectAndInstall().catch(error => {
            logError(`DynLex installation failed: ${error}`);
            void vscode.window.showErrorMessage('DynLex installation failed. See the DynLex Language Server output.');
            return false;
        }).finally(() => {
            installation = undefined;
        });
    }

    async function resolve(): Promise<string | undefined> {
        const compiler = await discover();
        if (compiler) {
            return compiler;
        }
        const pending = installation ?? (offeredInstall ? undefined : install());
        if (pending && await pending) {
            return discover();
        }
    }

    return { install, resolve };
}
