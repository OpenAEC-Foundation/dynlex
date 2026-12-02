import assert from 'node:assert/strict';
import {collectProgramResults} from '../../src/web/compiler/program-results.js';

const filesystem={files:new Map([
  ['/picture.json',{data:new TextEncoder().encode('{"vertices":[1,2,3]}')}],
  ['/private.txt',{data:new TextEncoder().encode('not requested')}]
])};
assert.deepEqual(collectProgramResults(filesystem,[],1024),{});
assert.deepEqual(collectProgramResults(filesystem,['/picture.json'],1024),{'/picture.json':'{"vertices":[1,2,3]}'});
assert.throws(()=>collectProgramResults(filesystem,['/missing'],1024),/Missing program result/);
assert.throws(()=>collectProgramResults(filesystem,['/picture.json'],2),/result limit/);
filesystem.files.set('/invalid',{data:new Uint8Array([255])});
assert.throws(()=>collectProgramResults(filesystem,['/invalid'],1024),TypeError);
console.log('Requested text results remain separate from console output and enforce presence, encoding and size.');
