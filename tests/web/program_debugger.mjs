import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createDebugRenderer } from '../../src/web/ide/public/compiler/runtimeDebug.js';
import { ProgramDebugger } from '../../src/web/compiler/debugger.js';
import { readCString } from '../../src/web/ide/public/compiler/runtimeFilesystem.js';

const memory = new WebAssembly.Memory({ initial: 1 });
let cursor = 64;
const text = value => {
  const data = new TextEncoder().encode(value + '\0'), pointer = cursor;
  new Uint8Array(memory.buffer, cursor, data.length).set(data); cursor += data.length;
  return pointer;
};
const name = text('main'), helper = text('helper');
const bytes = await readFile(new URL('../../src/web/compiler/debug-view.wasm', import.meta.url));
const render = createDebugRenderer(bytes, 1048576);
assert.throws(() => createDebugRenderer(bytes, 1)([{kind:'boolean'}],
  [{name:'flag',type:0,initialized:true,value:'0',samples:[],sampleLoops:[]}]), /output limit/);
const examples = [
  [{kind:'integer',bits:32,signed:true}, '3', '3', 'a 32-bit integer'],
  [{kind:'boolean'}, '1', 'true', 'a boolean'],
  [{kind:'boolean'}, '0', 'false', 'a boolean'],
  [{kind:'pointer',element:0}, '0x0', 'null', 'a pointer to a 32-bit integer'],
  [{kind:'struct',pattern:'[an|] order {id}',fields:[{name:'price'}]}, '', '{price}', 'an order …'],
  [{kind:'float',bits:64}, '1.5', '1.5', 'a 64-bit floating-point number'],
  [{kind:'function',parameters:[0,1],result:5}, '0x9', '0x9', 'a callback receiving (a 32-bit integer, a boolean) returning a 64-bit floating-point number'],
  [{kind:'integer',bits:8,signed:false}, '245', '245', 'an 8-bit unsigned integer'],
  [{kind:'pointer'}, '', '<uninitialized>', 'a pointer']
];
const displays = render(examples.map(([layout]) => layout), examples.map(([, value], type) =>
  ({ name:'item', type, initialized:type !== 8, value, samples:[],sampleLoops:[] })));
assert.deepEqual(displays.map(({value,type}) => [value,type]), examples.map(entry => entry.slice(2)));
const types = [{ kind: 'integer', size: 8, bits: 64, signed: true },
  { kind: 'array', size: 16, count: 2, stride: 8, element: 0 }];
const metadata = line => text(JSON.stringify({ uri: 'file:///workspace/main.dl',
  range: { start: { line, character: 0 }, end: { line, character: 5 } },
  types, loops: [], variables: [{ name: 'counter', type: 0, initialized: true, loopDepth:0,
    uri: 'file:///workspace/main.dl', range: { start: { line: 0, character: 4 }, end: { line: 0, character: 11 } } },
  { name: 'values', type: 1, initialized: true, loopDepth:0, uri: 'file:///workspace/helper.dl' }] }));
const points = [0, 1, 2, 3].map(metadata);
const view = new DataView(memory.buffer), addresses = 16384, values = 16400;
view.setUint32(addresses, values, true); view.setUint32(addresses + 4, values, true);
view.setBigInt64(values, -9007199254740993n, true); view.setBigInt64(values + 8, 42n, true);
const events = [];
let flushed = 0;
const debuggerSession = new ProgramDebugger(memory, readCString, event => events.push(event), () => flushed++, render);
// This unit test inspects events synchronously. Browser tests exercise the worker yield.
debuggerSession.lastYield = Infinity;
debuggerSession.enter(name, points[0]);
let paused = debuggerSession.point(points[0], addresses);
assert.equal(events.at(-1).type, 'program-paused');
assert.equal(events.at(-1).frames[0].variables[0].value, '-9007199254740993');
const reference = events.at(-1).frames[0].variables[1].reference;
assert.equal(events.at(-1).frames[0].variables[1].type, 'a fixed array containing 2 items whose type is a 64-bit integer');
assert.equal(events.at(-1).frames[0].variables[1].value, '[…]');
assert.deepEqual(debuggerSession.command({ command: 'variables', pause: 1, reference }).map(variable => variable.value),
  ['-9007199254740993', '42']);
