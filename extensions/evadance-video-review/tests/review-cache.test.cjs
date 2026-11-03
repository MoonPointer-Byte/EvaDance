const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const C = require("../review-cache.js");
const Catalog = require("../catalog-import.js");
const BASE = "http://127.0.0.1:5173";
const url = i => `https://cdn.example/video/${i}.mp4?resource=${i}`;
const TEST_VERSION = "vr2:" + "a".repeat(64);
const nativeCreateStore = C.createStore;
function testStore(storage) {
 const store=nativeCreateStore(storage), original=store.filter.bind(store);
 store.filter=(base,urls,enabled=true,items=[],version=TEST_VERSION)=>original(base,urls,enabled,items,version);
 return store;
}
const entries = ids => ids.map(i => ({ url: url(i), name: `素材${i}`, reportName: `素材${i}.mp4`, review_version: TEST_VERSION }));
const detail = (n, status = "success") => ({ status, video_count: n, report_paths: ["report.xlsx"], review_version: TEST_VERSION, finished_at: "2026-10-10T10:00:00Z" });
const preview = rows => ({ ok: true, truncated: false, headers: ["文件名", "总体判定", "备注/错误", "审核状态", "审核版本"], rows: rows.map(r=>[...r, r[2] ? "未完成" : "已完成", TEST_VERSION]) });
function memory(seed = {}) {
  const data = structuredClone(seed);
  return {
    data, fail: false,
    async get(defaults) { if (this.fail) throw new Error("storage unavailable"); return { ...structuredClone(defaults), ...structuredClone(data) }; },
    async set(values) { if (this.fail) throw new Error("storage unavailable"); Object.assign(data, structuredClone(values)); },
    async remove(key) { delete data[key]; },
  };
}
async function complete(store, ids, id = "morning") {
  const list = entries(ids);
  await store.register(BASE, id, list);
  const job = (await store.read()).services[BASE].jobs[id];
  const result = C.completedEntries(job, detail(list.length), [preview(list.map(e => [e.reportName, "OK", ""]))]);
  await store.finish(BASE, id, result, detail(list.length));
}

test("new URLs and within-input duplicates submit once; query identity is retained", async () => {
  const store = testStore(memory());
  const result = await store.filter(BASE, [url(1), url(1), url(2)]);
  assert.deepEqual(result.urls, [url(1), url(2)]);
  assert.notEqual(C.identity(url(1)), C.identity(url(1) + "&revision=2"));
});
test("morning completion survives fresh store and next-day panel instances", async () => {
  const storage = memory();
  await complete(testStore(storage), [1, 2]);
  assert.deepEqual((await testStore(storage).filter(BASE, [url(1), url(2), url(3)])).urls, [url(3)]);
  const record = storage.data[C.KEY].services[BASE].completed[C.completionKey(entries([1])[0])];
  assert.equal(record.status, "completed"); assert.equal(record.url, url(1));
  assert.equal(record.name, "素材1"); assert.equal(record.service, BASE);
  assert.equal(record.version, 1); assert.ok(record.completedAt);
});
test("600 URLs with 400 completed leave exactly 200; force review returns all", async () => {
  const store = testStore(memory());
  await complete(store, Array.from({ length: 400 }, (_, i) => i));
  const urls = Array.from({ length: 600 }, (_, i) => url(i));
  const result = await store.filter(BASE, urls);
  assert.equal(result.known, 400); assert.equal(result.urls.length, 200);
  assert.equal((await store.filter(BASE, urls, false)).urls.length, 600);
});
test("all completed leave no URLs; local filesystem inputs never gain an identity", async () => {
  const store = testStore(memory()); await complete(store, [1]);
  assert.equal((await store.filter(BASE, [url(1)])).urls.length, 0);
  assert.equal(C.identity("/Users/apple/video.mp4"), null);
});
test("different EVA address, scheme and port have isolated records", async () => {
  const store = testStore(memory()); await complete(store, [1]);
  for (const other of ["http://server:5173", "http://127.0.0.1:8000", "https://127.0.0.1:5173"]) assert.equal((await store.filter(other, [url(1)])).skipped, 0);
  assert.equal((await store.filter(BASE + "/", [url(1)])).skipped, 1);
});
test("start acceptance and running jobs never create completed records", async () => {
  const store = testStore(memory()); await store.register(BASE, "job", entries([1]));
  assert.equal((await store.filter(BASE, [url(1)])).skipped, 0);
  const tick = C.createTracker(store, async () => detail(1, "running")); await tick();
  assert.equal((await store.filter(BASE, [url(1)])).skipped, 0);
});
test("abnormal conclusion is valid; model and frame errors are not", async () => {
  const list = entries([1,2,3,4]);
  const result = C.completedEntries({ entries: list }, detail(4), [preview([
    [list[0].reportName, "异常", ""],
    [list[1].reportName, "需复核", "API 调用失败 HTTP 503"],
    [list[2].reportName, "异常", "抽帧失败"],
    [list[3].reportName, "OK", "网络失败"],
  ])]);
  assert.deepEqual(result.map(e => e.url), [url(1)]);
});
test("failed, cancelled and stopped jobs can be submitted again", async () => {
  for (const status of ["failed", "cancelled", "stopped", "timeout"]) {
    const store = testStore(memory()); await store.register(BASE, status, entries([1]));
    await C.createTracker(store, async () => detail(1, status))();
    assert.equal((await store.filter(BASE, [url(1)])).skipped, 0);
  }
});
test("cancel requested before late success never creates completed records", async () => {
  const store = testStore(memory()); await store.register(BASE, "cancel", entries([1]));
  await store.cancel(BASE, "cancel");
  await store.finish(BASE, "cancel", entries([1]), detail(1));
  assert.equal((await store.filter(BASE, [url(1)])).skipped, 0);
});
test("independent batches partially succeed; every job is checked, not only last", async () => {
  const store = testStore(memory());
  for (const i of [1,2,3]) await store.register(BASE, `batch${i}`, entries([i]));
  const calls = [];
  await C.createTracker(store, async (base, endpoint) => {
    calls.push(endpoint);
    const i = Number(endpoint.match(/batch(\d)/)[1]);
    if (endpoint.includes("preview")) return preview([[`素材${i}.mp4`, i === 2 ? "需复核" : "OK", i === 2 ? "HTTP 503" : ""]]);
    return detail(1, i === 3 ? "failed" : "success");
  })();
  assert.equal(calls.filter(p => !p.includes("preview")).length, 3);
  assert.deepEqual((await store.filter(BASE, [url(1),url(2),url(3)])).urls, [url(2),url(3)]);
});
test("browser reopen resumes persisted job associations and confirms report", async () => {
  const storage = memory(), store = testStore(storage);
  await store.register(BASE, "reopen", entries([1]));
  const fresh = testStore(storage);
  await fresh.resume(BASE);
  await C.createTracker(fresh, async (_, endpoint) => endpoint.includes("preview") ? preview([["素材1.mp4", "OK", ""]]) : detail(1))();
  assert.equal((await fresh.filter(BASE, [url(1)])).skipped, 1);
});
test("unavailable, incomplete, unknown schema and ambiguous reports do not skip", async () => {
  const list = entries([1,2]); list[1].reportName = list[0].reportName;
  assert.deepEqual(C.completedEntries({ entries:list }, detail(2), [preview([["素材1.mp4","OK",""],["素材1.mp4","OK",""]])]), []);
  for (const p of [{ ...preview([["素材1.mp4","OK",""]]), truncated:true }, preview([]), {ok:true,headers:["文件名","总体判定"], rows:[["素材1.mp4","OK"]]}]) {
    assert.deepEqual(C.completedEntries({entries:entries([1])},detail(1),[p]), []);
  }
  const store = testStore(memory()); await store.register(BASE,"unavailable",entries([1]));
  await C.createTracker(store, async () => { throw new Error("HTTP 403"); })();
  assert.equal((await store.filter(BASE,[url(1)])).skipped,0);
});
test("old EVA hash basename and sanitized names map conservatively", () => {
  const list = entries([1]);
  assert.equal(C.completedEntries({entries:list}, detail(1), [preview([["1.mp4", "OK", ""]])]).length,1);
  const same = [{url:"https://a/dup.mp4", reportName:"dup.mp4"},{url:"https://b/dup.mp4", reportName:"dup.mp4"}];
  assert.equal(C.completedEntries({entries:same}, detail(2), [preview([["dup.mp4","OK",""],["dup.mp4","OK",""]])]).length,0);
  const named = [{url:url(1), reportName:"hello world.mp4", review_version:TEST_VERSION}];
  assert.equal(C.completedEntries({entries:named},detail(1),[preview([["hello_world.mp4","OK",""]])]).length,1);
});
test("upload fallback uses actual uploaded filename, never positional row mapping", () => {
  const list = [{url:url(1),uploadName:"uploaded-one.mp4",review_version:TEST_VERSION},{url:url(2),uploadName:"uploaded-two.mp4",review_version:TEST_VERSION}];
  const result = C.completedEntries({entries:list},detail(2),[preview([["uploaded-two.mp4","异常",""],["uploaded-one.mp4","需复核","抽帧失败"]])]);
  assert.deepEqual(result.map(e=>e.url),[url(2)]);
});
test("duplicate registration is idempotent; repeat completion updates job identity", async () => {
  const store = testStore(memory()); await store.register(BASE,"same",entries([1])); await store.register(BASE,"same",entries([2]));
  assert.deepEqual((await store.read()).services[BASE].jobs.same.entries.map(e=>e.url),[url(1)]);
  await complete(store,[1],"new");
  assert.equal((await store.read()).services[BASE].completed[C.completionKey(entries([1])[0])].job_id,"new");
});
test("clear affects current service completion only; history, queue and settings preserved", async () => {
  const storage = memory({ evr_audit_history_v1:[{job_id:"history"}], evr_submit_queue_v1:{remaining:[url(9)]}, other_setting:"keep" });
  const store = testStore(storage); await complete(store,[1]); await store.register(BASE,"pending",entries([2]));
  await store.clear(BASE);
  assert.equal((await store.filter(BASE,[url(1)])).skipped,0);
  assert.equal((await store.read()).services[BASE].jobs.pending.state,"pending");
  assert.equal(storage.data.evr_audit_history_v1[0].job_id,"history");
  assert.equal(storage.data.evr_submit_queue_v1.remaining[0],url(9)); assert.equal(storage.data.other_setting,"keep");
});
test("credentials cannot enter registry even if caller supplies them", async () => {
  const storage=memory(),store=testStore(storage);
  await store.register(BASE,"job",[{...entries([1])[0],Cookie:"secret",Authorization:"secret",url_headers:{Cookie:"secret"}}]);
  assert.ok(!JSON.stringify(storage.data).includes("secret"));
});
test("storage failure is explicit and does not invent a completed record", async () => {
  const storage=memory(),store=testStore(storage); storage.fail=true;
  await assert.rejects(store.filter(BASE,[url(1)]),/storage unavailable/);
  await assert.rejects(store.register(BASE,"job",entries([1])),/storage unavailable/);
});
test("one tracker invocation at a time; network retries are deferred, bounded batch size", async () => {
  const store=testStore(memory()); for(let i=0;i<12;i++) await store.register(BASE,`j${i}`,entries([i]));
  let calls=0;
  const tick=C.createTracker(store,async()=>{calls++;return detail(1,"running");});
  await Promise.all([tick(),tick(),tick()]); assert.equal(calls,6);
  await tick(); assert.equal(calls,12);
});

