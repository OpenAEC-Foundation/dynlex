// Execution state stays in the worker which owns the suspended Wasm stack.
// Addresses are inspected only while paused; references expire on every resume.
export class ProgramDebugger {
  constructor(memory, readString, emit, flush, render, breakpoints = [], source, resumeAtEntry = false, projectView = false) {
    this.projectView = projectView;
    this.resumeAtEntry = resumeAtEntry;
    this.render = render;
    this.source = source;
    this.memory = memory; this.emit = emit; this.flush = flush;
    this.readString = readString;
    this.frames = []; this.metadata = new Map(); this.references = new Map();
    this.nextReference = 1; this.pause = 0; this.resume = undefined;
    this.stepping = { kind: 'into', depth: 0 }; this.lastYield = performance.now();
    this.setBreakpoints(breakpoints);
  }
  setBreakpoints(points) {
    this.breakpoints = new Map();
    for (const { uri, line } of points) {
      if (typeof uri !== 'string' || !Number.isSafeInteger(line) || line < 0)
        throw new Error('Invalid debugger breakpoint');
      if (!this.breakpoints.has(uri)) this.breakpoints.set(uri, new Set());
      this.breakpoints.get(uri).add(line);
    }
  }
  readMetadata(pointer) {
    if (!this.metadata.has(pointer)) this.metadata.set(pointer, JSON.parse(this.readString(this.memory, pointer)));
    return this.metadata.get(pointer);
  }
  enter(name, location) {
    this.frames.push({ name: this.readString(this.memory, name),
      history: new Map(), previous: new Map(), point: { metadata: { ...this.readMetadata(location), variables: [], loops: [] }, addresses: 0 } });
  }
  leave() {
    if (!this.frames.length) throw new Error('Debugger call stack underflow');
    this.frames.pop();
  }
  point(metadata, addresses) {
    if (!this.frames.length) throw new Error('Debug location arrived outside a frame');
    this.frames.at(-1).point = { metadata: this.readMetadata(metadata), addresses };
    // Yield to control messages even in an infinite, non-printing loop.
    if (performance.now() - this.lastYield >= 8) {
      return new Promise(resolve => setTimeout(resolve, 0)).then(() => {
        this.lastYield = performance.now(); return this.stopAtPoint();
      });
    }
    return this.stopAtPoint();
  }
  stopAtPoint() {
    const frame = this.frames.at(-1), { uri, range } = frame.point.metadata;
    if (this.source && this.source !== uri) return;
    const breakpoint = this.breakpoints.get(uri)?.has(range.start.line);
    const step = this.stepping;
    const reached = step && (step.kind === 'into' || (step.kind === 'over'
      ? this.frames.length <= step.depth : this.frames.length < step.depth));
    if (!breakpoint && !reached) return;
    this.flush(); this.pause++; this.references.clear();
    return new Promise(resolve => {
      this.resume = resolve;
      this.emit({ type: 'program-paused', pause: this.pause,
        reason: breakpoint ? 'breakpoint' : 'step', frames: this.resumeAtEntry && this.pause === 1 ? [] : this.snapshot() });
    });
  }
  view(address, size) {
    if (!Number.isSafeInteger(address) || address < 0 || address + size > this.memory.buffer.byteLength)
      throw new Error('Debugger inspection is outside program memory');
    return new DataView(this.memory.buffer, address, size);
  }
  integer(address, size) {
    const view = this.view(address, size);
    let value = 0n;
    for (let index = size - 1; index >= 0; index--) value = value * 256n + BigInt(view.getUint8(index));
    return value;
  }
  describe(name, typeIndex, address, types, initialized = true) {
    const type = types[typeIndex];
    const variable = { name, type: typeIndex, initialized, value: '', samples: [], sampleLoops: [], reference: 0, children: 0 };
    if (!initialized) return variable;
    switch (type.kind) {
      case 'integer': {
        const raw = this.integer(address, type.size);
        variable.value = (type.signed ? BigInt.asIntN(type.bits, raw) : BigInt.asUintN(type.bits, raw)).toString();
        break;
      }
      case 'boolean': variable.value = this.integer(address, type.size).toString(); break;
      case 'float': {
        const view = this.view(address, type.size);
        if (type.size !== 4 && type.size !== 8) throw new Error('Invalid debugger floating-point layout');
        variable.value = String(type.size === 4 ? view.getFloat32(0, true) : view.getFloat64(0, true));
        break;
      }
      case 'function': variable.value = '0x' + this.integer(address, type.size).toString(16); break;
      case 'pointer': {
        const target = Number(this.integer(address, type.size));
        variable.value = '0x' + target.toString(16);
        variable.children = target !== 0 && Object.hasOwn(type, 'element') ? 1 : 0;
        break;
      }
      case 'vector': case 'matrix': case 'array': variable.children = type.count; break;
      case 'struct': variable.children = type.fields.length; break;
      default: throw new Error(`Invalid debugger type kind: ${type.kind}`);
    }
    if (variable.children) {
      variable.reference = this.nextReference++;
      this.references.set(variable.reference, { type, address, types });
    }
    return variable;
  }
  sample(frame, loops, variables) {
    if (!loops.length) {
      frame.history.clear();
      return;
    }
    const root = loops[0];
    if (frame.root && (root.uri !== frame.root.uri || root.line !== frame.root.line || root.iteration < frame.root.iteration))
      frame.history.clear();
    frame.root = root;
    // The full path identifies a point. Only loops enclosing a declaration
    // determine whether the variable has been created again.
    const path = [''];
    for (const loop of loops) path.push(path.at(-1) + JSON.stringify(loop));
    const iteration = path.at(-1);
    const context = loops.map(({line, iteration}) => ({line, iteration}));
    for (const variable of variables) {
      if (!variable.initialized) continue;
      const kind = frame.point.metadata.types[variable.type].kind;
      if (kind !== 'integer' && kind !== 'float') continue;
      const value = Number(variable.value);
      if (!Number.isFinite(value) || (kind === 'integer' && !Number.isSafeInteger(value))) continue;
      const key = JSON.stringify([variable.uri, variable.range.start, variable.name]);
      const scope = path[variable.loopDepth];
      let series = frame.history.get(key);
      if (!series || series.scope !== scope) series = { scope, samples: [] };
      if (series.iteration === iteration) series.samples.pop();
      series.samples.push({value, context});
      if (series.samples.length > 16) series.samples.shift();
      series.iteration = iteration;
      frame.history.set(key, series);
      variable.samples = series.samples.map(sample => sample.value);
      variable.sampleLoops = series.samples.map(sample => sample.context);
    }
  }
  // Only a project view needs copies of array contents. Never dereference a
  // program pointer here. Keep one previous pause per live declaration.
  capture(frame, variables, types, loops) {
    const current = new Map();
    let remaining = 1024;
    for (const variable of variables) {
      if (!variable.initialized) continue;
      const type = types[variable.type];
      const key = JSON.stringify([variable.uri, variable.range, variable.name, loops.slice(0, variable.loopDepth)]);
      const snapshot = {value:variable.value};
      if (type.kind === 'integer' || type.kind === 'float') {
        const n = Number(variable.value);
        if (type.kind === 'integer' ? Number.isSafeInteger(n) : Number.isFinite(n)) snapshot.number = n;
      }
      if ((type.kind === 'array' || type.kind === 'vector') && variable.children) {
        const element = types[type.element];
        if ((element.kind === 'integer' || element.kind === 'float') && type.count <= Math.min(256, remaining)) {
          const {address} = this.references.get(variable.reference);
          const elements = Array.from({length:type.count}, (_, i) =>
            Number(this.describe('', type.element, address + i * type.stride, types).value));
          remaining -= type.count;
          if (elements.every(element.kind === 'integer' ? Number.isSafeInteger : Number.isFinite))
            snapshot.elements = elements;
        }
      }
      Object.assign(variable, snapshot);
      if (frame.previous.has(key)) variable.previous = frame.previous.get(key);
      current.set(key, snapshot);
    }
    frame.previous = current;
  }
  snapshot() {
    return this.frames.toReversed().filter(frame => !this.source || frame.point.metadata.uri === this.source).map(frame => {
      if (!frame.point) throw new Error('A paused call frame has no source location');
      const { metadata, addresses } = frame.point;
      const loops = metadata.loops.map(({ uri, range }, index) => {
        const address = this.view(addresses + 4 * (metadata.variables.length + index), 4).getUint32(0, true);
        return { uri, line: range.start.line + 1, iteration: Number(this.integer(address, 8)) };
      }).filter(loop => loop.iteration > 0);
      const variables = metadata.variables.map((variable, index) => ({
          ...this.describe(variable.name, variable.type, this.view(addresses + index * 4, 4).getUint32(0, true),
            metadata.types, variable.initialized), uri: variable.uri, range: variable.range, loopDepth: variable.loopDepth
        })).filter(variable => !this.source || variable.uri === this.source);
      this.sample(frame, loops, variables);
      if (this.projectView) this.capture(frame, variables, metadata.types, loops);
      return { name: frame.name, uri: metadata.uri, range: metadata.range, loops,
        variables: this.render(metadata.types, variables) };
    });
  }
  variables(reference, start = 0, count = 100) {
    if (!this.resume || !this.references.has(reference)) throw new Error('Debugger reference is no longer paused');
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(count) || start < 0 || count < 1 || count > 1000)
      throw new Error('Invalid debugger variable page');
    const { type, address, types } = this.references.get(reference);
    if (type.kind === 'pointer') {
      const target = Number(this.integer(address, type.size));
      return start === 0 ? this.render(types, [this.describe('*', type.element, target, types)]) : [];
    }
    const length = type.kind === 'struct' ? type.fields.length : type.count;
    const result = [];
    for (let index = start; index < Math.min(start + count, length); index++) {
      const field = type.kind === 'struct' ? type.fields[index] : {
        name: `[${index}]`, type: type.element, offset: index * type.stride
      };
      result.push(this.describe(field.name, field.type, address + field.offset, types));
    }
    return this.render(types, result);
  }
  command(payload) {
    if (payload.command === 'breakpoints') { this.setBreakpoints(payload.breakpoints); return null; }
    if (payload.command === 'pause') {
      this.stepping = { kind: 'into', depth: this.frames.length }; return null;
    }
    if (!this.resume || payload.pause !== this.pause) throw new Error('Debugger command belongs to an obsolete pause');
    if (payload.command === 'variables') return this.variables(payload.reference, payload.start, payload.count);
    if (!['into', 'over', 'out', 'continue'].includes(payload.command)) throw new Error('Unknown debugger command');
    this.stepping = payload.command === 'continue' ? undefined : { kind: payload.command, depth: this.frames.length };
    const resume = this.resume; this.resume = undefined; this.references.clear();
    this.emit({ type: 'program-resumed', pause: this.pause });
    resume(); return null;
  }
}
