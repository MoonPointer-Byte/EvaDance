const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const M=require('../material-identity.js'),C=require('../review-cache.js');
const BASE='http://127.0.0.1:5173';
const TEST_VERSION='vr2:'+'a'.repeat(64);
const material=(id,url=`https://mock.invalid/${id}.mp4`,name='同名.mp4')=>({platform:'xmp',workspace_id:null,local_id:String(id),material_id:99,md5_file_id:`md5-${id}`,asset_key:`xmp:${id}`,metadata_scope:'a'.repeat(64),original_filename:name,video_url:url,url_status:'ready',metadata_source:'xmp_api',review_version:TEST_VERSION});
const entry=r=>({...r,url:r.video_url,name:r.original_filename,reportName:r.original_filename});
function memory(){const data={evr_audit_history_v1:[{job_id:'legacy'}],evr_report_downloads_v1:{keep:true},evr_report_settings_v1:{subdir:'保留'}};return {data,async get(defaults){return structuredClone({...defaults,...data});},async set(value){Object.assign(data,structuredClone(value));}};}
const preview=(records)=>({ok:true,headers:['文件名','总体判定','备注/错误','素材键','Local ID','原始文件名','审核状态','审核版本'],rows:records.map(r=>[r.original_filename,'正常','',r.asset_key,r.local_id,r.original_filename,'已完成',TEST_VERSION])});

test('two Local IDs with the same name and URL remain two review entries',()=>{
 const rows=[material(1,'https://mock.invalid/shared.mp4'),material(2,'https://mock.invalid/shared.mp4')];
 assert.equal(M.entries(rows,[rows[0].video_url],u=>({url:u})).length,2);
});
test('out-of-order batch results match asset key and Local ID, never name/order',()=>{
 const records=[material(1),material(2)];
 const confirmed=C.completedEntries({entries:records.map(entry)},{status:'success',video_count:2},[preview([...records].reverse()),{ok:true,headers:['项目','数值'],rows:[['总集数',2]]}]);
 assert.deepEqual(confirmed.map(r=>r.local_id),['1','2']);
});
test('missing identity columns or a mixed Local ID cannot certify XMP success',()=>{
 const r=material(1),job={entries:[entry(r)]},detail={status:'success',video_count:1};
 const p=preview([r]);p.rows[0][4]='2';assert.equal(C.completedEntries(job,detail,[p]).length,0);
 assert.equal(C.completedEntries(job,detail,[{ok:true,headers:['文件名','总体判定','备注/错误'],rows:[['同名.mp4','正常','']]}]).length,0);
});
test('URL rotation retains completion; rename/content replacement does not',async()=>{
 const storage=memory(),store=C.createStore(storage),r=material(1);
 await store.register(BASE,'job',[entry(r)]);await store.finish(BASE,'job',[entry(r)],{status:'success'});
 const rotated={...r,video_url:'https://mock.invalid/new.mp4#t=2'};
 assert.equal((await store.filter(BASE,[rotated.video_url],true,[entry(rotated)])).skipped,1);
 assert.equal((await store.filter(BASE,[rotated.video_url],true,[entry({...rotated,original_filename:'新名字.mp4'})])).skipped,0);
 assert.equal((await store.filter(BASE,[rotated.video_url],true,[entry({...rotated,asset_key:'xmp:new-md5'})])).skipped,0);
 assert.equal(storage.data.evr_audit_history_v1[0].job_id,'legacy');assert.equal(storage.data.evr_report_settings_v1.subdir,'保留');assert.ok(storage.data.evr_report_downloads_v1.keep);
});
test('one shared URL is skipped only when all its Local IDs completed',async()=>{
 const store=C.createStore(memory()),a=material(1,'https://mock.invalid/shared.mp4'),b=material(2,a.video_url);
 await store.register(BASE,'job',[entry(a)]);await store.finish(BASE,'job',[entry(a)],{status:'success'});
 assert.equal((await store.filter(BASE,[a.video_url],true,[entry(a),entry(b)])).skipped,0);
});
test('legacy URL history cannot certify an XMP identity; fragments alias only names',async()=>{
 const store=C.createStore(memory()),r=material(1);
 await store.register(BASE,'old',[{url:r.video_url,reportName:'同名.mp4'}]);await store.finish(BASE,'old',[{url:r.video_url}],{status:'success'});
 assert.equal((await store.filter(BASE,[r.video_url],true,[entry(r)])).skipped,0);
 const names=new Map();C.rememberName(names,r.video_url+'#t=2','原名.mp4');assert.equal(C.lookupName(names,r.video_url),'原名.mp4');
 assert.notEqual(M.canonical(r.video_url+'?token=a'),M.canonical(r.video_url+'?token=b'));
});