// Execute real panel.js against a simulated DOM and extension message API.
function panelHarness(storage = memory()) {
  const store=testStore(storage), sent=[], nodes=new Map();
  const node=id=> {
    if (!nodes.has(id)) nodes.set(id,{id,value:"",checked:true,disabled:false,hidden:false,textContent:"",innerHTML:"",files:[],listeners:{},style:{},classList:{toggle(){},add(){},remove(){}},addEventListener(type,fn){this.listeners[type]=fn;},setAttribute(){},contains(target){return target===this;},focus(){},replaceChildren(){},append(){},appendChild(){},querySelector(){return null;}});
    return nodes.get(id);
  };
  let startCount=0;
  const context={ console, URL, Set, Map, Date, Math, JSON, Promise, Array, String, Number, Object, RegExp, Error, ReviewCache:C, MaterialIdentity:require("../material-identity.js"), EvrCatalogImport: Catalog,
    File:class File{}, FormData:class{append(){}}, Blob:class{}, AbortController, TextDecoder,
    setTimeout:()=>1,clearTimeout(){},setInterval:()=>1,clearInterval(){},
    window:{parent:{postMessage(){}},addEventListener(){},confirm:()=>true},
    document:{listeners:{},createElement:()=>({textContent:"",style:{},addEventListener(){},append(){}}),getElementById:node,querySelectorAll:()=>[],addEventListener(type,handler){this.listeners[type]=handler;},activeElement:null},
    chrome:{storage:{local:storage,onChanged:{addListener(){}} ,sync:{get:async defaults=>({...defaults,baseUrl:BASE})}},runtime:{lastError:null,sendMessage(msg,callback){
      if(msg.type==="EVR_REVIEW_CACHE") {
        const call=msg.action==="filter"?store.filter(msg.base,msg.urls,msg.enabled,msg.entries):msg.action==="clear"?store.clear(msg.base):msg.action==="snapshot"?store.read():store.resume(msg.base);
        call.then(data=>callback({ok:true,data})).catch(e=>callback({ok:false,error:e.message})); return;
      }
      if(msg.type==="EVR_COLLECT_AUTH") {callback({ok:true,referer:"https://xmp.example/"});return;}
      if(msg.type==="EVR_API_FETCH") {
        sent.push(msg);
        if(msg.url.includes('/xmp-creative/catalog/resolve')) {
          callback(context.catalogResponse ? {ok:true,status:200,data:context.catalogResponse()} :
            {ok:false,status:404,data:{detail:'TEST no catalog'}});return;
        }
        if(msg.url.includes('/xmp-creative/materials/')) {
          const payload=JSON.parse(msg.body);
          callback(context.xmpResponse ? {ok:true,status:200,data:context.xmpResponse(payload)} : {ok:false,status:503,data:{detail:'TEST no broker'}});return;
        }
        if(msg.url.includes("/meta")){callback({ok:true,status:200,data:{has_api_key:true,supports_catalog_candidate_labels:true,protocol_version:2}});return;}
        if(msg.url.endsWith("/policy")){callback({ok:true,status:200,data:{review_version:TEST_VERSION,protocol_version:2}});return;}
        if(msg.url.endsWith("/start")) {
          const jobId=`test${++startCount}`;
          store.register(msg.serviceBase,jobId,msg.reviewEntries).then(()=>callback({ok:true,status:200,data:{job_id:jobId}}));return;
        }
        callback({ok:true,status:200,data:{status:"running",video_count:1,report_paths:[]}});
      }
    }}},
  };
  node("mode").value="turbo";
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../panel.js"),"utf8"),context);
  return {context,store,storage,sent,node,async ready(){for(let i=0;i<15;i++)await new Promise(r=>setImmediate(r)); await vm.runInContext("refreshReviewPolicy()",context).catch(()=>{});},run(code){return vm.runInContext(code,context);}};
}
test("real panel: all completed calls no /start, force toggle submits names and URLs", async () => {
  const h=panelHarness();await h.ready();await complete(h.store,[1]);
  h.node("urlBox").value=url(1);
  await h.node("btnStart").listeners.click();
  assert.equal(h.sent.filter(m=>m.url.endsWith("/start")).length,0);
  assert.match(h.node("banner").textContent,/全部已质检/);
  h.node("skipReviewed").checked=false;
  h.run(`rememberUrlName(${JSON.stringify(url(1))}, "素材1");`);
  await h.node("btnStart").listeners.click();
  const submission=h.sent.find(m=>m.url.endsWith("/start"));
  assert.ok(submission);
  assert.equal(JSON.parse(submission.body).url_names[url(1)],"素材1.mp4");
});
test("real panel: 600/400 skips to 5 batches of 40 and persists each association", async () => {
  const h=panelHarness();await h.ready();await complete(h.store,Array.from({length:400},(_,i)=>i));
  const urls=Array.from({length:600},(_,i)=>url(i));
  h.run("sleep = async () => {}; const previousApi=api; api=async(path,opts)=>path.endsWith('/status') ? {status:'success'} : previousApi(path,opts);");
  await h.run(`startViaAuthStream(${JSON.stringify(urls)})`);
  const starts=h.sent.filter(m=>m.url.endsWith("/start"));
  assert.equal(starts.length,5);
  const submitted=starts.flatMap(m=>JSON.parse(m.body).urls);
  assert.equal(submitted.length,200); assert.equal(new Set(submitted).size,200);
  assert.ok(submitted.every(u=>Number(new URL(u).searchParams.get("resource"))>=400));
  const jobs=(await h.store.read()).services[BASE].jobs;
  const pendingJobs=Object.values(jobs).filter(j=>j.state==="pending");
  assert.equal(pendingJobs.length,5);assert.ok(pendingJobs.every(j=>j.entries.length===40));
});
test("real panel: local storage read failure submits safely and visibly warns", async () => {
  const h=panelHarness();await h.ready();h.storage.fail=true;
  const result=await h.run(`filterReviewed([${JSON.stringify(url(1))}])`);
  assert.equal(result.urls.length,1);assert.match(h.node("reviewWarning").textContent,/已暂停审核以避免重复付费/);
});
test("real panel: queue is scoped, same-service resumes while foreign and legacy queue remain", async () => {
  const h=panelHarness();await h.ready();
  h.storage.data.evr_submit_queue_v1={remaining:[url(8)]};
  await h.run(`saveSubmitQueue({service:serviceScope,remaining:[${JSON.stringify(url(1))}]})`);
  assert.equal((await h.run("loadSubmitQueue()")).remaining[0],url(1));
  await h.run("clearSubmitQueue()");assert.equal(h.storage.data.evr_submit_queue_v1.remaining[0],url(8));
});
test("manifest loads shared module before panel, grants background alarm permission", () => {
  const root=path.join(__dirname,"..");
  const manifest=JSON.parse(fs.readFileSync(path.join(root,"manifest.json"),"utf8"));
  const html=fs.readFileSync(path.join(root,"panel.html"),"utf8");
  assert.ok(html.indexOf('src="review-cache.js"')<html.indexOf('src="panel.js"'));
  assert.ok(manifest.permissions.includes("alarms"));
  assert.ok(manifest.web_accessible_resources[0].resources.includes("review-cache.js"));
});

