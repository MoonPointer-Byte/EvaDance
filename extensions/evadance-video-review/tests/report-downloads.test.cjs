const { test } = require("node:test");
const assert = require("node:assert/strict");
const zlib = require("node:zlib");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const D = require("../report-downloads.js");
const B = require("../report-body.js");
const C = require("../review-cache.js");
const Catalog = require("../catalog-import.js");
const BASE = "http://127.0.0.1:5173", REMOTE = "http://172.16.42.102:5173";
const desc = (job="job1",idx=0,base=BASE) => ({base,job_id:job,idx});
const settle = async () => { for(let i=0;i<20;i++) await new Promise(r=>setImmediate(r)); };
function memory(seed={}) {
  const data=structuredClone(seed);
  return {data,async get(defaults){return {...structuredClone(defaults),...structuredClone(data)};},async set(value){Object.assign(data,structuredClone(value));}};
}
// A complete, minimal XLSX package; test both STORED and DEFLATE ZIP entries.
function xlsx(compressed=true) {
  const files={
    "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
    "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    "xl/workbook.xml": '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="质检结果" sheetId="1" r:id="rId1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
    "xl/worksheets/sheet1.xml": '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>质检报告</t></is></c></row></sheetData></worksheet>',
  };
  const locals=[],central=[];let offset=0;
  for(const [name,text] of Object.entries(files)) {
    const n=Buffer.from(name),raw=Buffer.from(text),packed=compressed?zlib.deflateRawSync(raw):raw;
    const l=Buffer.alloc(30);l.writeUInt32LE(0x04034b50);l.writeUInt16LE(compressed?8:0,8);l.writeUInt32LE(B.crc32(raw),14);l.writeUInt32LE(packed.length,18);l.writeUInt32LE(raw.length,22);l.writeUInt16LE(n.length,26);
    locals.push(l,n,packed);
    const c=Buffer.alloc(46);c.writeUInt32LE(0x02014b50);c.writeUInt16LE(compressed?8:0,10);c.writeUInt32LE(B.crc32(raw),16);c.writeUInt32LE(packed.length,20);c.writeUInt32LE(raw.length,24);c.writeUInt16LE(n.length,28);c.writeUInt32LE(offset,42);
    central.push(c,n);offset+=l.length+n.length+packed.length;
  }
  const directory=Buffer.concat(central),end=Buffer.alloc(22);end.writeUInt32LE(0x06054b50);end.writeUInt16LE(5,8);end.writeUInt16LE(5,10);end.writeUInt32LE(directory.length,12);end.writeUInt32LE(offset,16);
  return Buffer.concat([...locals,directory,end]);
}
function harness(seed={}) {
  const storage=memory(seed),browserItems=new Map(),calls=[],released=[],prepared=[];let id=0;
  const downloads={async download(options){calls.push(options);const current=++id;browserItems.set(current,{id:current,state:"in_progress",exists:true,filename:"/Users/test/Downloads/"+options.filename});return current;},async search({id}){return browserItems.has(id)?[{...browserItems.get(id)}]:[];},show(id){calls.push({show:id});}};
  const transport={async prepare(token,url){prepared.push({token,url});return {url:"blob:chrome-extension://test/"+token,size:2048};},async release(token){released.push(token);}};
  const manager=D.createManager(storage,downloads,transport);
  return {storage,downloads,transport,manager,browserItems,calls,released,prepared,
    async complete(record){await manager.pump();const r=await manager.status(record.attempt);browserItems.get(r.downloadId).state="complete";await manager.changed({id:r.downloadId,state:{current:"complete"}});return manager.status(record.attempt);}};
}
test("authenticated local and remote fetch preserve login, never put credentials in URL",async()=>{
  for(const base of [BASE,REMOTE]) {
    let observed;
    const blob=await B.fetchReport(base+"/api/tools/video-review/jobs/job/report?idx=0",async(url,init)=>{observed={url,init};return new Response(xlsx(),{headers:{"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}});});
    assert.equal(observed.init.credentials,"include");assert.equal(observed.init.redirect,"error");
    assert.doesNotMatch(observed.url,/token|cookie|authorization/i);assert.equal(blob.size,xlsx().length);
  }
});
test("valid XLSX: compressed and uncompressed packages pass CRC and required part checks",async()=>{
  assert.equal(await B.validateXlsx(xlsx()),true);assert.equal(await B.validateXlsx(xlsx(false)),true);
});
test("empty, truncated, HTML, corrupt CRC and non-Excel ZIP cannot be saved",async()=>{
  for(const bytes of [new Uint8Array(),Buffer.from("<html>login</html>"),xlsx().subarray(0,400)]) await assert.rejects(B.validateXlsx(bytes));
  const corrupt=xlsx(false);corrupt[60]^=1;await assert.rejects(B.validateXlsx(corrupt));
  const missing=xlsx(false);const index=missing.indexOf("xl/workbook.xml",missing.readUInt32LE(missing.length-6));missing[index]=120+1;await assert.rejects(B.validateXlsx(missing));
});
test("expired login, missing server original and network interruption are explicit errors",async()=>{
  for(const [status,pattern] of [[401,/登录/],[403,/权限/],[404,/原件不存在/],[410,/原件不存在/],[503,/HTTP 503/]]) await assert.rejects(B.fetchReport(BASE,async()=>new Response("failure",{status})),pattern);
  await assert.rejects(B.fetchReport(BASE,async()=>new Response("login",{headers:{"content-type":"text/html"}})),/登录页/);
  await assert.rejects(B.fetchReport(BASE,async()=>{throw new TypeError("failed to fetch");}),/网络连接失败/);
});
test("transfer limits and timeout prevent empty/corrupt download creation",async()=>{
  await assert.rejects(B.fetchReport(BASE,async()=>new Response("x",{headers:{"content-length":String(B.MAX_BYTES+1)}})),/25 MB/);
  const error=new Error("aborted");error.name="AbortError";
  await assert.rejects(B.fetchReport(BASE,async()=>{throw error;}),/超时/);
});
test("local and remote descriptors use configured host; no backend disk path is used",async()=>{
  for(const base of [BASE,REMOTE,"https://eva.example/custom"]) {
    const h=harness(),r=await h.manager.enqueue(desc("job",0,base));await h.manager.pump();
    assert.equal(h.prepared[0].url,base+"/api/tools/video-review/jobs/job/report?idx=0");
    assert.equal((await h.manager.status(r.attempt)).base,base);
  }
  assert.throws(()=>D.descriptor({...desc(),endpointBase:"https://third-party.example"}),/不一致/);
});
test("default relative Chinese filenames use full job id, index, date and uniquify",async()=>{
  const h=harness(),r=await h.manager.enqueue(desc());await h.manager.pump();
  assert.match(h.calls[0].filename,/^EVA视频审核报告\/质检报告_\d{8}_job1_01\.xlsx$/);
  assert.equal(h.calls[0].conflictAction,"uniquify");assert.equal(h.calls[0].saveAs,false);
  assert.notEqual(D.filename(desc("job1"),D.DEFAULTS),D.filename(desc("job2"),D.DEFAULTS));
  assert.equal((await h.manager.status(r.attempt)).state,"downloading");
});
test("settings persist local relative directory and Save As preference",async()=>{
  const h=harness();await h.manager.saveSettings({subdir:"团队报告/审核",saveAs:true,auto:false});
  const reopened=D.createManager(h.storage,h.downloads,h.transport);
  assert.equal((await reopened.settings()).subdir,"团队报告/审核");
  await reopened.enqueue(desc());await reopened.pump();assert.match(h.calls[0].filename,/^团队报告\/审核\//);assert.equal(h.calls[0].saveAs,true);
});
test("directory traversal, absolute paths, Windows devices and illegal chars are rejected",()=>{
  for(const dir of ["../report","/Users/apple","C:\\report","a/../b","a//b","CON","a?b","a/","","a/b/c/d"]) assert.throws(()=>D.subdir(dir));
  assert.throws(()=>D.descriptor(desc("../job")));assert.throws(()=>D.descriptor(desc("job",-1)));
});
test("explicit Save As opens Chrome chooser even when global preference is off",async()=>{
  const h=harness();await h.manager.enqueue(desc(),{saveAs:true});await h.manager.pump();assert.equal(h.calls[0].saveAs,true);
});
test("only Chrome complete marks saved; locate only after verified download state",async()=>{
  const h=harness(),r=await h.manager.enqueue(desc());await h.manager.pump();
  await assert.rejects(h.manager.show(desc()),/尚未成功保存/);assert.equal(h.released.length,0);
  const done=await h.complete(r);assert.equal(done.state,"complete");assert.ok(done.completedAt);
  const result=await h.manager.show(desc());assert.equal(result.state,"complete");assert.deepEqual(h.calls.at(-1),{show:done.downloadId});assert.ok(h.released.includes(r.attempt));
});
test("undownloaded, moved/deleted file and erased Chrome history require re-download",async()=>{
  const h=harness();await assert.rejects(h.manager.show(desc()),/请先下载/);
  const r=await h.manager.enqueue(desc()),done=await h.complete(r);h.browserItems.get(done.downloadId).exists=false;
  await assert.rejects(h.manager.show(desc()),/移动或删除/);
  h.browserItems.delete(done.downloadId);await assert.rejects(h.manager.show(desc()),/记录已清理/);
});
test("user cancellation and interrupted disk/network saves never mark complete",async()=>{
  for(const error of ["USER_CANCELED","NETWORK_FAILED","FILE_ACCESS_DENIED"]) {
    const h=harness(),r=await h.manager.enqueue(desc());await h.manager.pump();const downloading=await h.manager.status(r.attempt);
    Object.assign(h.browserItems.get(downloading.downloadId),{state:"interrupted",error});await h.manager.changed({id:downloading.downloadId});
    assert.equal((await h.manager.status(r.attempt)).state,error==="USER_CANCELED"?"cancelled":"failed");assert.ok(h.released.includes(r.attempt));
  }
});
test("browser Save As cancellation is recorded and Blob released",async()=>{
  const h=harness();h.downloads.download=async()=>{throw new Error("User cancelled");};
  const r=await h.manager.enqueue(desc(),{saveAs:true});await h.manager.pump();assert.equal((await h.manager.status(r.attempt)).state,"cancelled");assert.ok(h.released.includes(r.attempt));
});
test("multiple reports and batches queue durably, serialize memory, no duplicates or omissions",async()=>{
  const h=harness(),jobs=[];
  for(const item of [desc("batch1",0),desc("batch1",1),desc("batch2",0)]) jobs.push(await h.manager.enqueue(item));
  await h.manager.pump();assert.equal(h.calls.length,1);
  const duplicate=await h.manager.enqueue(desc("batch1",0));assert.equal(duplicate.attempt,jobs[0].attempt);
  for(const r of jobs) assert.equal((await h.complete(r)).state,"complete");
  assert.equal(h.calls.length,3);assert.equal(new Set(h.calls.map(c=>c.filename)).size,3);
});
test("failed fetch is explicit, writes no file, and next queued report still saves",async()=>{
  const h=harness();h.transport.prepare=async(token,u)=>{if(u.includes("bad"))throw new Error("服务器报告原件不存在");return {url:"blob:test/"+token,size:100};};
  const bad=await h.manager.enqueue(desc("bad")),good=await h.manager.enqueue(desc("good"));await h.manager.pump();
  assert.equal((await h.manager.status(bad.attempt)).state,"failed");assert.equal(h.calls.length,1);assert.equal((await h.complete(good)).state,"complete");
});
test("history reports can be manually re-downloaded without overwriting prior files",async()=>{
  const h=harness(),first=await h.manager.enqueue(desc());await h.complete(first);
  const second=await h.manager.enqueue(desc());await h.complete(second);
  assert.notEqual(first.attempt,second.attempt);assert.equal(h.calls.length,2);assert.ok(h.calls.every(c=>c.conflictAction==="uniquify"));
});
test("restart reconciles Chrome complete state and preserves downloaded records",async()=>{
  const h=harness(),r=await h.manager.enqueue(desc());await h.manager.pump();const current=await h.manager.status(r.attempt);h.browserItems.get(current.downloadId).state="complete";
  const restarted=D.createManager(h.storage,h.downloads,h.transport);await restarted.reconcile();
  assert.equal((await restarted.status(r.attempt)).state,"complete");await restarted.show(desc());
});
test("restart restores waiting reports after active download, not a second download",async()=>{
  const h=harness(),one=await h.manager.enqueue(desc("one")),two=await h.manager.enqueue(desc("two"));await h.manager.pump();
  const first=await h.manager.status(one.attempt);h.browserItems.get(first.downloadId).state="complete";
  const restarted=D.createManager(h.storage,h.downloads,h.transport);await restarted.reconcile();assert.equal(h.calls.length,2);
  assert.equal((await restarted.status(two.attempt)).state,"downloading");
});
test("automatic download off does nothing; on downloads all batches once, no save dialogs",async()=>{
  const h=harness();await h.manager.autoJob({base:BASE,job_id:"batch1"},{status:"success",report_paths:["x"]});assert.equal(Object.keys((await h.manager.read()).records).length,0);
  await h.manager.saveSettings({subdir:D.DEFAULTS.subdir,auto:true,saveAs:true});
  for(const job_id of ["batch1","batch2"]) await h.manager.autoJob({base:BASE,job_id},{status:"success",report_paths:["a","b"]});
  await h.manager.pump();const records=Object.values((await h.manager.read()).records);
  for(const r of records) await h.complete(r);
  const restarted=D.createManager(h.storage,h.downloads,h.transport);
  for(const job_id of ["batch1","batch2"]) await restarted.autoJob({base:BASE,job_id},{status:"success",report_paths:["a","b"]});
  await restarted.reconcile();assert.equal(h.calls.length,4);assert.ok(h.calls.every(c=>c.saveAs===false));
});
test("cancelled automatic reports are not silently re-downloaded after restart",async()=>{
  const h=harness();await h.manager.saveSettings({subdir:D.DEFAULTS.subdir,auto:true});h.downloads.download=async()=>{throw new Error("User cancelled");};
  await h.manager.autoJob({base:BASE,job_id:"job"},{status:"success",report_paths:["a"]});await h.manager.pump();
  await D.createManager(h.storage,h.downloads,h.transport).autoJob({base:BASE,job_id:"job"},{status:"success",report_paths:["a"]});
  assert.equal(Object.keys((await h.manager.read()).records).length,1);
});
test("EVA address isolation, settings/download changes never mutate review/history/queue records",async()=>{
  const seed={ [C.KEY]:{version:1,services:{[BASE]:{completed:{"https://cdn/v.mp4":{status:"completed"}},jobs:{}}}}, evr_audit_history_v1:[{job_id:"old"}],evr_submit_queue_v1:{remaining:["x"]} };
  const h=harness(seed);const a=await h.manager.enqueue(desc()),b=await h.manager.enqueue(desc("job1",0,REMOTE));await h.complete(a);await h.complete(b);
  assert.notEqual(a.key,b.key);for(const key of Object.keys(seed))assert.deepEqual(h.storage.data[key],seed[key]);
  assert.doesNotMatch(JSON.stringify(h.storage.data[D.KEY]),/cookie|authorization|bearer|server_report_path/i);
});
test("download failure cannot change valid-video completion; report save cannot certify failed review",async()=>{
  const h=harness(),store=C.createStore(h.storage),u="https://cdn/video.mp4";
  const version="vr2:"+"a".repeat(64);
  const verified={url:u,name:"视频",reportName:"视频.mp4",review_version:version};
  await store.register(BASE,"review",[verified]);
  await store.finish(BASE,"review",[verified],{status:"success"});
  h.transport.prepare=async()=>{throw new Error("download failed");};const r=await h.manager.enqueue(desc("review"));await h.manager.pump();
  assert.equal((await store.filter(BASE,[u],true,[verified],version)).skipped,1);assert.equal((await h.manager.status(r.attempt)).state,"failed");
  const other=harness(),r2=await other.manager.enqueue(desc("failed-review"));await other.complete(r2);
  assert.equal((await C.createStore(other.storage).filter(BASE,[u])).skipped,0);
});
test("Chrome setup: downloads/offscreen permissions and packaged scripts, no native filesystem commands",()=>{
  const root=path.join(__dirname,"..");const manifest=JSON.parse(fs.readFileSync(path.join(root,"manifest.json")));
  assert.equal(manifest.version,"1.15.1");assert.ok(manifest.permissions.includes("downloads"));assert.ok(manifest.permissions.includes("offscreen"));
  assert.equal(manifest.minimum_chrome_version,"116");
  for(const file of ["report-downloads.js","report-body.js","report-offscreen.js","report-offscreen.html"]) assert.ok(fs.existsSync(path.join(root,file)));
  const panel=fs.readFileSync(path.join(root,"panel.js"),"utf8");assert.doesNotMatch(panel,/URL\.createObjectURL|createElement\("a"\)/);assert.match(panel,/EVR_REPORT_DOWNLOAD/);
});

test("in-progress filename/existence updates do not revoke a live Blob",async()=>{
  const h=harness(),r=await h.manager.enqueue(desc());await h.manager.pump();const current=await h.manager.status(r.attempt);
  h.browserItems.get(current.downloadId).exists=false;
  await h.manager.changed({id:current.downloadId,filename:{current:"/new/path"},exists:{current:false}});
  assert.equal((await h.manager.status(r.attempt)).state,"downloading");assert.equal(h.released.length,0);
});
test("automatic join of manual save cannot resubmit after user cancels",async()=>{
  const h=harness();await h.manager.saveSettings({subdir:D.DEFAULTS.subdir,auto:true});
  const r=await h.manager.enqueue(desc());await h.manager.pump();
  await h.manager.autoJob({base:BASE,job_id:"job1"},{status:"success",report_paths:["a"]});
  const item=await h.manager.status(r.attempt);Object.assign(h.browserItems.get(item.downloadId),{state:"interrupted",error:"USER_CANCELED"});await h.manager.changed({id:item.downloadId});
  await h.manager.autoJob({base:BASE,job_id:"job1"},{status:"success",report_paths:["a"]});
  assert.equal(h.calls.length,1);assert.equal(Object.keys((await h.manager.read()).records).length,1);
});
test("uncertain pre-download crash becomes failure, never fabricated success or silent resubmit",async()=>{
  const h=harness(),item=D.descriptor(desc());
  h.storage.data[D.KEY]={version:1,records:{lost:{...item,attempt:"lost",state:"fetching",startedAt:Date.now()-180000,createdAt:1,automatic:true}}};
  await h.manager.reconcile();assert.equal((await h.manager.status("lost")).state,"failed");assert.equal(h.calls.length,0);assert.ok(h.released.includes("lost"));
});

function fullBackground(base=BASE) {
  const h=harness(),listeners={},offListeners={},transfer=[],blobUrls=new Map(),revoked=[];
  const event=name=>({addListener(fn){listeners[name]=fn;}});
  let hasOffscreen=false;
  const runtime={id:"evr-test",getURL:p=>"chrome-extension://evr-test/"+p,getContexts:async()=>hasOffscreen?[{}]:[],
    onStartup:event("startup"),onInstalled:event("installed"),onMessage:event("message")};
  const offscreenContext={console,Map,Set,Date,Promise,setInterval:()=>1,clearInterval(){},
    URL:{createObjectURL(blob){const id="blob:chrome-extension://evr-test/"+blobUrls.size;blobUrls.set(id,blob);return id;},revokeObjectURL(id){revoked.push(id);blobUrls.delete(id);}},
    ReportBody:{fetchReport:u=>B.fetchReport(u,async(url,init)=>{transfer.push({url,init});return new Response(xlsx());})},
    chrome:{runtime:{id:runtime.id,onMessage:{addListener(fn){offListeners.message=fn;}},sendMessage:async()=>({ok:true,data:[]})}}
  };
  vm.createContext(offscreenContext);vm.runInContext(fs.readFileSync(path.join(__dirname,"../report-offscreen.js"),"utf8"),offscreenContext);
  runtime.sendMessage=msg=>new Promise(resolve=>offListeners.message(msg,{id:runtime.id},resolve));
  h.downloads.onChanged=event("downloadChanged");h.downloads.onErased=event("erased");
  const context={console,URL,Date,Promise,AbortController,setTimeout,clearTimeout,ReportDownloads:D,ReviewCache:C,EvrCatalogImport:Catalog,importScripts(){},
    fetch:async()=>{throw new Error("No live requests permitted");},
    chrome:{runtime,storage:{local:h.storage,sync:{get:async d=>({...d,baseUrl:base})}},downloads:h.downloads,
      offscreen:{createDocument:async options=>{assert.deepEqual([...options.reasons],["BLOBS"]);hasOffscreen=true;}},
      alarms:{create:async()=>{},onAlarm:event("alarm")},action:{onClicked:event("click")}}
  };
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,"../background.js"),"utf8"),context);
  const send=msg=>new Promise(resolve=>listeners.message(msg,{id:runtime.id},resolve));
  return {...h,listeners,transfer,blobUrls,revoked,send,context};
}
test("real background → offscreen authenticated XLSX → Chrome save/complete/show, local and remote",async()=>{
  for(const base of [BASE,REMOTE]) {
    const h=fullBackground(base);await settle();
    const response=await h.send({type:"EVR_REPORT_DOWNLOAD",action:"enqueue",item:desc("integration",0,base)});assert.equal(response.ok,true);await settle();
    assert.equal(h.calls.length,1);assert.equal(h.transfer[0].init.credentials,"include");assert.equal(new URL(h.transfer[0].url).origin,base);
    const blob=h.blobUrls.get(h.calls[0].url);assert.ok(blob);assert.equal(await B.validateXlsx(new Uint8Array(await blob.arrayBuffer())),true);
    const progress=await h.send({type:"EVR_REPORT_DOWNLOAD",action:"status",attempt:response.data.attempt});assert.equal(progress.data.state,"downloading");
    h.browserItems.get(progress.data.downloadId).state="complete";h.listeners.downloadChanged({id:progress.data.downloadId,state:{current:"complete"}});await settle();
    const done=await h.send({type:"EVR_REPORT_DOWNLOAD",action:"status",attempt:response.data.attempt});assert.equal(done.data.state,"complete");assert.equal(h.blobUrls.size,0);
    const shown=await h.send({type:"EVR_REPORT_DOWNLOAD",action:"show",item:desc("integration",0,base)});assert.equal(shown.ok,true);assert.deepEqual(h.calls.at(-1),{show:done.data.downloadId});
  }
});
test("real background migrates legacy auto-download off and does not requeue old XLSX reports",async()=>{
  const h=fullBackground();await settle();
  await h.send({type:"EVR_REPORT_DOWNLOAD",action:"saveSettings",values:{subdir:D.DEFAULTS.subdir,auto:true}});
  h.storage.data.evr_audit_history_v1=[{
    service:BASE,job_id:"completed-batch",at:Date.now()+100,report_count:2,status:"success",
  }];
  await vm.runInContext("wakeReports()",h.context);await settle();
  assert.equal((await D.createManager(h.storage,h.downloads,h.transport).settings()).auto,false);
  assert.equal(Object.keys(h.storage.data[D.KEY]?.records || {}).length,0);
  assert.equal(h.calls.length,0);
  // Browser downloading is still available when the user clicks manually.
  const resp=await h.send({type:"EVR_REPORT_DOWNLOAD",action:"enqueue",item:desc("manual-after-migration")});
  assert.equal(resp.ok,true);
  await settle();
  // Wait for the asynchronous offscreen-to-download handshake under parallel test load.
  // Keep the exact-once assertion; do not turn a failed download into success.
  for(let attempt=0;attempt<100 && h.calls.length===0;attempt++)
    await new Promise(resolve=>setTimeout(resolve,10));
  assert.equal(h.calls.length,1);
});

function panelDownloadHarness(previewFails=false) {
  const nodes=new Map(),messages=[];
  const node=id=>{if(!nodes.has(id))nodes.set(id,{value:"",checked:false,disabled:false,hidden:false,textContent:"",innerHTML:"",listeners:{},style:{},classList:{toggle(){},add(){},remove(){}},addEventListener(type,fn){this.listeners[type]=fn;},querySelector(){return null;},setAttribute(){}});return nodes.get(id);};
  const context={console,URL,Map,Set,Date,Math,JSON,Promise,Array,String,Number,Object,RegExp,Error,ReviewCache:C,EvrCatalogImport:Catalog,File:class{},FormData:class{},Blob,AbortController,TextDecoder,
    setTimeout:()=>1,clearTimeout(){},setInterval:()=>1,clearInterval(){},window:{parent:{postMessage(){}},addEventListener(){},confirm:()=>true},document:{getElementById:node,querySelectorAll:()=>[],addEventListener(){}},
    chrome:{storage:{local:memory(),sync:{get:async d=>({...d,baseUrl:BASE})},onChanged:{addListener(){}}},runtime:{sendMessage(msg,cb){messages.push(msg);
      if(msg.type==="EVR_REVIEW_CACHE"){cb({ok:true,data:msg.action==="filter"?{urls:[],total:0,known:0}:[]});return;}
      if(msg.type==="EVR_REPORT_DOWNLOAD"){
        cb({ok:true,data:msg.action==="settings"?D.DEFAULTS:msg.action==="enqueue"?{attempt:"download"}:msg.action==="status"?{state:"complete"}:{note:"定位已请求"}});return;
      }
      if(msg.type==="EVR_API_FETCH") {
        if(msg.url.includes("preview")){cb(previewFails?{ok:false,status:404,data:{detail:"preview unsupported"}}:{ok:true,data:{filename:"质检报告.xlsx",headers:[],rows:[]}});return;}
        cb({ok:true,data:msg.url.includes("/meta")?{has_api_key:true}:{status:"success",report_paths:["/server/a.xlsx","/server/b.xlsx"]}});
      }
    }}}};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,"../panel.js"),"utf8"),context);
  return {node,messages,run:code=>vm.runInContext(code,context)};
}
test("real panel: selected index, all reports, Save As and historical re-download use new manager",async()=>{
  const h=panelDownloadHarness();await settle();await h.run('loadResultPreview("history-job")');
  h.node("reportSelect").value="1";await h.node("btnReportSaveAs").listeners.click();
  const current=h.messages.find(m=>m.type==="EVR_REPORT_DOWNLOAD"&&m.action==="enqueue");assert.equal(current.item.idx,1);assert.equal(current.saveAs,true);assert.equal(current.item.job_id,"history-job");
  assert.match(h.node("banner").textContent,/另存为对话框/);
  h.messages.length=0;await h.run("downloadAllReports()");assert.deepEqual(h.messages.filter(m=>m.action==="enqueue").map(m=>m.item.idx),[0,1]);
  h.messages.length=0;await h.run('downloadJobReports("old-job")');assert.ok(h.messages.filter(m=>m.action==="enqueue").every(m=>m.item.job_id==="old-job"));
});
test("real panel: unavailable preview does not omit known reports or use server paths for local save",async()=>{
  const h=panelDownloadHarness(true);await settle();await h.run('loadResultPreview("job")');
  assert.equal(h.node("btnReport").hidden,false);await h.run("downloadAllReports()");
  const queued=h.messages.filter(m=>m.action==="enqueue");assert.equal(queued.length,2);assert.doesNotMatch(JSON.stringify(queued),/\/server\/a/);
});
test("real panel: download all for current operation includes every submitted batch",async()=>{
  const h=panelDownloadHarness();await settle();
  h.run('operationJobs.add("batch-one"); operationJobs.add("batch-two");');
  await h.run('loadResultPreview("batch-two")');assert.equal(h.node("btnReportAll").textContent,"下载今日全部报告");
  await h.run("downloadAllReports()");
  const queued=h.messages.filter(m=>m.action==="enqueue");assert.equal(queued.length,4);
  assert.deepEqual(queued.map(m=>[m.item.job_id,m.item.idx]),[["batch-one",0],["batch-one",1],["batch-two",0],["batch-two",1]]);
});