debuggerSession.command({ command: 'over', pause: 1 }); await paused;
assert.throws(() => debuggerSession.variables(reference), /no longer paused/);
debuggerSession.enter(helper, points[1]);
assert.equal(debuggerSession.point(points[1], addresses), undefined, 'Step over entered a callee');
debuggerSession.leave();
paused = debuggerSession.point(points[2], addresses);
assert.equal(events.at(-1).pause, 2);
assert.throws(() => debuggerSession.command({ command: 'continue', pause: 1 }), /obsolete pause/);
debuggerSession.command({ command: 'into', pause: 2 }); await paused;
debuggerSession.enter(helper, points[1]);
paused = debuggerSession.point(points[1], addresses);
assert.deepEqual(events.at(-1).frames.map(frame => frame.name), ['helper', 'main']);
debuggerSession.command({ command: 'out', pause: 3 }); await paused;
assert.equal(debuggerSession.point(points[2], addresses), undefined, 'Step out stopped inside its callee');
debuggerSession.leave();
paused = debuggerSession.point(points[3], addresses);
debuggerSession.command({ command: 'continue', pause: 4 }); await paused;
debuggerSession.command({ command: 'breakpoints', breakpoints: [{ uri: 'file:///workspace/main.dl', line: 1 }] });
paused = debuggerSession.point(points[1], addresses);
assert.equal(events.at(-1).reason, 'breakpoint');
debuggerSession.command({ command: 'continue', pause: 5 }); await paused;
debuggerSession.command({ command: 'pause' });
paused = debuggerSession.point(points[2], addresses);
debuggerSession.command({ command: 'continue', pause: 6 }); await paused;
debuggerSession.leave();
assert.equal(flushed, 6, 'Output was not flushed before each pause');
const automatic = new ProgramDebugger(memory, readCString, event => events.push(event), () => {},
  () => assert.fail('Run evaluated a hidden snapshot'), [], undefined, true);
automatic.enter(name, points[0]);
const entryPause = automatic.point(points[0], addresses);
assert.deepEqual(events.at(-1).frames, []);
automatic.command({command:'continue',pause:1});
await entryPause;
automatic.leave();
view.setUint32(values, 0x12ffffff, true);
const narrowTypes = [{ kind: 'integer', size: 4, bits: 24, signed: true },
  { kind: 'integer', size: 4, bits: 24, signed: false }];
assert.equal(debuggerSession.describe('signed', 0, values, narrowTypes).value, '-1');
assert.equal(debuggerSession.describe('unsigned', 1, values, narrowTypes).value, '16777215');
const frame = { history:new Map(), point:{metadata:{types}} };
const input = [];
const visual = new ProgramDebugger(memory, readCString, () => {}, () => {},
  (_,vars) => { input.push(vars); return vars; }, [], undefined, false, true);
visual.enter(name, points[0]);
view.setBigInt64(values, 3n, true);
visual.frames[0].point = { metadata:visual.readMetadata(points[0]), addresses };
visual.snapshot();
view.setBigInt64(values, 42n, true);
view.setBigInt64(values + 8, 3n, true);
visual.snapshot();
assert.deepEqual(input[0][1].elements,[3,42]);
assert.deepEqual(input[1][1].previous.elements,[3,42]);
assert.deepEqual(input[1][1].elements,[42,3]);
assert.equal(input[1][0].number,42);
assert.equal(input[1][0].previous.number,3);
assert.equal(input[1][1].previous.previous,undefined);
const oversized = { name:'big', initialized:true, type:1, children:257, reference:1, value:'',loopDepth:0 };
visual.capture(visual.frames[0], [oversized], [types[0],{...types[1],count:257}], []);
assert(!Object.hasOwn(oversized,'elements'),'Oversized arrays must stay paged');
assert(!Object.hasOwn(events[0].frames[0].variables[1],'elements'),'Default views copied the array');
assert(!Object.hasOwn(events[0].frames[0].variables[0],'samples'),'The raw history leaked out of the renderer');
visual.leave();
const [historyGraph]=render(types,[{name:'score',type:0,initialized:true,value:'3',samples:[3],
  sampleLoops:[[{line:3,iteration:2},{line:4,iteration:1}]]}]);