test("real panel: browser-download fallback filters history and retains upload-to-URL mapping", async () => {
  const h=panelHarness(); await h.ready(); await complete(h.store,[1]);
  h.run(`downloadAsFile = async (u) => ({__batch_dir:"/mock/" + new URL(u).searchParams.get("resource"), name:"upload_" + new URL(u).searchParams.get("resource") + ".mp4"});`);
  await h.run(`startViaBrowserDownload(${JSON.stringify([url(1),url(2),url(3)])})`);
  const starts=h.sent.filter(m=>m.url.endsWith("/start"));
  assert.equal(starts.length,1);
  assert.deepEqual(JSON.parse(starts[0].body).inputs,["/mock/2","/mock/3"]);
  assert.equal(starts[0].reviewEntries[0].url,url(2));
  assert.equal(starts[0].reviewEntries[0].uploadName,"upload_2.mp4");
});
test("real panel: interrupted queue is re-filtered and names stay associated", async () => {
  const h=panelHarness(); await h.ready(); await complete(h.store,[1]);
  await h.run(`saveSubmitQueue({service:serviceScope, remaining:${JSON.stringify([url(1),url(2)])}, names:{${JSON.stringify(url(2))}:"恢复素材2"},total:2})`);
  h.run("sleep = async () => {};");
  await h.node("btnStart").listeners.click();
  const starts=h.sent.filter(m=>m.url.endsWith("/start"));
  assert.equal(starts.length,1);
  const body=JSON.parse(starts[0].body);
  assert.deepEqual(body.urls,[url(2)]); assert.equal(body.url_names[url(2)],"恢复素材2.mp4");
  assert.equal(h.node("reviewStatsPending").textContent, "本次可提交 1 条");
  assert.equal(h.node("reviewStatsKnown").textContent, "本规则已质检 1 条");
});

function backgroundHarness(storage=memory(), response=async u=>u.endsWith("/start")?{job_id:"bg-job",review_version:TEST_VERSION}:detail(1,"running")) {
  const listeners={},calls=[];
  const event=name=>({addListener(fn){listeners[name]=fn;}});
  const context={console,URL,AbortController,AbortSignal,TextEncoder,crypto:require("node:crypto").webcrypto,setTimeout,clearTimeout,ReviewCache:C,EvrCatalogImport:Catalog,importScripts(){},
    fetch:async(u,init)=>{calls.push({u,init});return {ok:true,status:200,json:async()=>response(u,init)};},
    chrome:{storage:{local:storage,sync:{get:async d=>d}},alarms:{create:async()=>{},onAlarm:event("alarm")},
      runtime:{onStartup:event("startup"),onInstalled:event("installed"),onMessage:event("message")},action:{onClicked:event("click")}}
  };
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,"../background.js"),"utf8"),context);
  return {calls,listeners,storage,context,async ready(){for(let i=0;i<15;i++)await new Promise(r=>setImmediate(r));},
    send(msg,sender={}){return new Promise(resolve=>listeners.message(msg,sender,resolve));}};
}
test("EVA CSV Local ID remains a candidate in the actual /start payload, not official identity", async () => {
  const shared=memory(), inbox=Catalog.createStore(shared);
  const sourceUrl="https://cdn.example/42502770.mp4";
  await inbox.importCsv([
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    "42502770,测试素材.mp4,原片,1027,设计师,,2026-10-27," + sourceUrl
  ].join("\n"));
  const h=panelHarness(shared);await h.ready();
  await h.run("loadCatalogInbox({force:true})");
  h.run('reviewVersion="vr2:"+"a".repeat(64);catalogCandidateBackendSupported=true;');
  const result=await h.run("startFromUrls([urlBoxPending()[0]],undefined,{clearUi:false,poll:false})");
  const requests=h.sent.filter(req=>req.url.endsWith("/start"));
  assert.equal(requests.length,1);
  const body=JSON.parse(requests[0].body);
  assert.equal(body.catalog_candidates.length,1);
  assert.equal(body.catalog_candidates[0].local_id,"42502770");
  assert.equal(body.catalog_candidates[0].original_filename,"测试素材.mp4");
  assert.equal(body.catalog_candidates[0].video_url,sourceUrl);
  assert.equal(body.materials.length,0); // cannot silently claim official XMP verification
  assert.equal(result?.job_id,"test1");
});

