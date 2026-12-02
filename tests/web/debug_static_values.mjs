import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';

const root=path.resolve(import.meta.dirname,'../..');
const directory=path.resolve(process.argv[2]??path.join(root,'src/web/ide/public/compiler'));
const factory=(await import(pathToFileURL(path.join(directory,'dynlex_web.js')))).default;
const compiler=await factory({locateFile:name=>path.join(directory,name)});
const call=(name,result=null,types=[],values=[])=>compiler.ccall(name,result,types,values);
call('dynlex_web_init');
for(const name of ['static_pure_call_values','static_aggregate_reads','debug_argument_pack_parameters','debug_generic_pointers']) {
  const source=await fs.readFile(path.join(root,'tests/required',name,'main.dl'),'utf8');
  assert.equal(call('dynlex_web_set_import_sources','number',['string'],[JSON.stringify({'main.dl':source})]),0);
  assert.equal(call('dynlex_web_set_entry_file','number',['string'],['main.dl']),0);
  assert.equal(call('dynlex_web_compile_and_emit_wasm_debugged','number'),0,
    call('dynlex_web_get_diagnostics_json','string'));
  const bytes=Buffer.from(call('dynlex_web_get_output_wasm_base64','string'),'base64');
  assert(WebAssembly.validate(bytes),name+' emitted invalid debug Wasm');
  if(name==='debug_argument_pack_parameters'||name==='debug_generic_pointers') {
    const kinds=new Set();
    const prefix=Buffer.from('{"range":');
    for(let start=bytes.indexOf(prefix),end;start>=0;start=bytes.indexOf(prefix,end+1)) {
      end=bytes.indexOf(0,start);
      const metadata=JSON.parse(bytes.subarray(start,end).toString());
      for(const variable of metadata.variables) if(variable.name===(name==='debug_generic_pointers'?'reference':'item')) {
        if(name==='debug_argument_pack_parameters') assert.equal(variable.initialized,true,'A bound parameter is initialized on entry');
        const type=metadata.types[variable.type];
        kinds.add(type.kind);
        if(type.kind==='integer') assert.equal(type.bits,32);
        if(type.kind==='pointer') {assert.equal(type.size,4);assert(!Object.hasOwn(type,'element'),'A generic pointee has no concrete object layout');}
        if(type.kind==='struct') assert.deepEqual(type.fields.map(field=>field.name),['value']);
      }
    }
    assert.deepEqual(kinds,new Set(name==='debug_generic_pointers'?['pointer']:['integer','struct']),'Debug metadata lost its finalized runtime type representation');
  }
}
console.log('Debug browser compilation preserves required static constant values.');
