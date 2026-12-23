import { buildRuntimeImports, createRuntimeFilesystem, inspectRuntimeWasmLayout, runProgramEntry } from './runtimeImports.js';

// The view is user code. Validate its output before the UI reads geometry.
function checkDrawing({style, points, shapes}) {
  const ink = n => Number.isInteger(n) && n >= -1 && n <= 0xffffff;
  const position = n => Number.isFinite(n) && n >= 0 && n <= 1;
  const column = n => style === 'columns' && Number.isInteger(n) && n >= 0 && n < points.length;
  const annotations = new Set();
  function validShape(s) {
    if (typeof s.text !== 'string' || !ink(s.ink)) return false;
    if (s.kind === 'reference' || s.kind === 'connector') {
      if (annotations.has(s.kind)) return false;
      annotations.add(s.kind);
      return column(s.x) && column(s.a) && (s.kind === 'reference' ? s.x === s.a : s.x !== s.a);
    }
    return ['box','line','dot','text'].includes(s.kind) && position(s.x) && position(s.y) && position(s.b) &&
      (s.kind === 'dot' ? Number.isFinite(s.a) && s.a > 0 && s.a <= 256 : position(s.a));
  }
  if (!['line','columns','drawing'].includes(style) ||
      !Array.isArray(points) || !Array.isArray(shapes) || points.length + shapes.length > 2048 ||
      (style === 'drawing' && points.length) ||
      !points.every(p => Number.isFinite(p.value) && typeof p.label === 'string' &&
        typeof p.detail === 'string' && ink(p.ink)) ||
      !shapes.every(validShape))
    throw new Error('Invalid debug drawing');
}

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
      const { type, value, graph } = result[index];
      if (typeof type !== 'string' || typeof value !== 'string')
        throw new Error('Invalid debug display');
      checkDrawing(graph);
      const { elements, previous, number, samples, sampleLoops, ...display } = variable;
      return { ...display, type, value, graph };
    });
  };
}