test("1434 EVA candidate rows are partitioned by URL without auto-submitting a paid job", async () => {
  const storage=memory();
  const csv=[
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    ...Array.from({length:1434},(_,i)=>
      (42500000+i)+",素材"+i+".mp4,切片,1027,测试,,2026-10-27,https://cdn.example/video/"+i+".mp4")
  ].join("\n");
  const result=await Catalog.createStore(storage).importCsv(csv);
  assert.equal(result.added,1434);
  const h=panelHarness(storage);await h.ready();
  await h.run("loadCatalogInbox({force:true})");
  assert.equal(h.run("urlBoxPending().length"),1434);
  const part=h.run("catalogCandidates(urlBoxPending().slice(0,40))");
  assert.equal(part.length,40);
  assert.equal(part[0].local_id,"42500000");
  assert.equal(part[39].local_id,"42500039");
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});

test("timed-out submission recovers one server receipt without reposting /start", async () => {
  const {webcrypto}=require("node:crypto");
  const shared=memory();
  const listeners={},calls=[];
  const event=()=>({addListener(fn){listeners.message=fn;}});
  const context={console,URL,AbortController,setTimeout,clearTimeout,TextEncoder,crypto:webcrypto,
    ReviewCache:C,EvrCatalogImport:Catalog,importScripts(){},
    fetch:async(u,init)=>{
      calls.push({u,init});
      if(u.endsWith("/start")) throw new Error("AbortError");
      if(u.includes("/submissions/"))
        return {ok:true,status:200,json:async()=>({state:"accepted",result:{job_id:"receipted1",review_version:"vr2:"+"a".repeat(64)}})};
      return {ok:true,status:200,json:async()=>({status:"running",video_count:1,report_paths:[]})};
    },
    chrome:{storage:{local:shared,sync:{get:async d=>d}},alarms:{create:async()=>{},onAlarm:{addListener(){}}},
      runtime:{onStartup:{addListener(){}},onInstalled:{addListener(){}},onMessage:event()},
      action:{onClicked:{addListener(){}}}}
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../background.js"),"utf8"),context);
  for(let i=0;i<15;i++)await new Promise(r=>setImmediate(r));
  const result=await new Promise(resolve=>listeners.message({
    type:"EVR_API_FETCH",url:BASE+"/api/tools/video-review/start",method:"POST",serviceBase:BASE,
    body:JSON.stringify({urls:[url(1)]}),reviewEntries:entries([1])
  },{},resolve));
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.data.job_id,"receipted1");
  assert.equal(calls.filter(c=>c.u.endsWith("/start")).length,1);
  assert.equal(calls.filter(c=>c.u.includes("/submissions/")).length,1);
  assert.ok(shared.data[C.KEY].services[BASE].jobs.receipted1);
});

test("real background: /start is durably associated before acknowledgement, never stores request auth",async()=>{
  const h=backgroundHarness();await h.ready();
  const r=await h.send({type:"EVR_API_FETCH",url:BASE+"/api/tools/video-review/start",method:"POST",serviceBase:BASE,
    body:JSON.stringify({urls:[url(1)],cookie_header:"mock-sensitive"}),headers:{Authorization:"mock-secret"},reviewEntries:entries([1])});
  assert.equal(r.ok,true);assert.equal(h.storage.data[C.KEY].services[BASE].jobs["bg-job"].entries[0].url,url(1));
  assert.doesNotMatch(JSON.stringify(h.storage.data),/mock-sensitive|mock-secret/);
  assert.equal(Object.keys(h.storage.data[C.KEY].services[BASE].completed).length,0);
});
test("real background: alarm/startup recovers pending jobs without an open panel",async()=>{
  const storage=memory();await testStore(storage).register(BASE,"pending",entries([1]));
  const h=backgroundHarness(storage,async u=>u.includes("preview")?preview([["素材1.mp4","异常",""]]):detail(1));await h.ready();
  assert.equal(storage.data[C.KEY].services[BASE].completed[C.completionKey(entries([1])[0])].job_id,"pending");
  assert.equal(storage.data.evr_audit_history_v1[0].confirmed_count,1);
});
test("real background: storage failure after successful start warns and does not resubmit",async()=>{
  const storage=memory();
  const h=backgroundHarness(storage,async u=>{
    if(u.endsWith("/start")) {
      // Initial durable receipt succeeded; only subsequent recording fails.
      storage.fail=true;
      return {job_id:"bg-job",review_version:TEST_VERSION};
    }
    return detail(1,"running");
  });
  await h.ready();
  const r=await h.send({type:"EVR_API_FETCH",url:BASE+"/api/tools/video-review/start",method:"POST",
    serviceBase:BASE,body:JSON.stringify({urls:[url(1)],review_version:TEST_VERSION}),reviewEntries:entries([1])});
  assert.equal(r.ok,true);assert.match(r.trackingWarning,/任务已提交/);
  assert.equal(h.calls.filter(c=>c.u.endsWith("/start")).length,1);
});
test("real panel: disabled skip preference survives reopening",async()=>{
  const first=panelHarness();await first.ready();first.node("skipReviewed").checked=false;
  await first.node("skipReviewed").listeners.change();
  const reopened=panelHarness(memory(first.storage.data));await reopened.ready();
  assert.equal(reopened.node("skipReviewed").checked,false);
});
test("real background: storage failure does not block actual cancellation",async()=>{
  const h=backgroundHarness();await h.ready();h.storage.fail=true;
  const r=await h.send({type:"EVR_API_FETCH",url:BASE+"/api/tools/video-review/stop",method:"POST",serviceBase:BASE,body:JSON.stringify({job_id:"bg-job"})});
  assert.equal(r.ok,true);assert.equal(h.calls.filter(c=>c.u.endsWith("/stop")).length,1);
});
test("real background: history writes preserve all batches and existing download history",async()=>{
  const storage=memory({evr_audit_history_v1:[{job_id:"old",report_count:1}]});
  const h=backgroundHarness(storage);await h.ready();
  await Promise.all([1,2,3].map(i=>h.send({type:"EVR_REVIEW_CACHE",action:"history",base:BASE,entry:{job_id:"h"+i,report_count:1}})));
  assert.deepEqual(storage.data.evr_audit_history_v1.map(j=>j.job_id),["h3","h2","h1","old"]);
});

