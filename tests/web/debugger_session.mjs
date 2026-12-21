import { ProgramDebugger } from '../../src/web/compiler/debugger.js';
import createCompiler from '../../src/web/ide/public/compiler/dynlex_web.js';
import { createDebugRenderer } from '../../src/web/ide/public/compiler/runtimeDebug.js';
import { buildRuntimeImports, createRuntimeFilesystem, inspectRuntimeWasmLayout } from '../../src/web/ide/public/compiler/runtimeImports.js';
import { readCString } from '../../src/web/ide/public/compiler/runtimeFilesystem.js';

const require = (condition, message) => { if (!condition) throw new Error(message); };

const compiler = await createCompiler();
compiler.ccall('dynlex_web_init');
const render = createDebugRenderer(new Uint8Array(await (await fetch('/src/web/compiler/debug-view.wasm')).arrayBuffer()), 1048576);

async function debugProgram(entry, ...imports) {
  const sources = {};
  for (const file of [entry, ...imports]) {
    const response = await fetch(new URL('./fixtures/debugger/' + file, import.meta.url));
    require(response.ok, 'Missing fixture ' + file);
    sources[file] = await response.text();
  }
  const checked = (name, ...args) => require(compiler.ccall('dynlex_web_' + name, 'number', args.map(() => 'string'), args) === 0,
    compiler.ccall('dynlex_web_get_diagnostics_json', 'string'));
  checked('set_import_sources', JSON.stringify(sources));
  checked('set_entry_file', entry);
  checked('compile_and_emit_wasm_debugged');
  const wasm = Uint8Array.from(atob(compiler.ccall('dynlex_web_get_output_wasm_base64', 'string')), ch => ch.charCodeAt(0));
  const output = [], pauses = [], waiting = [];
  const runtime = buildRuntimeImports(output, createRuntimeFilesystem(), inspectRuntimeWasmLayout(wasm));
  const session = new ProgramDebugger(runtime.env.__linear_memory, readCString, event => {
    if (event.type === 'program-paused') {
      if (waiting.length) waiting.shift()(event); else pauses.push(event);
    }
  }, () => {}, render);
  runtime.env.dynlex_debug_enter = (name, location) => session.enter(name, location);
  runtime.env.dynlex_debug_leave = () => session.leave();
  runtime.env.dynlex_debug_location = new WebAssembly.Suspending((metadata, addresses) => session.point(metadata, addresses));
  const { instance } = await WebAssembly.instantiate(wasm, runtime);
  const running = WebAssembly.promising(instance.exports.main)();
  const pause = () => pauses.length ? Promise.resolve(pauses.shift()) : Promise.race([
    new Promise(resolve => waiting.push(resolve)), running.then(() => { throw new Error('The program finished before its next pause'); })
  ]);
  return { session, running, pause, output };
}