assert.deepEqual(historyGraph.graph.points,[{label:'2/1',detail:'Line 3 · #2   /   Line 4 · #1',value:3,ink:-1}]);
let samples;
const sample = (iteration, value) => {
  const variable = { name:'x', uri:'main.dl', range:{start:{line:2}}, type:0, initialized:true, value, samples:[],sampleLoops:[], loopDepth:0 };
  debuggerSession.sample(frame, [{uri:'main.dl',line:3,iteration}], [variable]);
  samples = variable;
  return variable.samples;
};
for (let index = 1; index <= 20; index++) sample(index, String(index));
assert.deepEqual(sample(20, '25'), [...Array.from({ length:15 }, (_, index) => index + 5),25]);
assert.deepEqual(samples.sampleLoops.map(([loop]) => loop.iteration), Array.from({length:16}, (_,index) => index + 5));
assert.equal(samples.sampleLoops.at(-1)[0].line,3);
assert.deepEqual(sample(29, '-9').slice(-2), [25,-9]);
assert.deepEqual(samples.sampleLoops.slice(-2).map(([loop]) => loop.iteration), [20,29]);
assert.deepEqual(sample(21, '9007199254740993'), [], 'Rounded integer in plot');
assert.deepEqual(sample(1, '1'), [1]);
const nested = (outer, inner, value) => {
  const loops = [{uri:'main.dl',line:3,iteration:outer}];
  if (inner) loops.push({uri:'main.dl',line:5,iteration:inner});
  const variables = [0,1].map(loopDepth => ({
    name:'score',uri:'main.dl',range:{start:{line:loopDepth ? 3 : 1}},type:0,initialized:true,value,samples:[],sampleLoops:[],loopDepth
  }));
  debuggerSession.sample(frame, loops, variables);
  return variables.map(variable => variable.samples);
};
assert.deepEqual(nested(1,1,'1'), [[1],[1]]);
assert.deepEqual(nested(1,2,'3'), [[1,3],[1,3]]);
assert.deepEqual(nested(2,1,'3'), [[1,3,3],[3]]);
assert.deepEqual(nested(2,1,'4'), [[1,3,4],[4]]);
assert.deepEqual(nested(2,2,'6'), [[1,3,4,6],[4,6]]);
assert.deepEqual(nested(3,0,'7')[0], [1,3,4,6,7]);
assert.deepEqual(nested(3,1,'8'), [[1,3,4,6,7,8],[7,8]]);
console.log('Runtime debugger: exact values, child inspection, call stacks, step modes, breakpoints and stale-pause rejection passed.');

// An embedded editor only exposes its own source. A helper may run before
// the first visible instruction, or between two steps in the lesson.
const source = 'file:///workspace/main.dl';
const other = text(JSON.stringify({uri:'file:///workspace/helper.dl',range:{start:{line:4}},variables:[],loops:[]}));
const steps = [];
const embedded = new ProgramDebugger(memory,readCString,event=>steps.push(event),()=>{},render,[],source);
embedded.lastYield = Infinity;
embedded.enter(name, other);
await embedded.point(other, addresses);
assert.equal(steps.length,0);
const first = embedded.point(points[0],addresses);
assert.equal(steps.at(-1).frames[0].range.start.line,0);
assert.deepEqual(steps.at(-1).frames[0].variables.map(variable => variable.name), ['counter']);
embedded.command({command:'into',pause:1});
await first;
embedded.enter(helper,other);
await embedded.point(other,addresses);
embedded.leave();
const second = embedded.point(points[1],addresses);
assert.equal(steps.at(-1).frames[0].range.start.line,1);
embedded.command({command:'continue',pause:2});
await second;