test("real panel: download today ALL 43 independent history jobs, not only the selected report",async()=>{
  const h=panelDownloadHarness();await settle();
  const today=Date.now();
  const completed=Array.from({length:43},(_,i)=>({
    service:BASE, job_id:"audit-"+String(i).padStart(4,"0"),
    report_count:1, status:i%4===0?"partial":"success",at:today-i*1000,
  }));
  const otherAddress={service:REMOTE,job_id:"foreign",report_count:1,status:"success",at:today};
  const yesterday={service:BASE,job_id:"yesterday",report_count:1,status:"success",at:today-86400000};
  await h.run('chrome.storage.local.set({evr_audit_history_v1:'+JSON.stringify([...completed,otherAddress,yesterday])+ '})');
  await h.run('loadResultPreview("audit-0042")');
  const result=await h.run("downloadAllReports()");
  const queued=h.messages.filter(m=>m.type==="EVR_REPORT_DOWNLOAD"&&m.action==="enqueue");
  assert.equal(result.queued,43);
  assert.equal(result.total,43);
  assert.equal(queued.length,43);
  assert.equal(new Set(queued.map(m=>m.item.job_id)).size,43);
  assert.equal(queued[0].item.job_id,"audit-0000");
  assert.equal(queued[42].item.job_id,"audit-0042");
  assert.doesNotMatch(JSON.stringify(queued),/foreign|yesterday|\/server\/a\.xlsx/);
  assert.match(h.node("downloadStatus").textContent,/后台下载队列 43\/43/);
  assert.equal(queued.every(m=>m.item.base===BASE),true);
});
test("real panel: duplicate history entries never create duplicate report downloads",async()=>{
  const h=panelDownloadHarness();await settle();
  const now=Date.now();
  const rec={service:BASE,job_id:"duplicated-job",report_count:2,status:"success",at:now};
  await h.run('chrome.storage.local.set({evr_audit_history_v1:'+JSON.stringify([rec,rec,{...rec,job_id:"another",report_count:1}])+ '})');
  await h.run('loadResultPreview("another")');
  const result=await h.run('downloadAllReports()');
  const queued=h.messages.filter(m=>m.action==="enqueue");
  assert.equal(result.queued,3);
  assert.deepEqual(queued.map(m=>m.item.idx),[0,1,0]);
});
test("real panel: report archive queue acknowledgement never falsely claims saved",async()=>{
  const h=panelDownloadHarness();await settle();
  const rec={service:BASE,job_id:"old-batch",report_count:1,status:"success",at:Date.now()};
  await h.run('chrome.storage.local.set({evr_audit_history_v1:'+JSON.stringify([rec])+ '})');
  await h.run('loadResultPreview("old-batch")');
  await h.node("btnReportAll").listeners.click();
  assert.match(h.node("banner").textContent,/已加入 Chrome 后台下载队列/);
  assert.doesNotMatch(h.node("banner").textContent,/全部报告已保存到本机/);
});