export async function verifyDebuggerSession() {
  const { session, running, pause, output } = await debugProgram('main.dl', 'helper.dl');
  const value = (stopped, name, frame = 0) => stopped.frames[frame].variables.find(variable => variable.name === name)?.value;
  const command = (stopped, name) => session.command({ command: name, pause: stopped.pause });
  let stopped = await pause();
  require(stopped.frames[0].range.start.line === 1, 'Debugging did not stop before the first statement');
  require(value(stopped, 'counter') === '<uninitialized>', 'The debugger read an uninitialized variable');
  command(stopped, 'over'); stopped = await pause();
  require(stopped.frames[0].range.start.line === 2 && value(stopped, 'counter') === '1', 'Step over lost a stored value');
  require(stopped.frames[0].variables.find(variable => variable.name === 'counter').type === 'a 32-bit integer',
    'The DynLex view lost the declared integer width');
  command(stopped, 'into'); stopped = await pause();
  require(stopped.frames.length === 2 && stopped.frames[0].uri.endsWith('/helper.dl'), 'Step into did not visit the imported function');
  require(stopped.frames[0].name === 'report number', 'The stack must show the authored pattern');
  require(value(stopped, 'number') === '1' && value(stopped, 'counter', 1) === '1', 'Call frame arguments or caller locals are wrong');
  command(stopped, 'over'); stopped = await pause();
  require(value(stopped, 'increased') === '2', 'The paused value did not reflect execution');
  command(stopped, 'out'); stopped = await pause();
  require(stopped.frames.length === 1 && stopped.frames[0].range.start.line === 3, 'Step out did not return to the caller');
  require(output.join('') === '2\n', 'Stepping did not produce the callee output');
  const mainUri = stopped.frames[0].uri;
  session.command({ command: 'breakpoints', breakpoints: [{ uri: mainUri, line: 4 }] });
  command(stopped, 'continue'); stopped = await pause();
  require(stopped.reason === 'breakpoint' && value(stopped, 'counter') === '9', 'Continue missed the breakpoint or retained an old value');
  // This unfiltered session also visits the imported switch implementation.
  const selectedLines = [];
  for (let step = 0; step < 8; step++) {
    command(stopped, 'over'); stopped = await pause();
    const frame = stopped.frames[0];
    if (frame.uri === mainUri) selectedLines.push(frame.range.start.line);
    else require(frame.uri.endsWith('/helper.dl') && frame.range.start.line === 6, 'Unexpected switch implementation');
  }
  require(selectedLines.join() === '5,8,9,12,15,16', 'Stepping reached the wrong switch lines: ' + selectedLines);
  command(stopped, 'continue'); await running;
  require(output.join('') === '2\n9\n' && session.frames.length === 0, 'The debug session lost output or retained call frames');
  return { output: output.join(''), frames: 2, hoverValue: '2', breakpointValue: '9' };
}

export async function verifyDebuggerAggregates() {
  const { session, running, pause } = await debugProgram('aggregates.dl');
  let stopped = await pause();
  session.command({ command: 'breakpoints', breakpoints: [{ uri: stopped.frames[0].uri, line: 18 }] });
  session.command({ command: 'continue', pause: stopped.pause });
  stopped = await pause();
  const variables = stopped.frames[0].variables;
  const variable = name => variables.find(value => value.name === name);
  require(variable('narrow').value === '-1', 'A narrow signed integer included storage padding');
  require(variable('fixed answer').value === '42', 'A data declaration lost its runtime storage');
  const fields = session.variables(variable('record').reference);
  require(variable('narrow').type === 'a 24-bit integer' && fields[0].type === 'a byte' && fields[1].type === 'a 64-bit integer',
    'The debugger lost a variable or member width');
  require(variable('record').type === 'a sample' && variable('target').type === 'a pointer to a sample',
    'The debugger lost the authored class name or pointer type');
  require(variable('items').type === 'a fixed array containing 2 items whose type is a 32-bit integer',
    'The debugger did not describe the array’s element type');
  require(fields[0].value === '7' && fields[1].value === '9007199254740993', 'Class inspection lost padding or integer precision');
  require(session.variables(variable('items').reference).map(item => item.value).join(',') === '4,5', 'Array inspection used the wrong element stride');
  const target = session.variables(variable('target').reference)[0];
  const rows = session.variables(variable('grid').reference);
  require(rows.length === 2 && rows[0].children === 3 && session.variables(rows[1].reference).map(cell => cell.value).join() === '4,5,6',
    'Rectangular matrix inspection lost the row stride');
  require(session.variables(target.reference)[1].value === '9007199254740993', 'Pointer inspection did not reach its target');
  session.command({ command: 'continue', pause: stopped.pause }); await running;
  return true;
}

export async function verifyDebuggerPureCall() {
  const { session, running, pause } = await debugProgram('pure_call.dl');
  let stopped = await pause();
  session.command({ command: 'into', pause: stopped.pause }); stopped = await pause();
  require(stopped.frames.length === 2 && stopped.frames[0].variables.find(variable => variable.name === 'number')?.value === '7',
    'Step into skipped a pure function called with a literal argument');
  session.command({ command: 'out', pause: stopped.pause }); stopped = await pause();
  require(stopped.frames[0].variables.find(variable => variable.name === 'answer')?.value === '8', 'A pure debug call changed its result');
  session.command({ command: 'continue', pause: stopped.pause }); await running;
  return true;
}

