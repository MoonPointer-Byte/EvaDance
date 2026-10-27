const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname,'../background.js'),'utf8');
const body = source.match(/async function initializeInstallAddress\(details\) \{[\s\S]*?\n\}/)[0];
function setup(seed={}) {
  const data=structuredClone(seed), local={history:['old'], download:'existing', queue:['resume']};
  const writes=[];
  const context={chrome:{storage:{sync:{async get(defaults){return {...defaults,...data};},async set(values){writes.push(values);Object.assign(data,values);}}}}};
  vm.createContext(context);vm.runInContext(body+'\nthis.init=initializeInstallAddress;',context);
  return {data,local,writes,init:context.init};
}
test('fresh install defaults to local frontend without changing local history',async()=>{
  const s=setup();const before=JSON.stringify(s.local);await s.init({reason:'install'});
  assert.equal(s.data.baseUrl,'http://127.0.0.1:5173');assert.equal(JSON.stringify(s.local),before);
});
test('existing saved platform survives installation and updates',async()=>{
  for(const reason of ['install','update']){const s=setup({baseUrl:'https://eva.example.test'});await s.init({reason});assert.equal(s.data.baseUrl,'https://eva.example.test');assert.equal(s.writes.length,0);}
});
test('legacy update without explicit setting keeps the original fallback',async()=>{
  const s=setup();await s.init({reason:'update'});assert.equal(s.writes.length,0);assert.equal(s.data.baseUrl,undefined);
  assert.match(source,/const DEFAULT_BASE = "http:\/\/127\.0\.0\.1:8000"/);
});