function xmpRows(n=5) {return Array.from({length:n},(_,i)=>({platform:'xmp',local_id:String(i+1),material_id:900,original_filename:'同名.mp4',md5_file_id:`md5-${i+1}`,video_url:url(i+1),url_status:'ready',metadata_source:'xmp_api',metadata_scope:'TEST',asset_key:`xmp:${i+1}`,workspace_id:null}));}
function seedXmp(h,rows) {
  h.run('sleep = async () => {};');
  h.context.testMaterials=rows;
  h.context.xmpResponse=payload=>({items:rows.filter(r=>(payload.local_ids || []).includes(r.local_id))});
  h.run('for(const r of testMaterials) storeMaterial({...r,video_url:null,url_status:"missing",metadata_source:"xmp_page"})');
}
test('real panel script: ID-only capture becomes five previewed identities; confirmation gates submit',async()=>{
  const h=panelHarness();await h.ready();seedXmp(h,xmpRows());await h.run('resolveMaterials()');
  assert.equal(h.run('xmpMaterials.size'),5);assert.equal(h.run('urlBoxPending().length'),5);
  assert.equal(h.node('confirmMaterials').checked,false);
  await h.node('btnStart').listeners.click();assert.equal(h.sent.filter(m=>m.url.endsWith('/start')).length,0);assert.match(h.node('banner').textContent,/核对/);
  h.node('confirmMaterials').checked=true;await h.node('btnStart').listeners.click();
  const body=JSON.parse(h.sent.find(m=>m.url.endsWith('/start')).body);
  assert.equal(body.materials.length,5);assert.deepEqual(body.materials.map(r=>r.local_id),['1','2','3','4','5']);
});
test('real panel script: 42 same-name identities split into 40+2 without losing snapshot',async()=>{
  const h=panelHarness();await h.ready();seedXmp(h,xmpRows(42));await h.run('resolveMaterials()');h.node('confirmMaterials').checked=true;
  await h.run('startViaAuthStream(urlBoxPending())');
  const starts=h.sent.filter(m=>m.url.endsWith('/start')).map(m=>JSON.parse(m.body));
  assert.deepEqual(starts.map(b=>b.materials.length),[40,2]);
  assert.equal(new Set(starts.flatMap(b=>b.materials.map(r=>r.local_id))).size,42);
  assert.ok(starts.every(b=>b.materials.every(r=>r.original_filename==='同名.mp4')));
});
test('real panel script: interrupted XMP queue persists complete remaining identities',async()=>{
  const h=panelHarness();await h.ready();seedXmp(h,xmpRows(42));await h.run('resolveMaterials()');
  h.run(`const originalStart=api; let xmpStarts=0;api=async(path,init)=>{if(path==='/start' && ++xmpStarts===2) throw new Error('TEST permanent rejection');return originalStart(path,init);}`);
  await assert.rejects(h.run('startViaAuthStream(urlBoxPending())'),/TEST permanent/);
  const queue=Object.entries(h.storage.data).find(([key])=>key.startsWith('evr_submit_queue_v1:'))[1];
  assert.equal(queue.remaining.length,2);assert.deepEqual(queue.materials.map(r=>r.local_id),['41','42']);
  assert.ok(queue.materials.every(r=>r.md5_file_id && r.metadata_scope && r.original_filename));
});
test('real panel script: queue resume rotates URLs, preserves Local IDs, requires fresh confirmation',async()=>{
  const h=panelHarness();await h.ready();const old=xmpRows(2);const current=old.map(r=>({...r,video_url:r.video_url+'?new=1'}));
  h.context.savedXmp={remaining:old.map(r=>r.video_url),materials:old,service:BASE};h.context.xmpResponse=()=>({items:current});
  await h.run('restoreMaterials(savedXmp)');
  assert.deepEqual([...h.context.savedXmp.remaining],current.map(r=>r.video_url));
  assert.deepEqual(Array.from(h.context.savedXmp.materials,r=>r.local_id),['1','2']);
  assert.equal(h.node('confirmMaterials').checked,false);
  assert.throws(()=>h.run('ensureMaterialConfirmation()'),/核对/);
});
test('real panel script: unavailable broker keeps captured identities and cannot fall back to uploads',async()=>{
  const h=panelHarness();await h.ready();seedXmp(h,xmpRows(5));h.context.xmpResponse=null;
  await h.run('resolveMaterials()');assert.equal(h.run('xmpMaterials.size'),5);
  assert.equal(h.run('[...xmpMaterials.values()].filter(r=>r.url_status==="ready").length'),0);
  h.node('confirmMaterials').checked=true;await h.node('btnStart').listeners.click();
  assert.equal(h.sent.filter(m=>m.url.endsWith('/start')).length,0);
  assert.match(h.node('banner').textContent,/身份/);
});
test('real panel script: direct XMP paste/start cannot label an unknown CDN hash as original name',async()=>{
 const h=panelHarness();await h.ready();h.node('urlBox').value=url(1);h.run("pagePlatform='xmp'");
 await h.node('btnStart').listeners.click();
 assert.equal(h.sent.filter(m=>m.url.endsWith('/start')).length,0);
 assert.equal(h.run('[...xmpMaterials.values()][0].original_filename'),null);
 assert.equal(h.run('[...xmpMaterials.values()][0].local_id'),null);
});
test('real panel script: adding authoritative Local ID resolves an unknown URL without guessing',async()=>{
 const h=panelHarness();await h.ready();h.run("pagePlatform='xmp'");await h.run(`importRemoteUrls([${JSON.stringify(url(1))}],'链接')`);
 assert.equal(h.run('xmpMaterials.size'),1);seedXmp(h,xmpRows(1));await h.run('resolveMaterials()');
 assert.equal(h.run('xmpMaterials.size'),1);assert.equal(h.run('[...xmpMaterials.values()][0].local_id'),'1');
});


test("EVA catalog inbox auto-populates the panel across tabs without paid /start", async () => {
  const shared = memory();
  const inbox = Catalog.createStore(shared);
  await inbox.importCsv([
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    "42338056,切片-29.mp4,切片,112233,方某,,2026-10-24,https://cdn.example/video/42338056.mp4"
  ].join("\n"));
  const xmpTab = panelHarness(shared);
  await xmpTab.ready();
  await xmpTab.run("loadCatalogInbox()");
  assert.match(xmpTab.node("urlBox").value, /42338056\.mp4/);
  assert.match(xmpTab.node("catalogImportInfo").textContent, /EVA 原始导入 1 条 · 当前未提交队列 1 条/);
  assert.match(xmpTab.node("catalogPendingCount").textContent, /1 条/);
  assert.doesNotMatch(xmpTab.run("items.join('|')"), /Local ID 42338056/); // no duplicate list
  assert.equal(xmpTab.sent.filter(call => call.url.endsWith("/start")).length, 0);
  // Opening a different tab/panel reads the same chrome.storage.local contents.
  const anotherTab = panelHarness(shared);
  await anotherTab.ready();
  await anotherTab.run("loadCatalogInbox()");
  assert.match(anotherTab.node("urlBox").value, /42338056\.mp4/);
  assert.equal(anotherTab.sent.filter(call => call.url.endsWith("/start")).length, 0);
});


test("EVA import background accepts configured XMP page but rejects foreign origins", async () => {
  const h = backgroundHarness();
  await h.ready();
  const csv = [
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    "42338056,切片29.mp4,切片,112233,方某,,2026-10-24,https://cdn.example/video/42338056.mp4"
  ].join("\n");
  const fromEva = { tab: { url: "http://127.0.0.1:5173/tools/xmp-creative" } };
  const accepted = await h.send({type:"EVR_CATALOG_IMPORT", csv}, fromEva);
  assert.equal(accepted.ok, true, JSON.stringify(accepted));
  assert.equal(accepted.data.added, 1);
  const repeat = await h.send({type:"EVR_CATALOG_IMPORT", csv}, fromEva);
  assert.equal(repeat.data.added, 0);
  const forbidden = await h.send({type:"EVR_CATALOG_IMPORT", csv},
    {tab:{url:"https://attacker.example/tools/xmp-creative"}});
  assert.equal(forbidden.ok, false);
  assert.match(forbidden.error, /仅允许/);
  assert.equal(h.storage.data[Catalog.KEY].items.length, 1);
});


