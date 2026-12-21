import { buildRuntimeImports, createRuntimeFilesystem, inspectRuntimeWasmLayout, runProgramEntry } from './runtimeImports.js';

// Compile once per session. Each batch sees only its snapshot and has a fresh heap.
export function createDebugRenderer(bytes, outputLimit) {
  const module = new WebAssembly.Module(bytes), layout = inspectRuntimeWasmLayout(bytes);
  return (types, variables) => {
    if (!variables.length) return [];
    const filesystem = createRuntimeFilesystem();
    let text = '';
    const output = { push(chunk) {
      if (text.length + chunk.length > outputLimit) throw new Error('Debug view exceeded the output limit');
      text += chunk;
    } };
    const data = new TextEncoder().encode(JSON.stringify({ types, variables }));
    filesystem.files.set('/input.json', { data, modificationTime: filesystem.lastTimestamp });
    const imports = buildRuntimeImports(output, filesystem, layout);
    const instance = new WebAssembly.Instance(module, imports);
    if (runProgramEntry(instance.exports.main) !== 0) throw new Error('Debug view failed');
    const result = JSON.parse(text);
    if (!Array.isArray(result) || result.length !== variables.length)
      throw new Error('Expected one display per debug value');
    return variables.map((variable, index) => {
      const { type, value, plot } = result[index];
      if (typeof type !== 'string' || typeof value !== 'string' || typeof plot !== 'boolean')
        throw new Error('Invalid debug display');
      return { ...variable, type, value, samples: plot ? variable.samples : [], sampleLoops: plot ? variable.sampleLoops : [] };
    });
  };
}
