// Explicit text artifacts are separate from a program's ordinary console stream.
export function collectProgramResults(filesystem,names,limit) {
  const result={};
  let length=0;
  for(const name of names) {
    const file=filesystem.files.get(name);
    if(!file) throw new Error('Missing program result: '+name);
    length+=file.data.byteLength;
    if(length>limit) throw new Error('The program exceeded its result limit');
    result[name]=new TextDecoder('utf-8',{fatal:true}).decode(file.data);
  }
  return result;
}