test("manual Local ID resolves exact video URL from the already-imported EVA CSV, without XMP POST", async () => {
  const storage = memory();
  const inbox = Catalog.createStore(storage);
  await inbox.importCsv([
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    "42338056,切片29.mp4,切片,11122,方,,2026-10-24,https://cdn.example/42338056.mp4"
  ].join("\n"));
  const h = panelHarness(storage); await h.ready();
  await h.run('resolveCentralLocalIds(["42338056"])');
  const material = h.run('xmpMaterials.get("xmp:42338056")');
  assert.equal(material.local_id, "42338056");
  assert.equal(material.video_url, "https://cdn.example/42338056.mp4");
  assert.equal(material.original_filename, "切片29.mp4");
  assert.equal(material.metadata_source, "central_catalog");
  assert.equal(material.url_status, "unverified");
  assert.equal(material.md5_file_id, null);
  assert.match(h.node("materialRows").textContent || h.node("banner").textContent, /中央素材已匹配/);
  assert.equal(h.sent.filter(m => m.url.includes("/materials/resolve")).length, 0);
  assert.equal(h.sent.filter(m => m.url.endsWith("/start")).length, 0);
});

test("manual Local ID missing from imported CSV queries central GET (not old official POST)", async () => {
  const h=panelHarness(); await h.ready();
  h.context.catalogResponse=()=>({ok:true,items:[{
    local_id:"42338056",original_filename:"从中央库查得-切片29.mp4",
    video_url:"https://cdn.example/42338056.mp4",metadata_source:"central_catalog"
  }]});
  await h.run('resolveCentralLocalIds(["42338056"])');
  const requests=h.sent.filter(m=>m.url.includes("/catalog/resolve"));
  assert.equal(requests.length,1);
  assert.equal(requests[0].method,"GET");
  assert.equal(h.run('xmpMaterials.get("xmp:42338056").url_status'), "unverified");
  assert.equal(h.sent.filter(m=>m.url.includes("/materials/resolve")).length,0);
  assert.equal(h.sent.filter(m=>m.url.endsWith("/start")).length,0);
});


test("YouTube V1.0 selector persists in Chrome storage and submits no paid job to legacy backend", async () => {
  const shared=memory();
  const first=panelHarness(shared); await first.ready();
  first.node("violRegion").value="youtube_channel";
  assert.equal(first.run("reviewOptionsPayload().viol_region"), "youtube_channel");
  first.node("violRegion").listeners.change();
  await first.ready();
  assert.equal(shared.data.evr_viol_region_v1, "youtube_channel");
  first.node("urlBox").value=url(1);
  await first.node("btnStart").listeners.click();
  assert.equal(first.sent.filter(m=>m.url.endsWith("/start")).length, 0);
  assert.equal(first.run("youtubeBackendSupported"), false);
  const second=panelHarness(memory(shared.data));await second.ready();
  assert.equal(second.node("violRegion").value,"youtube_channel");
  assert.equal(second.run("reviewOptionsPayload().viol_region"),"youtube_channel");
});

test("YouTube V1.0 region survives persisted paused-job options", async () => {
  const h=panelHarness();await h.ready();
  h.node("violRegion").value="youtube_channel";
  assert.equal(h.run("reviewOptionsPayload().viol_region"),"youtube_channel");
  await h.run('saveSubmitQueue({service:serviceScope,remaining:["https://example.test/a.mp4"],total:1,options:reviewOptionsPayload()})');
  const queue=await h.run('loadSubmitQueue()');
  assert.equal(queue.options.viol_region, "youtube_channel");
});


test("unified clear removes EVA inbox, URLs, stale Local IDs and paused queue but preserves review history", async () => {
  const shared=memory({evr_audit_history_v1:[{job_id:"historical"}],unrelated:"unchanged"});
  const inbox=Catalog.createStore(shared);
  const content=[
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    "42338056,切片29.mp4,切片,11122,方,,2026-10-24,https://cdn.example/42338056.mp4",
  ].join("\n");
  await inbox.importCsv(content);
  const h=panelHarness(shared); await h.ready();
  await h.run("loadCatalogInbox({force:true})");
  h.node("urlBox").value += "\nhttps://cdn.example/manual.mp4";
  await h.run('storeMaterial({platform:"xmp",local_id:"42338056",video_url:"https://cdn.example/42338056.mp4",original_filename:"切片29.mp4",url_status:"unverified",metadata_source:"central_catalog"})');
  h.run('items.push("EVA中央素材 · Local ID 42338056 · 切片29.mp4","本地 · other.mp4")');
  await h.run('saveSubmitQueue({service:serviceScope,remaining:["https://cdn.example/42338056.mp4"],total:1})');
  assert.equal(h.run("xmpMaterials.size"),1);
  assert.equal((await inbox.snapshot()).items.length,1);
  assert.equal(await h.run("clearCurrentPendingReview()"),true);
  assert.equal((await inbox.snapshot()).items.length,0);
  assert.equal(h.node("urlBox").value,"");
  assert.equal(h.run("xmpMaterials.size"),0);
  assert.equal(h.run("items.length"),0);
  assert.equal(h.node("catalogPendingCount").textContent,"0 条");
  assert.equal(h.run("catalogInboxRows.length"),0);
  assert.equal(await h.run("loadSubmitQueue()"),null);
  assert.deepEqual(shared.data.evr_audit_history_v1,[{job_id:"historical"}]);
  assert.equal(shared.data.unrelated,"unchanged");
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
  // Close/re-open sees no zombie CSV records or resurrected pending links.
  const next=panelHarness(shared);await next.ready();
  await next.run("loadCatalogInbox({force:true})");
  assert.equal(next.node("urlBox").value,"");
  assert.equal(next.node("catalogPendingCount").textContent,"0 条");
});

test("manually removing URL removes its stale XMP material association", async () => {
  const h=panelHarness();await h.ready();
  h.node("urlBox").value="https://cdn.example/manual.mp4";
  await h.run('storeMaterial({platform:"xmp",local_id:"42338056",video_url:"https://cdn.example/manual.mp4",url_status:"unverified",metadata_source:"central_catalog"})');
  assert.equal(h.run("xmpMaterials.size"),1);
  h.node("urlBox").value="";
  h.node("urlBox").listeners.input();
  assert.equal(h.run("xmpMaterials.size"),0);
  assert.equal(h.node("catalogPendingCount").textContent,"0 条");
});

test("help question popup opens and closes on explicit click", async () => {
  const h=panelHarness();await h.ready();
  h.node("catalogHelpPopup").hidden=true;
  h.node("catalogHelpToggle").listeners.click({stopPropagation(){}});
  assert.equal(h.node("catalogHelpPopup").hidden,false);
  h.context.document.listeners.pointerdown({target:h.node("outside")});
  assert.equal(h.node("catalogHelpPopup").hidden,true);
  h.node("catalogHelpToggle").listeners.click({stopPropagation(){}});
  assert.equal(h.node("catalogHelpPopup").hidden,false);
  h.context.document.listeners.keydown({key:"Escape"});
  assert.equal(h.node("catalogHelpPopup").hidden,true);
});