const playwright=require(process.env.EVA_PLAYWRIGHT_MODULE || path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
let browser,page;test.before(async()=>{browser=await playwright.chromium.launch({executablePath:process.env.EVA_CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});page=await browser.newPage();await page.route('**/*',route=>route.abort());});test.after(async()=>{await browser?.close();});
function table(count=5,{custom=false,selected=5}={}){
 return `<p>已选 ${selected} 个</p><table><thead><tr><th><input type=checkbox checked></th><th>Local ID</th><th>名称</th><th>设计师</th></tr></thead><tbody>${Array.from({length:count},(_,i)=>`<tr data-row-key='WRONG-${i}'><td>${custom?'<label class="el-checkbox is-checked"><input type=checkbox></label>':'<input type=checkbox checked>'}</td><td>${34187680+i}</td><td><span title="${i<2?'同名.mp4':`AI短剧_第${i}集.mp4`}">${i<2?'同名.mp4':`AI短剧_第${i}集.mp4`}</span><img src="https://mock.invalid/poster.jpg"></td><td>不是素材名.mp4</td></tr>`).join('')}<tr class="current-row active"><td><input type=checkbox></td><td>99999999</td><td>未选中.mp4</td></tr></tbody></table><video src="https://mock.invalid/unrelated.mp4"></video>`;
}
async function capture(html){await page.setContent(html);await page.addScriptTag({path:path.join(__dirname,'../material-identity.js')});return page.evaluate(()=>MaterialIdentity.capture(document));}
test('real Chrome DOM: five selected rows without URLs preserve all IDs and filenames',async()=>{
 const r=await capture(table());assert.equal(r.items.length,5);assert.ok(r.items.every(r=>r.video_url===null));assert.equal(r.items[0].local_id,'34187680');assert.equal(r.items[0].original_filename,'同名.mp4');assert.equal(r.items[1].original_filename,'同名.mp4');assert.equal(r.items[0].workspace_id,null);assert.ok(!r.items.some(r=>r.local_id==='99999999'));
});
test('real Chrome DOM: custom checkbox is selected, hovered row/header is excluded',async()=>{const r=await capture(table(2,{custom:true,selected:2}));assert.equal(r.items.length,2);});
test('real Chrome DOM: virtual/cross-page selection is explicitly bounded to loaded rows',async()=>{const r=await capture(table(2,{selected:5}));assert.equal(r.selectionInfo.reported,5);assert.equal(r.selectionInfo.visible,2);assert.match(r.selectionInfo.message,/已阻止提交/);});
test('real Chrome DOM: row-key/filename/order never becomes a missing Local ID',async()=>{const r=await capture(table(1,{selected:1}).replace('<td>34187680</td>','<td>—</td>'));assert.equal(r.items[0].local_id,null);assert.equal(r.items[0].video_url,null);});
test('real Chrome DOM: row-specific URL strips fragment but cannot attach unrelated player',async()=>{
 const r=await capture(table(1,{selected:1}).replace('<td>设计师</td>','<td>设计师</td>').replace('<td>不是素材名.mp4</td>','<td><a href="https://mock.invalid/video.mp4?token=a#t=3">下载</a></td>'));
 assert.equal(r.items[0].video_url,'https://mock.invalid/video.mp4?token=a');assert.equal(r.items[0].url_status,'unverified');
});
test('real Chrome DOM: generic non-XMP pages are left to existing ordinary-video flow',async()=>{const r=await capture('<video src="https://mock.invalid/normal.mp4"></video>');assert.equal(r.recognized,false);});
test('real Chrome panel DOM: capture → mocked API → identity preview → confirmation → submit',async()=>{
 const html=fs.readFileSync(path.join(__dirname,'../panel.html'),'utf8').replace(/<script[^>]*>[\s\S]*?<\/script>/g,'');
 await page.setContent(html);
 await page.addStyleTag({path:path.join(__dirname,'../panel.css')});
 await page.addScriptTag({path:path.join(__dirname,'../catalog-import.js')});
 await page.addScriptTag({path:path.join(__dirname,'../review-cache.js')});
 await page.addScriptTag({path:path.join(__dirname,'../material-identity.js')});
 await page.evaluate((records)=>{
   const data={}; const storage={async get(defaults){return structuredClone({...defaults,...data});},async set(v){Object.assign(data,structuredClone(v));},async remove(k){delete data[k];}};
   const store=ReviewCache.createStore(storage);globalThis.testStarts=[];
   globalThis.chrome={storage:{local:storage,sync:{async get(defaults){return {...defaults,baseUrl:'http://127.0.0.1:5173'};}},onChanged:{addListener(){}}},runtime:{lastError:null,sendMessage(msg,cb){
     if(msg.type==='EVR_REVIEW_CACHE'){
       const call=msg.action==='filter' ? store.filter(msg.base,msg.urls,msg.enabled,msg.entries,msg.reviewVersion) : msg.action==='snapshot' ? store.read() : store.resume(msg.base);
       call.then(data=>cb({ok:true,data}));return;
     }
     if(msg.type==='EVR_COLLECT_AUTH'){cb({ok:true,referer:'https://mock.invalid/xmp'});return;}
     if(msg.type==='EVR_API_FETCH'){
       if(msg.url.includes('/materials/resolve')){cb({ok:true,status:200,data:{items:records}});return;}
       if(msg.url.endsWith('/policy')){cb({ok:true,status:200,data:{review_version:'vr2:'+'a'.repeat(64),protocol_version:2}});return;}
       if(msg.url.endsWith('/start')){const body=JSON.parse(msg.body);testStarts.push(body);cb({ok:true,status:200,data:{job_id:'TEST-browser-job',materials:body.materials}});return;}
       cb({ok:true,status:200,data:msg.url.includes('/meta') ? {has_api_key:true,protocol_version:2,supported_viol_regions:['general']} : {status:'running',report_paths:[]}});return;
     }
     cb({ok:false,error:'TEST optional download settings unavailable'});
   }}};
   window.addEventListener('message',ev=>{
     if(ev.data.type==='EVR_REQUEST_COLLECT') window.postMessage({type:'EVR_COLLECTED',requestId:ev.data.requestId,items:records.map(r=>({...r,video_url:null,url:null,url_status:'missing',metadata_source:'xmp_page'})),urls:[],selectionInfo:{message:'当前DOM五个选中素材'}},'*');
   });
 },Array.from({length:5},(_,i)=>material(34187680+i)));
 await page.addScriptTag({path:path.join(__dirname,'../panel.js')});
 await page.locator('#btnGrab').click();
 await page.waitForFunction(()=>document.querySelectorAll('#materialRows > div').length===5 && document.getElementById('materialRows').textContent.includes('身份已核验'));
 assert.match(await page.locator('#materialRows').textContent(),/同名.mp4身份已核验Local ID：34187680/);
 await page.locator('#btnStart').click();assert.equal(await page.evaluate(()=>testStarts.length),0);
 assert.match(await page.locator('#banner').textContent(),/核对/);
 if(process.env.EVA_TEST_ARTIFACT_DIR) {fs.mkdirSync(process.env.EVA_TEST_ARTIFACT_DIR,{recursive:true});await page.setViewportSize({width:440,height:1000});await page.screenshot({path:path.join(process.env.EVA_TEST_ARTIFACT_DIR,'素材身份预览_离线模拟.png'),fullPage:true});}
 await page.locator('#confirmMaterials').check();
 await page.locator('#btnStart').click();await page.waitForFunction(()=>testStarts.length===1);
 assert.equal(await page.evaluate(()=>testStarts[0].materials.length),5);
 assert.deepEqual(await page.evaluate(()=>testStarts[0].materials.map(r=>r.local_id)),['34187680','34187681','34187682','34187683','34187684']);
});
test('real Chrome DOM: split Element header/body uses only its own semantic wrapper',async()=>{
 const html=table(5).replace('<table>','<div class="el-table"><table class="el-table__header">').replace('</thead><tbody>','</thead></table><table class="el-table__body"><tbody>').replace('</tbody></table>','</tbody></table></div>');
 const r=await capture(html);assert.equal(r.items.length,5);assert.equal(r.items[0].local_id,'34187680');
});
test('real Chrome DOM: unrelated header table is never joined to unlabeled checked rows',async()=>{
 const html='<table><thead><tr><th>Local ID</th><th>名称</th></tr></thead></table><table><tbody><tr><td><input type=checkbox checked>34187680</td><td>其他.mp4</td></tr></tbody></table>';
 const r=await capture(html);assert.equal(r.items.length,0);
});