test("lost Chrome download completion event: second report starts when status is polled",async()=>{
  const h=harness();
  const a=await h.manager.enqueue(desc("first")),b=await h.manager.enqueue(desc("second"));
  await h.manager.pump();
  assert.equal(h.calls.length,1);
  // Browser finished saving first report, but onChanged did NOT reach plugin.
  const firstDownloadId=[...h.browserItems.keys()][0];
  h.browserItems.get(firstDownloadId).state="complete";
  const next=await h.manager.status(b.attempt);
  await settle();
  assert.equal(h.calls.length,2);
  assert.equal(h.calls[1].filename.includes("second"),true);
  assert.equal((await h.manager.status(a.attempt)).state,"complete");
  assert.ok(["downloading","complete"].includes(next.state));
});

test("racing pump notifications remain scheduled after in-progress pump unwinds",async()=>{
  const h=harness();
  let release;
  const gate=new Promise(resolve=>{release=resolve});
  const orig=h.transport.prepare;
  h.transport.prepare=async(...args)=>{await gate;return orig(...args)};
  const first=await h.manager.enqueue(desc("job-a"));
  const second=await h.manager.enqueue(desc("job-b"));
  const busy=h.manager.pump();
  const competing=h.manager.pump();
  release();
  await busy;await competing;await settle();
  assert.equal(h.calls.length,1);
  const downloading=await h.manager.status(first.attempt);
  h.browserItems.get(downloading.downloadId).state="complete";
  await h.manager.changed({id:downloading.downloadId});
  await settle();
  assert.equal(h.calls.length,2);
  assert.equal((await h.manager.status(first.attempt)).state,"complete");
  assert.ok(["downloading","complete"].includes((await h.manager.status(second.attempt)).state));
});