test("rule help popup toggles, closes outside/Esc, and leaves review policy unchanged", async () => {
  const h=panelHarness();await h.ready();
  h.node("ruleHelpPopup").hidden=true;
  h.node("catalogHelpPopup").hidden=true;
  h.node("violRegion").value="youtube_channel";
  h.node("ruleHelpToggle").listeners.click({stopPropagation(){}});
  assert.equal(h.node("ruleHelpPopup").hidden,false);
  assert.equal(h.node("violRegion").value,"youtube_channel");
  h.context.document.listeners.pointerdown({target:h.node("outside")});
  assert.equal(h.node("ruleHelpPopup").hidden,true);
  h.node("ruleHelpToggle").listeners.click({stopPropagation(){}});
  assert.equal(h.node("ruleHelpPopup").hidden,false);
  h.context.document.listeners.keydown({key:"Escape"});
  assert.equal(h.node("ruleHelpPopup").hidden,true);
  h.node("ruleHelpToggle").listeners.click({stopPropagation(){}});
  h.node("catalogHelpToggle").listeners.click({stopPropagation(){}});
  assert.equal(h.node("ruleHelpPopup").hidden,true);
  assert.equal(h.node("catalogHelpPopup").hidden,false);
});

test("refresh restores current persisted EVA candidate links without submitting a review", async () => {
  const storage=memory();
  const h=panelHarness(storage);await h.ready();
  const inbox=Catalog.createStore(storage);
  await inbox.importCsv([
    "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
    "42338056,切片29.mp4,切片,11122,方,,2026-10-24,https://cdn.example/42338056.mp4",
  ].join("\n"));
  await h.run("loadCatalogInbox({force:true})");
  assert.match(h.node("urlBox").value,/42338056.mp4/);
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});

test("central catalog candidate report creates local URL-only completion, never official XMP identity", async () => {
  const v = "vr2:" + "a".repeat(64);
  const row = name => [name,"OK","", "已完成",v,"url:"+ "f".repeat(64),"42502770",name,"central_catalog","candidate_unverified"];
  const head = ["文件名","总体判定","备注/错误","审核状态","审核版本","素材键","Local ID","原始文件名","元数据来源","身份核验"];
  const list = [{url:url(1),reportName:"clip1.mp4",review_version:v}];
  const valid = C.completedEntries({entries:list},detail(1),[{ok:true,truncated:false,headers:head,rows:[row("clip1.mp4")]}]);
  assert.equal(valid.length,1);
  assert.deepEqual(JSON.parse(C.completionKey(valid[0])),["url",url(1),v]);
  assert.equal(C.completedEntries({entries:list},detail(1),[{ok:true,truncated:false,headers:head,rows:[row("clip1.mp4").map((x,i)=>i===9?"xmp_api":x)]}]).length,0);
  assert.equal(C.completedEntries({entries:list},detail(1),[{ok:true,truncated:false,headers:head,rows:[row("wrong-name.mp4")]}]).length,0);
  const clone=[{url:url(1),reportName:"clip1.mp4",review_version:v},{url:url(2),reportName:"clip1.mp4",review_version:v}];
  assert.equal(C.completedEntries({entries:clone},detail(2),[{ok:true,truncated:false,headers:head,rows:[row("clip1.mp4"),row("clip1.mp4")]}]).length,0);
});
test("partial report indexes only completed candidate rows", () => {
  const v="vr2:"+"a".repeat(64),head=["文件名","总体判定","备注/错误","审核状态","审核版本","素材键","Local ID","原始文件名","元数据来源","身份核验"];
  const list=[{url:url(1),reportName:"a.mp4",review_version:v},{url:url(2),reportName:"b.mp4",review_version:v}];
  const row=(name,id,valid)=>[name,valid?"OK":"需复核","",valid?"已完成":"未完成",v,"url:"+ "f".repeat(64),id,name,"central_catalog","candidate_unverified"];
  assert.deepEqual(C.completedEntries({entries:list},detail(2,"partial"),[{ok:true,truncated:false,headers:head,rows:[row("a.mp4","42502770",true),row("b.mp4","42502771",false)]}]).map(x=>x.url),[url(1)]);
});
test("reopen zero-evidence jobs only once, re-read report without new model start", async () => {
  const storage=memory(), store=testStore(storage),v="vr2:"+"a".repeat(64);
  const entry={url:url(1),reportName:"clip1.mp4",review_version:v};
  await store.register(BASE,"old-report",[entry]);
  await store.finish(BASE,"old-report",[],detail(1,"success"));
  assert.equal(await store.reopenZeroEvidence(BASE),1);
  assert.equal(await store.reopenZeroEvidence(BASE),0);
  const head=["文件名","总体判定","备注/错误","审核状态","审核版本","素材键","Local ID","原始文件名","元数据来源","身份核验"];
  let requests=0;
  await C.createTracker(store,async(_,path)=>{
    requests++;
    if(path.includes("preview"))return {ok:true,truncated:false,headers:head,rows:[["clip1.mp4","OK","","已完成",v,"url:"+ "f".repeat(64),"42502770","clip1.mp4","central_catalog","candidate_unverified"]]};
    return detail(1,"success");
  })();
  assert.equal(requests,2);
  assert.equal((await store.filter(BASE,[url(1)],true,[entry],v)).skipped,1);
  assert.equal(await store.reopenZeroEvidence(BASE),0);
});
test("queue capacity waits for existing jobs without opening another paid /start",async()=>{
  const h=panelHarness();await h.ready();
  h.run('let slotPolls=0;api=async path=>({status:++slotPolls===4?"success":"running"});sleep=async()=>{};');
  const active=["a","b","c","d"];
  h.context.__running=active;
  await h.run('waitForReviewSlot(__running,4)');
  assert.equal(active.length,3);
  assert.equal(h.sent.filter(req=>req.url.endsWith("/start")).length,0);
});

test("status polling tolerates one 10-second timeout without retrying paid submission", async () => {
  const h=panelHarness();await h.ready();
  h.run('let checks=0;api=async path=>{checks++;if(!path.endsWith("/status"))throw new Error("wrong endpoint");if(checks<=4)throw new Error("请求超时（10s）");return {status:checks===8?"success":"running"};};sleep=async()=>{};');
  const live=["first","second","third","fourth"];h.context.__jobs=live;
  await h.run("waitForReviewSlot(__jobs,4)");
  assert.equal(live.length,3);
  assert.equal(h.sent.filter(q=>q.url.endsWith("/start")).length,0);
  assert.match(h.node("banner").textContent,/等待|状态查询|正在处理|未重复开审/);
});

test("status polling fails closed after repeated GET failures and leaves paid POST untouched",async()=>{
  const h=panelHarness();await h.ready();
  h.run('api=async path=>{if(!path.endsWith("/status"))throw new Error("wrong endpoint");throw new Error("请求超时（10s）");};sleep=async()=>{};');
  const jobs=["a","b","c","d"];h.context.__jobs=jobs;
  await assert.rejects(h.run("waitForReviewSlot(__jobs,4)"),/已安全暂停/);
  assert.equal(jobs.length,4);
  assert.equal(h.sent.filter(q=>q.url.endsWith("/start")).length,0);
});

test("status polling treats permission denial as fatal and never submits paid request",async()=>{
  const h=panelHarness();await h.ready();
  h.run('api=async path=>{throw new Error("无权查看该任务资源 HTTP 403")};sleep=async()=>{};');
  const jobs=["a","b","c","d"];h.context.__jobs=jobs;
  await assert.rejects(h.run("waitForReviewSlot(__jobs,4)"),/无法确认已有审核任务状态/);
  assert.equal(jobs.length,4);
  assert.equal(h.sent.filter(q=>q.url.endsWith("/start")).length,0);
});