export async function verifyDebuggerLoops() {
  await verifyLoopCondition();
  await verifyNestedSteps();
  const { session, running, pause, output } = await debugProgram('loops.dl');
  let stopped = await pause();
  const uri = stopped.frames[0].uri;
  session.command({ command: 'breakpoints', breakpoints: [5, 6].map(line => ({ uri, line })) });
  const sums = [1, 3, 6, 7, 9, 12];
  for (const [index, sum] of sums.entries()) {
    session.command({ command: 'continue', pause: stopped.pause });
    stopped = await pause();
    const frame = stopped.frames[0];
    require(frame.loops.length === 2, 'Expected both enclosing loops');
    require(frame.loops[0].iteration === Math.floor(index / 3) + 1 && frame.loops[0].line === 3,
      'Counted loop lost its source line or iteration');
    require(frame.loops[1].iteration === index % 3 + 1 && frame.loops[1].line === 4,
      'Nested loop did not restart');
    const total = frame.variables.find(item => item.name === 'total');
    require(total.value === String(sum), 'Loop instrumentation changed a value');
    require(total.graph.points.map(p=>p.value).join() === sums.slice(0, index + 1).join(), 'Lost running total');
    require(total.graph.points.every(({label,detail}, position) =>
      label === `${Math.floor(position/3)+1}/${position%3+1}` &&
      detail === `Line 3 · #${Math.floor(position/3)+1}   /   Line 4 · #${position%3+1}`), 'Wrong loop context on a historical point');
    const counter = frame.variables.find(item => item.name === 'index');
    require(counter.graph.points.map(p=>p.value).join() === [1,2,3].slice(0, index % 3 + 1).join(), 'Reused previous loop counter');
  }
  session.command({ command: 'continue', pause: stopped.pause });
  stopped = await pause();
  require(stopped.frames[0].loops.length === 0, 'Iteration data escaped the loop');
  session.command({ command: 'continue', pause: stopped.pause });
  await running;
  require(output.join('') === '1\n3\n6\n7\n9\n12\n12\n', 'Debugging affected loop execution');
}

async function verifyNestedSteps() {
  const { session, running, pause } = await debugProgram('loops.dl');
  let stopped = await pause();
  for (;;) {
    session.command({ command:'over', pause:stopped.pause });
    stopped = await pause();
    const frame = stopped.frames[0];
    if (frame.range.start.line !== 4 || frame.loops[0].iteration !== 2) continue;
    const total = frame.variables.find(item => item.name === 'total');
    require(total.value === '6' && total.graph.points.map(p=>p.value).join() === '1,3,6,6', 'Step over lost the earlier total');
    require(frame.variables.find(item => item.name === 'index').graph.points.map(p=>p.value).join() === '1', 'Step over retained a previous index');
    break;
  }
  session.command({ command:'continue', pause:stopped.pause });
  await running;
}

async function verifyLoopCondition() {
  const { session, running, pause } = await debugProgram('condition.dl');
  let stopped = await pause();
  const uri = stopped.frames[0].uri;
  session.command({command:'breakpoints', breakpoints:[2,4].map(line => ({ uri,line }))});
  const iterations = [];
  for (;;) {
    session.command({ command:'continue', pause:stopped.pause });
    stopped = await pause();
    const frame = stopped.frames[0];
    if (frame.range.start.line === 4) break;
    if (!frame.loops.length) {
      require(frame.variables.find(variable => variable.name === 'remaining').value === '3',
        'The condition lost its completed iteration');
      continue;
    }
    iterations.push(frame.loops[0].iteration);
    const samples = frame.variables.find(variable => variable.name === 'remaining').graph.points.map(p=>p.value);
    require(samples.join() === [2,1,0].slice(0,iterations.length).join(), 'Lost history at the while condition');
  }
  require(iterations.join() === '1,2,3', 'A condition breakpoint lost the completed iterations: ' + iterations);
  session.command({command:'continue', pause:stopped.pause});
  await running;
}