test("result page download button visible without selecting report",async()=>{
  const html=fs.readFileSync(path.join(__dirname,"../panel.html"),"utf8");
  assert.ok(html.indexOf('id="btnReportAll"') < html.indexOf('id="historyList"'));
  assert.equal(html.includes('id="btnReportAll" hidden'),false);
  const h=panelDownloadHarness();await settle();
  h.node("btnReportAll").hidden=true;
  await h.run("syncReportButtons()");
  assert.equal(h.node("btnReportAll").hidden,false);
  assert.equal(h.node("btnReportAll").textContent,"下载今日全部报告");
});

test("result page without selected report downloads authorized backend job listing",async()=>{
  const h=panelDownloadHarness();await settle();
  const now=new Date();
  const at=now.getFullYear()+"-"+String(now.getMonth()+1).padStart(2,"0")+"-"+
    String(now.getDate()).padStart(2,"0")+" 16:20:00";
  h.run("globalThis.__liveToday="+JSON.stringify(at));
  h.run('api=async path=>{if(path.startsWith("/jobs?"))return {items:[{job_id:"live-001",created_at:__liveToday,status:"success",report_paths:["ready.xlsx"]},{job_id:"live-002",created_at:__liveToday,status:"partial",report_paths:["ready.xlsx"]}]};throw Error("unsupported")};');
  const result=await h.run('downloadAllReports()');
  const calls=h.messages.filter(m=>m.type==="EVR_REPORT_DOWNLOAD"&&m.action==="enqueue");
  assert.equal(result.queued,2);
  assert.deepEqual(calls.map(c=>c.item.job_id),["live-001","live-002"]);
  assert.equal(h.run("reportList.length"),0);
  assert.ok(h.node("downloadStatus").textContent.includes("2/2"));
});

test("EVA auto archive setting persists per service and browser auto remains off",async()=>{
  const h=panelDownloadHarness();await settle();
  h.node("reportAuto").checked=true;
  await h.node("saveReportSettings").listeners.click();
  const saved=await h.run('chrome.storage.local.get({["evr_auto_save_to_eva_v1:"+serviceScope]:false})');
  assert.equal(saved["evr_auto_save_to_eva_v1:"+BASE],true);
  const msg=h.messages.find(m=>m.type==="EVR_REPORT_DOWNLOAD"&&m.action==="saveSettings");
  assert.ok(msg);
  assert.equal(msg.values.auto,false);
  assert.match(h.node("downloadStatus").textContent,/后端只要配置了有效的 EVA 报告输出目录/);
  const code=fs.readFileSync(path.join(__dirname,"../panel.js"),"utf8");
  assert.ok(code.includes("save_to_selected_folder: el.reportAuto.checked"));
  assert.equal(h.messages.filter(m=>m.type==="EVR_API_FETCH"&&m.url?.includes("/start")).length,0);
});