test("status polling URL receives same scoped guest job token as the original report", async ()=>{
  const h=backgroundHarness();await h.ready();
  assert.equal(h.context.jobIdFromPath("/jobs/abc123/status"),"abc123");
  assert.equal(h.context.jobIdFromPath("/jobs/abc123"),"abc123");
  assert.equal(h.context.jobIdFromPath("/jobs/abc123/report/preview"),"abc123");
  assert.equal(h.context.jobIdFromPath("/jobs/../../other/status"),"");
});

const bulkCsv = size => [
  "Local ID,素材名称,文件夹,folder_id,设计师,标签,创建日期,视频链接",
  ...Array.from({length:size},(_,i) =>
    String(42500000+i)+",素材"+i+".mp4,切片,1027,测试,,2026-10-27,https://cdn.example/video/"+i+".mp4")
].join("\n");
const bulkUrl = i => "https://cdn.example/video/"+i+".mp4";

test("refresh 1434 imported rows must NOT restore 320 submitted links from saved queue", async()=>{
  const storage=memory();await Catalog.createStore(storage).importCsv(bulkCsv(1434));
  const remainder=Array.from({length:1114},(_,i)=>bulkUrl(i+320));
  await storage.set({["evr_submit_queue_v1:"+BASE]:{service:BASE,remaining:remainder,total:1434,submitted:320}});
  const h=panelHarness(storage);await h.ready();
  assert.equal(h.run("urlBoxPending().length"),1114);
  await h.run("loadCatalogInbox({force:true})");
  assert.equal(h.run("urlBoxPending().length"),1114);
  assert.equal(h.node("catalogPendingCount").textContent,"1114 条");
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});

test("refresh without persisted queue excludes all old submitted jobs regardless of their completion",async()=>{
  const storage=memory();await Catalog.createStore(storage).importCsv(bulkCsv(1434));
  const cache=testStore(storage);
  for(let i=0;i<8;i++)await cache.register(BASE,"bulk"+i,
    Array.from({length:40},(_,j)=>({url:bulkUrl(i*40+j),reportName:"素材"+(i*40+j)+".mp4",review_version:"vr2:"+"a".repeat(64)})));
  const h=panelHarness(storage);await h.ready();
  assert.equal(h.run("urlBoxPending().length"),1114);
  await h.run("loadCatalogInbox({force:true})");
  assert.equal(h.run("urlBoxPending().length"),1114);
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});

test("a fully submitted original CSV remains zero pending after refresh and reopening",async()=>{
  const storage=memory();await Catalog.createStore(storage).importCsv(bulkCsv(4));
  const s=await Catalog.createStore(storage).snapshot();
  await storage.set({["evr_catalog_queue_progress_v1:"+BASE]:{
    version:1,sourceUpdatedAt:s.updated_at,sourceUrls:Array.from({length:4},(_,i)=>bulkUrl(i)),remaining:[]}});
  const h=panelHarness(storage);await h.ready();
  await h.run("loadCatalogInbox({force:true})");
  assert.equal(h.run("urlBoxPending().length"),0);
  assert.equal(h.node("catalogPendingCount").textContent,"0 条");
});

test("new CSV adds only genuinely new items; existing submitted links stay excluded",async()=>{
  const storage=memory();await Catalog.createStore(storage).importCsv(bulkCsv(4));
  const h=panelHarness(storage);await h.ready();
  h.node("urlBox").value=[bulkUrl(2),bulkUrl(3)].join("\n");
  await h.run("saveCatalogProgress(urlBoxPending())");
  await Catalog.createStore(storage).importCsv(bulkCsv(6));
  await h.run("loadCatalogInbox({force:true})");
  assert.deepEqual(h.run("urlBoxPending()"),[bulkUrl(2),bulkUrl(3),bulkUrl(4),bulkUrl(5)]);
  await h.run("loadCatalogInbox({force:true})");
  assert.equal(h.run("urlBoxPending().length"),4);
});

test("manual removal from catalog pending survives explicit refresh", async()=>{
  const storage=memory();await Catalog.createStore(storage).importCsv(bulkCsv(5));
  const h=panelHarness(storage);await h.ready();
  h.node("urlBox").value=[bulkUrl(0),bulkUrl(2),bulkUrl(4)].join("\n");
  h.node("urlBox").listeners.input();
  for(let i=0;i<5;i++)await new Promise(r=>setImmediate(r));
  await h.run("loadCatalogInbox({force:true})");
  assert.deepEqual(h.run("urlBoxPending()"),[bulkUrl(0),bulkUrl(2),bulkUrl(4)]);
  assert.equal(h.sent.filter(req=>req.url.endsWith("/start")).length,0);
});

test("new zero-remaining snapshot wins over an older stale paused queue",async()=>{
  const storage=memory();await Catalog.createStore(storage).importCsv(bulkCsv(3));
  const src=await Catalog.createStore(storage).snapshot();
  await storage.set({
    ["evr_submit_queue_v1:"+BASE]:{service:BASE,remaining:[bulkUrl(0),bulkUrl(1)],total:3,updatedAt:1},
    ["evr_catalog_queue_progress_v1:"+BASE]:{
      version:1,sourceUpdatedAt:src.updated_at,sourceUrls:[bulkUrl(0),bulkUrl(1),bulkUrl(2)],
      remaining:[],updatedAt:Date.now(),
    }
  });
  const h=panelHarness(storage);await h.ready();
  assert.equal(h.run("urlBoxPending().length"),0);
  await h.run("loadCatalogInbox({force:true})");
  assert.equal(h.run("urlBoxPending().length"),0);
});

test("progress polling timeout is nonfatal and makes no paid start call",async()=>{
  const h=panelHarness();await h.ready();
  h.run('api=async path=>{if(path.endsWith("/status")) throw new Error("请求超时（20s）"); throw new Error("unexpected detail request");}');
  await h.run('pollJob("existing1")');
  assert.match(h.node("banner").textContent,/进度同步暂时较慢/);
  assert.doesNotMatch(h.node("banner").textContent,/审核失败|请重新提交/);
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});
test("progress polling uses fast status endpoint, never full task logs while running",async()=>{
  const h=panelHarness();await h.ready();
  const calls=[];
  h.context.__pollCalls=calls;
  h.run('api=async path=>{__pollCalls.push(path);return {job_id:"existing2",status:"running"}};');
  await h.run('pollJob("existing2")');
  assert.equal(calls.length,1);
  assert.equal(calls[0],"/jobs/existing2/status");
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});
test("waiting for a slot tolerates seven transient rounds and cannot silently resubmit",async()=>{
  const h=panelHarness();await h.ready();
  h.run('let requests=0;api=async path=>{if(!path.endsWith("/status"))throw Error("unexpected endpoint");requests++;if(requests<=28)throw Error("请求超时（20s）");return {status:requests===32?"success":"running"};};sleep=async()=>{};');
  const ids=["a","b","c","d"];h.context.__slotIds=ids;
  await h.run('waitForReviewSlot(__slotIds,4)');
  assert.equal(ids.length,3);
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});
test("failed durable queue write blocks the next paid batch",async()=>{
  const h=panelHarness();await h.ready();
  h.storage.fail=true;
  await assert.rejects(h.run('saveSubmitQueue({service:serviceScope,remaining:["https://cdn.example/v.mp4"]})'),/storage unavailable/);
  assert.equal(h.sent.filter(x=>x.url.endsWith("/start")).length,0);
});
test("client review concurrency keeps one server slot free",async()=>{
  const h=panelHarness();await h.ready();
  assert.equal(h.run('reviewConcurrencyLimit'),3);
});
