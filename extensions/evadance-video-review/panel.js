const DEFAULT_BASE = "http://127.0.0.1:8000";

const el = {
  banner: document.getElementById("banner"),
  catalogImportInfo: document.getElementById("catalogImportInfo"),
  catalogImportDetails: document.getElementById("catalogImportDetails"),
  catalogImportClear: document.getElementById("catalogImportClear"),
  catalogRefresh: document.getElementById("catalogRefresh"),
  catalogHelpToggle: document.getElementById("catalogHelpToggle"),
  catalogHelpPopup: document.getElementById("catalogHelpPopup"),
  ruleHelpToggle: document.getElementById("ruleHelpToggle"),
  ruleHelpPopup: document.getElementById("ruleHelpPopup"),
  catalogPendingCount: document.getElementById("catalogPendingCount"),
  pendingListDetails: document.getElementById("pendingListDetails"),
  pendingListSummary: document.getElementById("pendingListSummary"),
  pendingListItems: document.getElementById("pendingListItems"),
  drop: document.getElementById("drop"),
  file: document.getElementById("file"),
  fileList: document.getElementById("fileList"),
  urlBox: document.getElementById("urlBox"),
  btnGrab: document.getElementById("btnGrab"),
  btnCsvNames: document.getElementById("btnCsvNames"),
  btnCsvQueue: document.getElementById("btnCsvQueue"),
  csvFile: document.getElementById("csvFile"),
  csvHint: document.getElementById("csvHint"),
  mode: document.getElementById("mode"),
  lang: document.getElementById("lang"),
  blooper: document.getElementById("blooper"),
  cncheck: document.getElementById("cncheck"),
  stylecheck: document.getElementById("stylecheck"),
  contcheck: document.getElementById("contcheck"),
  violcheck: document.getElementById("violcheck"),
  violRegion: document.getElementById("violRegion"),
  btnStart: document.getElementById("btnStart"),
  btnStop: document.getElementById("btnStop"),
  btnReport: document.getElementById("btnReport"),
  btnClose: document.getElementById("btnClose"),
  tabInput: document.getElementById("tabInput"),
  tabResult: document.getElementById("tabResult"),
  inputPane: document.getElementById("inputPane"),
  resultPane: document.getElementById("resultPane"),
  resultMeta: document.getElementById("resultMeta"),
  resultView: document.getElementById("resultView"),
  btnReportAll: document.getElementById("btnReportAll"),
  historyList: document.getElementById("historyList"),
  skipReviewed: document.getElementById("skipReviewed"),
  reviewStats: document.getElementById("reviewStats"),
  reviewWarning: document.getElementById("reviewWarning"),
  clearReviewed: document.getElementById("clearReviewed"),
  btnReportSaveAs: document.getElementById("btnReportSaveAs"),
  btnReportShow: document.getElementById("btnReportShow"),
  reportSelect: document.getElementById("reportSelect"),
  downloadStatus: document.getElementById("downloadStatus"),
  reportSubdir: document.getElementById("reportSubdir"),
  reportSaveAs: document.getElementById("reportSaveAs"),
  reportAuto: document.getElementById("reportAuto"),
  saveReportSettings: document.getElementById("saveReportSettings"),
};

const HISTORY_KEY = "evr_audit_history_v1";
const EVA_AUTO_SAVE_KEY = "evr_auto_save_to_eva_v1";
const QUEUE_KEY = "evr_submit_queue_v1";
const CATALOG_PROGRESS_KEY = "evr_catalog_queue_progress_v1";
const catalogInbox = EvrCatalogImport.createStore(chrome.storage.local);
let lastCatalogInboxFingerprint = "";
let catalogInboxRows = [];
let catalogInboxUpdatedAt = 0;
let clearingPendingQueue = false;

let baseUrl = DEFAULT_BASE;
let serviceScope = DEFAULT_BASE;
let dedupeStatsGeneration = 0;
let submitBusy = false;
let settingsReady = false;
let reviewVersion = null;
let serverOwnedQueueSupported = false;
const SERVER_BATCH_RECEIPT_KEY = "evr_server_batch_receipts_v1";
let selectionIncomplete = false;
const operationJobs = new Set();
let operationStats = null;
let operationSummary = "";
let trackingWarning = "";
// If history is inaccessible, do not offer a paid re-review as a silent fallback.
let reviewCacheFailure = null;
let modelApiReady = null;
let youtubeBackendSupported = false;
let catalogCandidateBackendSupported = false;
let reviewConcurrencyLimit = 3;
const VIOL_REGION_STORAGE_KEY = "evr_viol_region_v1";
const VALID_VIOL_REGIONS = new Set(["general", "low", "high", "metap", "youtube_channel"]);
function selectedViolRegion() {
  const v = el.violRegion?.value || "general";
  return VALID_VIOL_REGIONS.has(v) ? v : "general";
}
let pageLinkOnlyReview = false;
function verifiedPreviewLinks() {
  if(selectionIncomplete || !xmpMaterials.size) return null;
  const entries=[...xmpMaterials.values()];
  const urls=new Set();
  for (const entry of entries) {
    const page=entry.page_candidate || entry;
    const url=page.video_url || entry.video_url;
    const src=page.url_source || entry.url_source;
    const localId=String(entry.local_id || '');
    if (!/^\d+$/.test(localId) || !entry.original_filename || !url || !['preview_player','row_url'].includes(src)) return null;
    if (src==='preview_player' && String(page.preview_evidence?.local_id || '')!==localId) return null;
    let u;
    try {u=new URL(url);}catch {return null;}
    if (u.protocol!=='https:' || !/(^|\.)mobvista\.com$/i.test(u.hostname) || !/^\/video\//.test(u.pathname) || !/\.(mp4|mov|m4v|webm)$/i.test(u.pathname)) return null;
    const key=MaterialIdentity.canonical(url);
    if (urls.has(key)) return null; // Two Local IDs must not collapse into one paid URL job.
    urls.add(key);
  }
  return entries;
}
function explainExtensionError(err) {
  const message = String(err?.message || err || "插件连接失败");
  return /Extension context invalidated|context invalidated|receiving end does not exist/i.test(message)
    ? "插件已更新或失去连接，请刷新 XMP 页面后重新打开插件（设置和历史仍保留）"
    : message;
}

function reviewMessage(action, extra = {}) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage({ type: "EVR_REVIEW_CACHE", action, base: serviceScope, ...extra }, response => {
      if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
      if (!response?.ok) return reject(new Error(response?.error || "本机已质检记录无法读取"));
      resolve(response.data);
    });
  });
}

function reviewWarning(message = "") {
  const text = [message, trackingWarning].filter(Boolean).join("；");
  el.reviewWarning.textContent = text;
  el.reviewWarning.hidden = !text;
}

async function filterReviewed(urls, { stats = true, entries = null, strict = false } = {}) {
  const generation = ++dedupeStatsGeneration;
  let result;
  try {
    const candidates = entries || reviewEntries(urls);
    result = await reviewMessage("filter", { urls, entries: candidates, enabled: el.skipReviewed.checked, reviewVersion });
    const official = candidates.filter(r =>
      r.platform === 'xmp' && ['xmp_api','sync_cache'].includes(r.metadata_source) &&
      r.metadata_scope && r.local_id && r.md5_file_id);
    // Central registry is authoritative across colleagues. If unavailable,
    // do not silently start a possibly duplicate paid XMP review.
    if (official.length && reviewVersion) {
      const resultCentral = await api('/quality/status', {
        base: baseUrl, json: { materials: official, review_version: reviewVersion }, timeoutMs: 12000
      });
      if (resultCentral.registry_enabled !== true) {
        // A local-only development build must keep the proven 1.13.7 workflow
        // until the shared registry migration is independently validated.
        trackingWarning = '公司级质检历史尚未启用：本次继续使用本机已质检记录，无法保证跨电脑去重';
      } else {
      const identity = m => JSON.stringify([String(m.metadata_scope), String(m.local_id)]);
      const completed = new Set((resultCentral.completed || []).map(identity));
      const busy = new Set((resultCentral.pending || []).map(identity));
      const byUrl = new Map(official.map(m => [MaterialIdentity.canonical(m.url || m.video_url), identity(m)]));
      const all = ReviewCache.unique(urls);
      if (el.skipReviewed.checked) {
        const doneUrls = new Set(all.filter(u => completed.has(byUrl.get(MaterialIdentity.canonical(u)))));
        result.urls = result.urls.filter(u => !doneUrls.has(u));
        result.known = result.total - result.urls.length;
        result.skipped = result.known;
      }
      result.pending = Math.max(Number(result.pending || 0),
        all.filter(u => busy.has(byUrl.get(MaterialIdentity.canonical(u)))).length);
      }
    }
    reviewCacheFailure = null;
    refreshStartButton();
    if (generation === dedupeStatsGeneration) reviewWarning(result.unconfirmed ? `${result.unconfirmed} 条旧记录保留为待确认，不自动跳过` : '');
  } catch (e) {
    const reason = explainExtensionError(e);
    reviewCacheFailure = reason;
    refreshStartButton();
    if (generation === dedupeStatsGeneration) reviewWarning(`${reason}；历史不可用，已暂停审核以避免重复付费。`);
    if (strict) throw new Error(`历史已质检状态无法确认：${reason}。本次没有提交审核。`);
    const all = ReviewCache.unique(urls);
    result = { total: all.length, known: 0, skipped: 0, urls: all, unavailable: true };
  }
  if (stats && generation === dedupeStatsGeneration) {
    const shown = submitBusy && operationStats ? operationStats : result;
    const completedSummary = !submitBusy && !result.total && Boolean(operationSummary);
    const pending = document.getElementById("reviewStatsPending");
    const known = document.getElementById("reviewStatsKnown");
    const summary = document.getElementById("reviewStatsSummary");
    pending.hidden = completedSummary;
    known.hidden = completedSummary;
    summary.hidden = !completedSummary;
    if (completedSummary) {
      summary.textContent = operationSummary;
    } else {
      pending.textContent = `本次可提交 ${shown.urls.length} 条`;
      known.textContent = reviewVersion ? `本规则已质检 ${shown.known} 条` : "规则版本待确认 · 历史暂不计数";
    }
  }
  return result;
}

function reviewEntries(urls, uploadNames = {}) {
  // Only official/sync-backed XMP identities use enterprise-scoped cache keys.
  // Page-preview videos are locally deduped by their *exact* confirmed URL
  // and versioned audit evidence, never by an untrusted XMP Local ID.
  const official = pageLinkOnlyReview ? [] : [...xmpMaterials.values()].filter(r =>
    ['xmp_api','sync_cache'].includes(r.metadata_source) && r.metadata_scope && r.local_id && r.md5_file_id);
  return MaterialIdentity.entries(official, ReviewCache.unique(urls), url => ({ url, name: urlDisplayNames.get(url) || "", reportName: urlNamesPayload([url])[url] || "", uploadName: uploadNames[url] || "" }));
}

function currentReviewUrls() {
  const preview=verifiedPreviewLinks();
  return preview ? ReviewCache.unique(preview.map(r=>(r.page_candidate || r).video_url || r.video_url)) : urlBoxPending();
}

async function eligibleUrls(urls, options = {}) {
  const result = await filterReviewed(urls, options);
  if (result.total && !result.urls.length) {
    showBanner("本次素材全部已质检，无需重复提交；关闭自动跳过可重新审核", "ok");
  }
  if(result.pending) throw new Error(`${result.pending} 条素材已有待确认任务，请先查看历史任务，避免重复计费`);
  return result.urls;
}
/** @type {File[]} */
let files = [];
/** @type {string[]} */
let batches = [];
/** @type {string[]} */
let items = [];
/** url -> 素材展示名（来自页面 name / material_name，不是 CDN 路径） */
const urlDisplayNames = new Map();
const xmpMaterials = new Map();
let pagePlatform = null;
let xmpQueryBusy = false;
function materialRecords(urls) { return MaterialIdentity.forUrls(pageLinkOnlyReview ? [] : [...xmpMaterials.values()], urls); }
function catalogCandidates(urls) {
  const wanted = new Set(urls.map(MaterialIdentity.canonical).filter(Boolean));
  return catalogInboxRows.filter(r => wanted.has(MaterialIdentity.canonical(r.video_url)))
    .map(r => ({local_id:r.local_id, original_filename:r.name, video_url:r.video_url}));
}
function renderMaterialPreview() {
  const preview = document.getElementById('materialPreview');
  const rows = document.getElementById('materialRows');
  preview.hidden = !xmpMaterials.size;
  rows.replaceChildren();
  const summary = document.getElementById("materialListSummary");
  if (summary) summary.textContent =
    xmpMaterials.size ? "已关联 " + xmpMaterials.size + " 条素材 · 展开核对详情" : "暂无待核对的素材身份";
  for(const id of ['btnGrab','retryMaterials','manualMaterial','verifyPageMaterials']) document.getElementById(id).disabled=xmpQueryBusy || submitBusy;
  for (const [id,r] of xmpMaterials) {
    const line = document.createElement('div');
    const urlState={ready:'已关联',missing:'缺失',incomplete:'信息不完整',unverified:'待验证',unresolved:'未关联',ambiguous:'无法唯一关联'}[r.url_status] || '缺失';
    const linkSource={preview_player:'预览播放器（Local ID已对应）',row_url:'选中行直链',cover_candidate:'封面推导候选'}[r.url_source || r.page_candidate?.url_source] || '';
    const source={xmp_api:'XMP官方API',sync_cache:'同步缓存',central_catalog:'中央素材索引（候选）',xmp_page_verified:'页面关联 · 视频已核验（非官方身份）',xmp_page:'当前选中行',manual_local_id:'手动Local ID',xmp_url:'XMP链接'}[r.metadata_source] || '未知';
    const title=document.createElement('strong');
    title.className='material-title';
    title.textContent=r.original_filename || '文件名待读取';
    const state=document.createElement('span');
    state.className=r.url_status==='ready' ? 'material-ok' : 'material-wait';
    state.textContent=r.url_status==='ready' ? '身份已核验' :
      (r.video_url || (r.page_candidate || r).video_url) ? '链接已获取 · 待身份核验' : '视频链接未获取';
    const summaryLine=document.createElement('div');
    summaryLine.className='material-summary';summaryLine.append(title,state);
    const localId=document.createElement('small');
    localId.textContent=`Local ID：${r.local_id || '未获取'}`;
    const details=document.createElement('details');
    const detailsTitle=document.createElement('summary');detailsTitle.textContent='查看详细状态';
    const detailsText=document.createElement('div');detailsText.className='material-details';
    detailsText.textContent=`页面：${r.source_page_url ? '已读取' : '未采集'} · 身份：${['xmp_api','sync_cache'].includes(r.metadata_source) ? '官方确认' : '尚未官方核验'}\n地址：${urlState} · ${source} · ${linkSource}\n${r.error_message || r.error || r.metadata_query_error || ''}`;
    details.append(detailsTitle,detailsText);line.append(summaryLine,localId,details);
    const candidate=r.page_candidate || r;
    if(candidate.video_url) {
      const details=document.createElement('details'), summary=document.createElement('summary'), evidence=document.createElement('div');
      summary.textContent='视频链接与取链证据';
      evidence.style.overflowWrap='anywhere';
      evidence.textContent=candidate.video_url;
      if(candidate.preview_evidence) evidence.textContent+=`\n弹窗 Local ID：${candidate.preview_evidence.local_id}\n取链耗时：${candidate.preview_evidence.elapsed_ms ?? '未记录'} ms\n采集时间：${candidate.preview_evidence.observed_at}`;
      details.append(summary,evidence);line.append(details);
    }
    const remove = document.createElement('button'); remove.type='button'; remove.className='link-sm'; remove.textContent='移除此素材';
    remove.disabled=xmpQueryBusy || submitBusy;
    remove.addEventListener('click', () => {
      xmpMaterials.delete(id); if(!xmpMaterials.size) selectionIncomplete=false; document.getElementById('confirmMaterials').checked=false;
      if (![...xmpMaterials.values()].some(m => m.video_url === r.video_url)) el.urlBox.value=urlBoxPending().filter(u=>MaterialIdentity.canonical(u)!==MaterialIdentity.canonical(r.video_url)).join('\n');
      renderMaterialPreview(); syncStartEnabled();
    });
    line.append(remove); rows.append(line);
  }
}
function storeMaterial(r) {
  const id=r.local_id ? `xmp:${r.local_id}` : MaterialIdentity.key(r);
  const old=xmpMaterials.get(id);
  if (r.local_id && r.url_status==='ready') {
    for (const [k,unknown] of xmpMaterials) if(!unknown.local_id && [r.video_url,r.requested_url].filter(Boolean).some(u=>MaterialIdentity.canonical(u)===MaterialIdentity.canonical(unknown.video_url))) xmpMaterials.delete(k);
  }
  xmpMaterials.set(id,{...r,page_candidate:r.page_candidate || old?.page_candidate || (r.metadata_source==='xmp_page' ? {...r} : null)});
  if (r.video_url && r.url_status === 'ready') rememberUrlName(r.video_url,r.original_filename);
  if (old?.video_url && old.video_url !== r.video_url && ![...xmpMaterials.values()].some(m=>m.video_url===old.video_url))
    el.urlBox.value=urlBoxPending().filter(u=>MaterialIdentity.canonical(u)!==MaterialIdentity.canonical(old.video_url)).join('\n');
  document.getElementById('confirmMaterials').checked=false;
}
// Resolve a manually provided Local ID from the same exported CSV first,
// then from the central MySQL read-only GET endpoint, NOT the old XMP POST broker.
async function resolveCentralLocalIds(ids) {
  if (xmpQueryBusy) return;
  xmpQueryBusy=true;
  renderMaterialPreview();
  try {
    const snapshot=await catalogInbox.snapshot();
    const byId=new Map();
    const csvById=new Map((snapshot.items || []).map(r=>[String(r.local_id),r]));
    let fromCsv=0, fromIndex=0, lookupFailure='';
    for (const id of ids) {
      const r=csvById.get(String(id));
      if(r) {
        byId.set(String(id),{local_id:String(id),original_filename:r.name,
          video_url:r.video_url,metadata_source:'central_catalog'});
        fromCsv++;
      }
    }
    const missing=ids.filter(id=>!byId.has(String(id)));
    if(missing.length) {
      try {
        const primary=new URL(baseUrl || DEFAULT_BASE);
        const isLoopback=['127.0.0.1','localhost'].includes(primary.hostname);
        const catalogBase=isLoopback && primary.port==='8000'
          ? primary.protocol+'//'+primary.hostname+':5173' : primary.origin;
        for(let i=0;i<missing.length;i+=40) {
          const response=await api('/catalog/resolve?local_ids='+
            encodeURIComponent(missing.slice(i,i+40).join(',')),{
              apiPrefix:'/api/tools/xmp-creative',base:catalogBase,
              method:'GET',timeoutMs:10000
            });
          for(const r of response.items || []) {
            if(missing.includes(String(r.local_id))) {
              byId.set(String(r.local_id),r); fromIndex++;
            }
          }
        }
      } catch(e) { lookupFailure=explainExtensionError(e); }
    }
    let found=0, invalid=0;
    const unfound=[];
    for(const id of ids) {
      const entry=byId.get(String(id));
      let candidate=null;
      try {
        const u=new URL(String(entry?.video_url || ''));
        if(u.protocol==='https:' && !u.username && !u.password) {
          u.hash=''; candidate=u.href;
        }
      } catch {}
      if(!entry || !candidate) {
        if(entry) invalid++;
        unfound.push(id);
        continue;
      }
      const existing=xmpMaterials.get('xmp:'+id);
      if(existing?.metadata_source==='xmp_api' && existing?.url_status==='ready') {
        found++;continue;
      }
      storeMaterial({
        ...existing,platform:'xmp',local_id:id,
        original_filename:entry.original_filename,
        video_url:candidate,url_status:'unverified',
        metadata_source:'central_catalog',identity_status:'candidate_from_central_index',
        metadata_scope:null,md5_file_id:null,
        error_message:'中央库已匹配 Local ID 和候选视频链接；身份和链接可播放性尚未核验',
        page_candidate:{
          platform:'xmp',local_id:id,original_filename:entry.original_filename,
          video_url:candidate,url_source:'central_catalog',
          url_status:'unverified',metadata_source:'central_catalog'
        }
      });
      rememberUrlName(candidate,entry.original_filename);
      const pending=urlBoxPending();
      if(!pending.some(u=>MaterialIdentity.canonical(u)===MaterialIdentity.canonical(candidate)))
        el.urlBox.value=[...pending,candidate].join('\n');
      found++;
    }
    renderItems();
    document.getElementById('confirmMaterials').checked=false;
    if(found) showBanner('中央素材已匹配 '+found+' 条（本机 CSV '+fromCsv+
      ' 条、中央索引 '+fromIndex+' 条）。候选链接已获取，请人工核对；不是官方身份认证。','ok');
    if(unfound.length) showBanner('还有 '+unfound.length+' 条 Local ID 无法取得链接：'+
      unfound.slice(0,5).join('、')+'。'+(lookupFailure ? '中央查询失败：'+lookupFailure :
        '请检查素材是否已经同步到中央库。'),'err');
    else if(invalid) showBanner('部分素材的视频链接格式不正确，请在 EVA 中核对','err');
  } catch(e) { showBanner('读取中央素材记录失败：'+explainExtensionError(e),'err'); }
  finally { xmpQueryBusy=false; renderMaterialPreview(); syncStartEnabled(); }
}

async function resolveMaterials(force=false) {
  if(xmpQueryBusy) return;
  const ids=[...xmpMaterials.values()].map(r=>r.local_id).filter(Boolean);
  if (!ids.length) { renderMaterialPreview(); return; }
  xmpQueryBusy=true;
  renderMaterialPreview();
  try {
    // Server batches are bounded; never turn a missing URL into a missing material.
    for (let i=0;i<ids.length;i+=100) {
      const result=await api('/materials/resolve',{apiPrefix:'/api/tools/xmp-creative',json:{local_ids:ids.slice(i,i+100),force},timeoutMs:8000});
      for (const r of result.items || []) {
        const page=xmpMaterials.get(`xmp:${r.local_id}`);
        const candidate=page?.page_candidate || page;
        // Missing official metadata must not erase page-bound identity or URL.
        storeMaterial({...page,...r,original_filename:r.original_filename || page?.original_filename || null,
          video_url:r.video_url || candidate?.video_url || null,
          url_status:r.url_status==='ready' ? 'ready' : (candidate?.video_url ? 'unverified' : r.url_status),
          page_candidate:candidate || null});
      }
    }
    const urls=[...xmpMaterials.values()].filter(r=>r.url_status==='ready').map(r=>r.video_url);
    if (urls.length) await importRemoteUrls(urls,'XMP',[],{lookup:false});
  } catch(e) {
    for (const [id,r] of xmpMaterials) {
      const candidate=r.page_candidate || r, retained=candidate.video_url || r.video_url || null;
      xmpMaterials.set(id,{...r,
        original_filename:r.original_filename || candidate.original_filename || null,
        video_url:retained,
        url_status:r.url_status==='ready' ? 'ready' : (retained ? 'unverified' : 'missing'),
        metadata_query_error:explainExtensionError(e),
        error_message:retained ? '页面链接已保留；官方查询不可用，请先核验再审核' : '视频链接未获取，请重新抓取'});
    }
    document.getElementById('confirmMaterials').checked=false;
    showBanner(`官方素材查询暂不可用：${explainExtensionError(e)}；本次页面素材已保留，没有提交审核。`, 'err');
  } finally { xmpQueryBusy=false; renderMaterialPreview(); syncStartEnabled(); }
}
function ensureMaterialConfirmation() {
  if (selectionIncomplete) throw new Error('已选素材没有全部加载，不能提交部分选择；请加载全部选中行后重新抓取');
  if (!xmpMaterials.size) return;
  if (!pageLinkOnlyReview && (xmpQueryBusy || [...xmpMaterials.values()].some(r=>r.url_status!=='ready' || !r.md5_file_id || !r.metadata_scope)))
    throw new Error('部分XMP素材未能确认身份，请重试查询、补充Local ID或移除不可读取的素材');
  if (!document.getElementById('confirmMaterials').checked) throw new Error('请先核对素材预览并勾选确认；尚未调用审核模型');
}
async function restoreMaterials(saved) {
  if (!saved?.materials?.length || xmpMaterials.size) return;
  for (const r of saved.materials) storeMaterial(r);
  await resolveMaterials(true);
  const replacements = new Map(saved.materials.map(old=>[MaterialIdentity.canonical(old.video_url),xmpMaterials.get(`xmp:${old.local_id}`)]));
  saved.remaining=ReviewCache.unique(saved.remaining.map(url=>replacements.get(MaterialIdentity.canonical(url))?.url_status==='ready' ? replacements.get(MaterialIdentity.canonical(url)).video_url : url));
  saved.materials=materialRecords(saved.remaining);
}

let jobId = null;
let pollTimer = null;
let pollGeneration = 0;
/** 用户点「停止」后置 true，打断提交重试 / 取片 / 轮询 */
let cancelRequested = false;

function throwIfCancelled() {
  if (cancelRequested) throw new Error("已停止");
}

function sleep(ms) {
  return new Promise((resolve, reject) => {
    const t0 = Date.now();
    const tick = () => {
      if (cancelRequested) {
        reject(new Error("已停止"));
        return;
      }
      if (Date.now() - t0 >= ms) {
        resolve();
        return;
      }
      setTimeout(tick, Math.min(200, ms));
    };
    setTimeout(tick, Math.min(200, ms));
  });
}
/** @type {{ url: string, name: string, idx: number }[]} */
let reportList = [];
let reportArchiveDownloadKeys = new Set();
let reportUrl = "";
let reportName = "质检报告.xlsx";
let activeHistoryId = "";
let pageHost = "";

function switchTab(name) {
  const toResult = name === "result";
  el.tabInput.classList.toggle("is-on", !toResult);
  el.tabResult.classList.toggle("is-on", toResult);
  el.inputPane.hidden = toResult;
  el.resultPane.hidden = !toResult;
  document.querySelectorAll("[data-input-only]").forEach((node) => {
    node.hidden = toResult;
  });
}

async function loadHistory() {
  try {
    const data = await chrome.storage.local.get({ [HISTORY_KEY]: [] });
    return Array.isArray(data[HISTORY_KEY]) ? data[HISTORY_KEY] : [];
  } catch {
    return [];
  }
}

async function rememberJob(entry) {
  try {
    renderHistory(await reviewMessage("history", { entry }));
  } catch {
    reviewWarning("任务历史暂时无法保存；后端报告未受影响");
  }
}

function formatWhen(ts) {
  if (!ts) return "";
  try {
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return "";
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    const hh = String(d.getHours()).padStart(2, "0");
    const mi = String(d.getMinutes()).padStart(2, "0");
    return `${mm}-${dd} ${hh}:${mi}`;
  } catch {
    return "";
  }
}

function renderHistory(list) {
  if (!el.historyList) return;
  const filtered = list.filter(x => (!x.service || x.service === serviceScope) && (!pageHost || !x.page_host || x.page_host === pageHost));
  if (!filtered.length) {
    el.historyList.innerHTML =
      '<div class="result-card muted">暂无审核记录，完成后会出现在这里</div>';
    return;
  }
  el.historyList.innerHTML = filtered
    .map((item) => {
      const id = String(item.job_id || "");
      const short = id.slice(0, 8);
      const vc = Number(item.video_count) || 0;
      const rc = Number(item.report_count) || 1;
      const when = formatWhen(item.at);
      const rawSum = String(item.summary || "")
        .replace(/^在线\s*·\s*/u, "")
        .replace(/\s+/g, " ")
        .trim();
      const title = `任务 ${short}`;
      const bits = [when, vc ? `${vc} 个视频` : "", rc > 1 ? `${rc} 份报告` : ""];
      if (rawSum && rawSum !== id && !rawSum.startsWith(id.slice(0, 6))) {
        bits.push(rawSum.length > 28 ? `${rawSum.slice(0, 26)}…` : rawSum);
      }
      const sub = bits.filter(Boolean).join(" · ");
      const on = id === activeHistoryId ? " is-on" : "";
      return `<div class="history-item${on}" data-job="${escapeHtml(id)}" role="button" tabindex="0">
        <div class="h-main">
          <div class="h-title">${escapeHtml(title)}</div>
          <div class="h-sub">${escapeHtml(sub || short)}</div>
        </div>
        <button type="button" class="h-dl" data-dl="${escapeHtml(id)}">下载</button>
        <button type="button" class="h-dl" data-saveas="${escapeHtml(id)}" title="另存为此任务的报告">另存为</button>
        <button type="button" class="h-dl" data-show="${escapeHtml(id)}" title="定位此任务第一份已下载报告；其他报告请先点选任务">位置</button>
      </div>`;
    })
    .join("");
}

async function selectHistoryJob(id, { switchTo = true } = {}) {
  if (!id) return;
  activeHistoryId = id;
  const list = await loadHistory();
  renderHistory(list);
  await loadResultPreview(id, { switchTo });
}

async function downloadJobReports(id, options = {}) {
  const detail = await api(`/jobs/${encodeURIComponent(id)}`);
  const paths = detail.report_paths || [];
  const count = paths.length;
  if (!count) throw new Error("报告尚未就绪或服务器原件不可用");
  const items = [];
  for (let i = 0; i < count; i++) {
    items.push({
      idx: i,
      job_id: id,
      base: serviceScope,
      endpointBase: baseUrl,
      url: `${baseUrl}/api/tools/video-review/jobs/${encodeURIComponent(id)}/report?idx=${i}`,
      name: `质检报告_${String(id).slice(0, 8)}_${i + 1}.xlsx`,
    });
  }
  await downloadReports(items, options);
}

function colIndex(headers, names) {
  const list = headers || [];
  for (const n of names) {
    const i = list.findIndex((h) => String(h) === n);
    if (i >= 0) return i;
  }
  return -1;
}

function badgeClass(overall) {
  const s = String(overall || "");
  if (s === "OK" || s === "正常" || s.includes("正常")) return "ok";
  if (s === "错误" || s === "异常") return "bad";
  return "warn";
}

function rowToCard(headers, row, sourceLabel) {
  const iFile = colIndex(headers, ["文件名"]);
  const iOverall = colIndex(headers, ["总体判定"]);
  const iViol = colIndex(headers, ["违规素材"]);
  const iSev = colIndex(headers, ["违规等级"]);
  const iCat = colIndex(headers, ["违规类别"]);
  const iSum = colIndex(headers, ["问题摘要"]);
  const iNote = colIndex(headers, ["备注/错误", "违规说明"]);
  const file = iFile >= 0 ? row[iFile] : "";
  const overall = iOverall >= 0 ? row[iOverall] : "";
  const viol = iViol >= 0 ? row[iViol] : "";
  const sev = iSev >= 0 ? row[iSev] : "";
  const cat = iCat >= 0 ? row[iCat] : "";
  const sum = iSum >= 0 ? row[iSum] : "";
  const note = iNote >= 0 ? row[iNote] : "";
  return `<div class="result-card">
    ${sourceLabel ? `<div class="src">${escapeHtml(sourceLabel)}</div>` : ""}
    <div class="name">${escapeHtml(file || "未命名")}</div>
    <div>
      <span class="badge ${badgeClass(overall)}">${escapeHtml(overall || "—")}</span>
      ${viol ? `<span class="badge ${String(viol).includes("违规") && !String(viol).includes("✅") ? "bad" : "ok"}">${escapeHtml(viol)}</span>` : ""}
      ${sev ? `<span class="muted">${escapeHtml(sev)}</span>` : ""}
    </div>
    ${cat ? `<div class="kv"><b>类别</b> ${escapeHtml(cat)}</div>` : ""}
    ${sum ? `<div class="kv"><b>摘要</b> ${escapeHtml(sum)}</div>` : ""}
    ${note ? `<div class="kv"><b>说明</b> ${escapeHtml(String(note).slice(0, 220))}</div>` : ""}
  </div>`;
}

function renderMergedResults(previews) {
  const cards = [];
  let totalRows = 0;
  previews.forEach((p, pi) => {
    const headers = p.headers || [];
    const rows = p.rows || [];
    totalRows += rows.length;
    const label =
      previews.length > 1
        ? `报告 ${pi + 1}/${previews.length} · ${p.filename || ""}`
        : p.filename || "";
    if (!rows.length) {
      cards.push(
        `<div class="result-card muted">${escapeHtml(label || "报告")}（空）</div>`,
      );
      return;
    }
    rows.forEach((row) => cards.push(rowToCard(headers, row, label)));
  });
  el.resultMeta.textContent = `共 ${previews.length} 份报告 · ${totalRows} 条结果`;
  el.resultMeta.title = previews.map((p) => p.filename || "").filter(Boolean).join("\n");
  el.resultView.innerHTML = cards.length
    ? cards.join("")
    : `<div class="result-card muted">报告为空</div>`;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function syncReportButtons() {
  const n = reportList.length;
  el.btnReport.hidden = n === 0;
  // Historical batch download is independent of selecting a task preview.
  el.btnReportAll.hidden = false;
  // One selected task normally has only ONE XLSX. State clearly that this
  // action enumerates today's archived jobs, not just the selected report.
  el.btnReportAll.textContent = "下载今日全部报告";
  el.btnReport.textContent = "下载当前报告";
  el.btnReportSaveAs.hidden = el.btnReportShow.hidden = n === 0;
  el.reportSelect.disabled = n === 0;
  el.reportSelect.innerHTML = reportList.map((r,i) => `<option value="${i}">报告 ${r.idx + 1} · ${escapeHtml(r.name)}</option>`).join("");
  el.reportSelect.value = "0";
}

let resultPreviewGeneration = 0;
async function loadResultPreview(id, { switchTo = true } = {}) {
  const generation = ++resultPreviewGeneration, localReports = [];
  activeHistoryId = id;
  reportList = [];
  try {
    const detail = await api(`/jobs/${encodeURIComponent(id)}`);
    const paths = detail.report_paths || [];
    const count = paths.length;
    if (!count) throw new Error("报告尚未就绪或服务器原件不可用");
    const previews = [];
    reportList = [];
    for (let i = 0; i < count; i++) {
      const item = { job_id: id, base: serviceScope, endpointBase: baseUrl, idx: i, name: `质检报告_${id}_${i + 1}.xlsx` };
      localReports.push(item);
      try {
        const p = await api(
          `/jobs/${encodeURIComponent(id)}/report/preview?idx=${i}&limit=80`,
        );
        previews.push(p);
        item.name = p.filename || item.name;
      } catch {
        /* skip missing idx */
      }
    }
    if (generation !== resultPreviewGeneration) return;
    reportList = localReports;
    if (!previews.length) throw new Error("报告预览暂不可用；仍可尝试下载服务器原件");
    reportUrl = `${baseUrl}/api/tools/video-review/jobs/${encodeURIComponent(id)}/report?idx=0`;
    reportName = reportList[0]?.name || `质检报告_${id}.xlsx`;
    renderMergedResults(previews);
    syncReportButtons();
    if (switchTo) switchTab("result");
    const list = await loadHistory();
    renderHistory(list);
  } catch (e) {
    if (generation !== resultPreviewGeneration) return;
    reportList = localReports;
    el.resultMeta.textContent = "结果预览失败";
    el.resultView.innerHTML = `<div class="result-card">${escapeHtml(friendlyError(e))}</div>`;
    syncReportButtons();
    if (switchTo) switchTab("result");
  }
}

function reportMessage(action, extra = {}) {
  return new Promise((resolve, reject) => chrome.runtime.sendMessage({ type: "EVR_REPORT_DOWNLOAD", action, ...extra }, response => {
    if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
    if (!response?.ok) return reject(new Error(response?.error || "报告下载后台不可用"));
    resolve(response.data);
  }));
}
function selectedReport() {
  const item = reportList[Number(el.reportSelect.value) || 0];
  if (!item) throw new Error("报告尚未就绪");
  return item;
}
async function waitReport(record) {
  const started = Date.now();
  while (Date.now() - started < 15 * 60 * 1000) {
    const current = await reportMessage("status", { attempt: record.attempt });
    if (current.state === "complete") return current;
    if (["failed", "cancelled", "missing"].includes(current.state)) throw new Error(current.state === "cancelled" ? "用户已取消报告保存" : current.error || "报告下载失败");
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  throw new Error("报告尚未确认保存完成，请查看 Chrome 下载列表；后台记录会继续更新");
}
async function downloadReports(items, options = {}) {
  if (!items.length) throw new Error("报告尚未就绪");
  // Queue every report before waiting. Closing the panel cannot lose later reports.
  const unique = [...new Map(items.map(item => [JSON.stringify([item.base,item.job_id,item.idx]),item])).values()];
  const queued = [], enqueueErrors = [];
  for (const item of unique) {
    try {
      queued.push(await reportMessage("enqueue", { item, saveAs: options.saveAs }));
    } catch(e) {
      enqueueErrors.push(String(item.job_id).slice(0,8) + "：" + friendlyError(e));
    }
  }
  if (options.queueOnly) {
    if (!queued.length) throw new Error("没有报告成功加入下载队列：" + enqueueErrors.slice(0,3).join("；"));
    reportArchiveDownloadKeys = new Set(queued.map(q => q.key));
    // Multiple XLSX downloads continue in MV3 background after the panel
    // closes. Queue acceptance is NOT proof that files are on disk.
    const note = "已加入 Chrome 后台下载队列 " + queued.length + "/" + unique.length +
      " 份报告。请到 chrome://downloads 查看实际完成情况" +
      (enqueueErrors.length ? "；" + enqueueErrors.length + " 份未能入队：" + enqueueErrors.slice(0,3).join("、") : "");
    el.downloadStatus.textContent = note;
    return { queued: queued.length, total: unique.length, errors: enqueueErrors, message: note };
  }
  let done = 0; const errors = [...enqueueErrors];
  for (let i = 0; i < queued.length; i++) {
    el.downloadStatus.textContent = `正在下载 ${i + 1}/${queued.length} 份报告；已确认保存 ${done} 份`;
    try { await waitReport(queued[i]); done++; } catch (e) { errors.push(`报告 ${i+1}：${friendlyError(e)}`); }
  }
  el.downloadStatus.textContent = `${done}份报告已保存到本机` + (errors.length ? `；${errors.join("；")}` : "");
  if (errors.length) throw new Error(el.downloadStatus.textContent);
}
async function downloadOneReport(item, options = {}) { await downloadReports([item], options); }
async function downloadReportInPanel(options = {}) { await downloadOneReport(selectedReport(), options); }
function todaysHistoryReports(history, now = Date.now()) {
  const today = new Date(now).toDateString();
  const eligible = history.filter(entry => {
    if (entry?.service !== serviceScope || !entry.job_id) return false;
    if (!["success","partial","failed"].includes(String(entry.status))) return false;
    const at = new Date(entry.at);
    return !Number.isNaN(at.getTime()) && at.toDateString() === today;
  });
  const tasks = new Map();
  for (const entry of eligible) {
    const id = String(entry.job_id);
    if (!/^[\w-]{1,128}$/.test(id)) continue;
    const count = Math.min(100, Math.max(0, Number(entry.report_count) || 0));
    if (!count) continue;
    tasks.set(id, Math.max(count, tasks.get(id) || 0));
  }
  return [...tasks.entries()].flatMap(([job_id,count]) =>
    Array.from({length: count}, (_,idx) => ({
      base: serviceScope, endpointBase: baseUrl, job_id, idx,
    })));
}

async function downloadAllReports() {
  // Browser history is capped; supplement it with the current account's
  // authorized backend jobs. Never enumerate other users' reports.
  const history = await loadHistory();
  const local = todaysHistoryReports(history);
  let remote = [];
  try {
    const data = await api("/jobs?limit=100", { timeoutMs: 16000 });
    const today = new Date().toDateString();
    const entries = (data.items || []).filter(job => {
      if (!["success", "partial", "failed"].includes(String(job.status))) return false;
      const at = new Date(String(job.created_at || "").replace(" ", "T"));
      return !Number.isNaN(at.getTime()) && at.toDateString() === today;
    }).map(job => ({
      job_id:job.job_id,
      service:serviceScope,
      report_count:(job.report_paths || []).length,
      status:job.status,
      at:new Date(String(job.created_at).replace(" ", "T")).getTime(),
    }));
    remote = todaysHistoryReports(entries);
  } catch {
    // Offline/guest plugins may have no list permission. A previously
    // confirmed local history remains usable as the read-only fallback.
  }
  const today = [...new Map([...local, ...remote].map(item =>
    [String(item.job_id) + ":" + item.idx, item])).values()];
  if (today.length > 0) {
    return await downloadReports(today, { queueOnly: true });
  }
  // Older installations have no persisted history: allow known current
  // operation batches, otherwise transparently fall back to one job.
  if (operationJobs.size > 1 && operationJobs.has(activeHistoryId)) {
    const jobs = [];
    for (const id of operationJobs) {
      const detail = await api("/jobs/" + encodeURIComponent(id));
      if (!["success","partial","failed"].includes(detail.status)) continue;
      for (let idx=0;idx<(detail.report_paths?.length || 0);idx++)
        jobs.push({base:serviceScope,endpointBase:baseUrl,job_id:id,idx});
    }
    if (jobs.length) return downloadReports(jobs, { queueOnly: true });
  }
  // Never label a one-task fallback as the entire audit archive.
  if (!reportList.length) throw new Error("今天本机没有可下载的历史任务报告");
  const result = await downloadReports(reportList, { queueOnly: true });
  return { ...result, message:"本机没有今日历史任务索引，只将当前选中的 " + reportList.length +
      " 份报告加入后台下载队列；请从浏览器下载记录确认实际保存。若需完整报告，请先恢复历史任务列表。" };
}

async function loadReportSettings() {
  const settings = await reportMessage("settings");
  el.reportSubdir.value = settings.subdir;
  el.reportSaveAs.checked = !!settings.saveAs;
  const saved = await chrome.storage.local.get({ [EVA_AUTO_SAVE_KEY + ":" + serviceScope]: false });
  el.reportAuto.checked = !!saved[EVA_AUTO_SAVE_KEY + ":" + serviceScope];
}

function friendlyError(err) {
  const raw = err instanceof Error ? err.message : String(err || "");
  const m = raw.toLowerCase();
  if (m.includes("message port closed") || m.includes("extension context invalidated")) {
    return "扩展已更新或后台重启，请到 chrome://extensions 点「重新加载」，再刷新本网页后重试";
  }
  if (m.includes("failed to fetch") || m.includes("networkerror")) {
    return "网络失败：请检查 EvaDance 地址是否可访问，以及是否已登录";
  }
  return raw || "未知错误";
}

function showBanner(text, kind) {
  if (!text) {
    el.banner.hidden = true;
    return;
  }
  el.banner.hidden = false;
  el.banner.textContent = text;
  el.banner.className = `banner${kind ? ` is-${kind}` : ""}`;
}

function renderItems() {
  el.fileList.innerHTML = "";
  const details = document.getElementById("fileListDetails");
  const summary = document.getElementById("fileListSummary");
  const otherLabels = items.filter(it => !it.startsWith("EVA中央素材 · Local ID "));
  if (details) details.hidden = otherLabels.length === 0;
  if (summary) summary.textContent = "其他导入项 " + otherLabels.length + " 条 · 展开明细";
  otherLabels.forEach((it) => {
    const li = document.createElement("li");
    li.textContent = it;
    el.fileList.appendChild(li);
  });
  syncStartEnabled();
}

function addLocalFiles(list) {
  const next = Array.from(list || []).filter((f) => f && f.size > 0);
  if (!next.length) {
    showBanner("没有收到本地文件。请用「抓取本页选中」或粘贴 mp4 直链", "err");
    return;
  }
  const map = new Map(files.map((f) => [`${f.name}:${f.size}`, f]));
  next.forEach((f) => map.set(`${f.name}:${f.size}`, f));
  files = Array.from(map.values());
  const remoteLabels = items.filter((x) => x.startsWith("链接 · ") || x.startsWith("页面 · "));
  items = [...files.map((f) => `本地 · ${f.name}`), ...remoteLabels];
  renderItems();
  showBanner(`已选 ${files.length} 个本地文件`, "ok");
}

function extractUrlsFromText(text) {
  const normalized = String(text || "")
    .replace(/\u200b|\ufeff|\u00a0/g, " ")
    .replace(/：/g, ":")
    .replace(/／/g, "/")
    .replace(/．/g, ".");

  const urls = new Set();
  const push = (u) => {
    let t = String(u || "").trim().replace(/^['"`「『]+|['"`」』]+$/g, "");
    t = t.replace(/[),.;\]}>，。；]+$/g, "");
    if (!/^https?:\/\/.+/i.test(t)) return;
    try {
      const parsed = new URL(t);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") urls.add(parsed.href);
    } catch {
      /* ignore */
    }
  };

  normalized.split(/[\s,;，；\n\r\t]+/).forEach(push);
  const found = normalized.match(/https?:\/\/[^\s<>"'\\]+/gi) || [];
  found.forEach(push);
  return Array.from(urls);
}

let cachedUrlInput = null;
let cachedUrlCandidates = [];
function urlBoxPending() {
  const raw=el.urlBox?.value || "";
  if (raw !== cachedUrlInput) {
    cachedUrlInput=raw;
    cachedUrlCandidates=extractUrlsFromText(raw);
  }
  // Do not mutate this array; consumers using filter/map/Set remain independent.
  return cachedUrlCandidates;
}

function refreshStartButton() {
  const hasPending = urlBoxPending().length > 0;
  const pageReady=!!verifiedPreviewLinks();
  el.btnStart.disabled = modelApiReady!==true || Boolean(reviewCacheFailure) || !settingsReady || submitBusy || xmpQueryBusy || (files.length === 0 && batches.length === 0 && !hasPending && !pageReady);
  el.btnStart.title = reviewCacheFailure ? '请刷新页面恢复审核历史' : modelApiReady!==true ? '当前 EVA 服务未配置审核模型 API Key' : '';
}
function refreshPendingSummary() {
  const urls = ReviewCache.unique(urlBoxPending());
  const count = urls.length + files.length;
  if (el.catalogPendingCount) el.catalogPendingCount.textContent = count + " 条";
  if (el.catalogImportInfo) el.catalogImportInfo.textContent =
    "EVA 原始导入 " + catalogInboxRows.length + " 条 · 当前未提交队列 " + count + " 条";
  if (el.catalogImportClear) el.catalogImportClear.disabled = submitBusy || xmpQueryBusy || clearingPendingQueue;
  if (el.catalogRefresh) el.catalogRefresh.disabled = submitBusy || xmpQueryBusy || clearingPendingQueue;
  renderPendingSummaryItems(urls);
}

function renderPendingSummaryItems(urls) {
  const details = el.pendingListDetails, list = el.pendingListItems;
  if (!details || !list || typeof list.replaceChildren !== "function") return;
  const total = urls.length + files.length;
  details.hidden = total === 0;
  const limit = 100;
  el.pendingListSummary.textContent = "查看本次清单 · " + total + " 条" +
    (total > limit ? "（显示前 " + limit + " 条）" : "");
  // Avoid duplicating the legacy "已导入" / Local ID diagnostics lists.
  if (!details.open) {
    list.replaceChildren();
    return;
  }
  const catalogByUrl = new Map(catalogInboxRows.map(item => [
    MaterialIdentity.canonical(item.video_url), item
  ]));
  const associated = new Map([...xmpMaterials.values()]
    .filter(m => m.video_url).map(m => [MaterialIdentity.canonical(m.video_url), m]));
  const fragment = document.createDocumentFragment();
  const add = (name, subtext) => {
    const entry=document.createElement("div");
    entry.className="pending-list-item";
    const title=document.createElement("span");
    title.textContent=name;
    const meta=document.createElement("small");
    meta.textContent=subtext;
    entry.append(title,meta);
    fragment.appendChild(entry);
  };
  for (const url of urls.slice(0,limit)) {
    const catalog=catalogByUrl.get(MaterialIdentity.canonical(url));
    const linked=associated.get(MaterialIdentity.canonical(url));
    const label=catalog?.name || linked?.original_filename || urlDisplayNames.get(url) || "手动添加的视频链接";
    const localId=catalog?.local_id || linked?.local_id;
    add(label, (localId ? "Local ID " + localId + " · " : "") +
      (catalog ? "EVA 导入" : linked ? "Local ID 补充" : "手动链接"));
  }
  for (const file of files.slice(0,Math.max(0,limit-urls.length)))
    add(file.name || "本地视频", "本地文件");
  list.replaceChildren(fragment);
}
el.pendingListDetails.addEventListener("toggle", () => {
  if (el.pendingListDetails.open) renderPendingSummaryItems(ReviewCache.unique(urlBoxPending()));
});

function syncStartEnabled() {
  refreshPendingSummary();
  for(const id of ['btnGrab','retryMaterials','manualMaterial','verifyPageMaterials']) document.getElementById(id).disabled=xmpQueryBusy || submitBusy;
  for(const button of document.querySelectorAll('#materialRows button')) button.disabled=xmpQueryBusy || submitBusy;
  refreshStartButton();
  if (settingsReady) void filterReviewed(currentReviewUrls());
}

function extractUrlsFromDataTransfer(dt) {
  if (!dt) return [];
  const urls = new Set();
  const uri = dt.getData("text/uri-list");
  if (uri) {
    uri.split(/\r?\n/).forEach((line) => {
      const t = line.trim();
      if (t && !t.startsWith("#") && /^https?:\/\//i.test(t)) urls.add(t);
    });
  }
  extractUrlsFromText(dt.getData("text/plain")).forEach((u) => urls.add(u));
  const html = dt.getData("text/html");
  if (html) {
    (html.match(/https?:\/\/[^"'\\\s>]+/gi) || []).forEach((u) =>
      urls.add(u.replace(/&amp;/g, "&")),
    );
  }
  return Array.from(urls);
}

async function getBase() {
  try {
    const { baseUrl: b } = await chrome.storage.sync.get({ baseUrl: DEFAULT_BASE });
    return String(b || DEFAULT_BASE).replace(/\/+$/, "");
  } catch {
    return DEFAULT_BASE;
  }
}

async function apiFetchViaBackground(url, init = {}) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error("扩展后台无响应（请到 chrome://extensions 重新加载插件）"));
    }, (init.timeoutMs || (new URL(url).pathname.endsWith('/video-review/start') ? 180000 : 45000)) + 100000);
    chrome.runtime.sendMessage(
      {
        type: "EVR_API_FETCH",
        url,
        method: init.method || "GET",
        headers: init.headers || {},
        body: init.body || null,
        // /start probes many links before returning the durable receipt. It
        // must never be treated as a failed submit after the generic 45s timeout.
        timeoutMs: init.timeoutMs || (new URL(url).pathname.endsWith('/video-review/start') ? 180000 : 45000),
        serviceBase: serviceScope,
        reviewEntries: init.reviewEntries || [],
        pageHost,
      },
      (resp) => {
        clearTimeout(timer);
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        if (!resp?.ok && resp?.networkError) {
          reject(new Error(resp.networkError));
          return;
        }
        resolve(resp);
      },
    );
  });
}

async function resolveApiBases() {
  const primary = String(baseUrl || DEFAULT_BASE).replace(/\/+$/, "");
  const alts = [];
  try {
    const u = new URL(primary);
    if (u.port === "5173" || !u.port) {
      alts.push(`${u.protocol}//${u.hostname}:8000`);
    }
    if (u.port === "8000") {
      alts.push(`${u.protocol}//${u.hostname}:5173`);
    }
  } catch {
    /* ignore */
  }
  // Only same-host transport fallback; never submit server tasks to local EVA.
  return [primary, ...alts.filter((x) => x !== primary)];
}

async function api(path, init = {}) {
  const headers = { ...(init.headers || {}) };
  let body = init.body || null;
  if (init.json != null) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.json);
  }
  if (path === '/start') {
    if (init.json?.catalog_candidates?.length && !catalogCandidateBackendSupported)
      throw new Error("当前 EVA 后端不支持中央索引 Local ID 写入审核报告，已阻止开审；请升级本机审核服务。");
    if (selectedViolRegion()==="youtube_channel" && !youtubeBackendSupported)
      throw new Error("YouTube V1.0 尚未被当前 EVA 审核后端支持，未提交审核模型");
    if (!reviewVersion) throw new Error('后端审核协议尚未确认，请先重新连接 EVA');
    init.json = {...init.json,review_version:reviewVersion};
    body = JSON.stringify(init.json);
  }
  const method = init.method || (body ? "POST" : "GET");
  const bases = init.base ? [init.base] : path === "/start" || path.startsWith('/page-materials/') ? [baseUrl] : await resolveApiBases();
  let lastErr = null;
  for (const base of bases) {
    const url = `${base}${init.apiPrefix || "/api/tools/video-review"}${path}`;
    try {
      // 走扩展后台，避开网页 Privately Network Access / 跨域拦截
      const entries = path === "/start" ? (init.reviewEntries || reviewEntries(init.json?.urls || [])) : [];
      const resp = await apiFetchViaBackground(url, { method, headers, body, reviewEntries: entries, timeoutMs:init.timeoutMs });
      if (resp.status === 401 || resp.status === 403) {
        const xmpQuery=String(init.apiPrefix || '').includes('xmp-creative');
        throw new Error(xmpQuery ? 'XMP 官方素材查询需要 EVA 登录和企业素材读取权限；这不影响已确认视频链接的普通审核。' : '当前 EVA 服务拒绝访问，请确认登录状态及视频审核权限。');
      }
      const data = resp.data && typeof resp.data === "object" ? resp.data : {};
      if (!resp.ok) {
        const detail = data.detail;
        throw new Error(typeof detail === "string" ? detail : `请求失败 HTTP ${resp.status}`);
      }
      // 成功则记住可用 base，减少后续抖动
      if (base !== baseUrl) baseUrl = base;
      if (path === "/start" && data.job_id) operationJobs.add(data.job_id);
      if (resp.trackingWarning) { trackingWarning = resp.trackingWarning; reviewWarning(); }
      return data;
    } catch (e) {
      lastErr = e;
      const msg = e instanceof Error ? e.message : String(e || "");
      if (init.base || path === "/start" || path.startsWith('/page-materials/') || !/failed to fetch|networkerror|网络|ECONNREFUSED|message port closed/i.test(msg)) {
        throw e;
      }
    }
  }
  throw lastErr || new Error("网络失败：请检查 EvaDance 地址是否可访问，以及是否已登录");
}

function fileNameFromUrl(url, idx) {
  try {
    const u = new URL(url);
    const last = decodeURIComponent(u.pathname.split("/").filter(Boolean).pop() || "");
    if (last && /\.[a-z0-9]{2,5}$/i.test(last)) return last.slice(0, 180);
  } catch {
    /* ignore */
  }
  return `video_${idx + 1}.mp4`;
}

function sanitizeDisplayName(name, url, idx) {
  let n = String(name || "")
    .trim()
    .replace(/[\/\\?%*:|"<>]/g, "_")
    .replace(/\s+/g, " ");
  if (!n) n = fileNameFromUrl(url, idx);
  n = n.slice(0, 180);
  if (!/\.(mp4|mov|mkv|webm|avi|m4v)$/i.test(n)) n += ".mp4";
  return n;
}

function rememberUrlName(url, name) {
  const u = String(url || "").trim();
  const n = String(name || "").trim();
  if (!u || !n || /^https?:\/\//i.test(n)) return;
  urlDisplayNames.set(u, n);
  const canonical=MaterialIdentity.canonical(u); if (canonical) urlDisplayNames.set(canonical,n);
}

function displayNameForUrl(url, idx) {
  return sanitizeDisplayName(urlDisplayNames.get(url) || "", url, idx);
}

function urlNamesPayload(urls) {
  const out = {};
  for (const u of urls || []) {
    const n = urlDisplayNames.get(u) || urlDisplayNames.get(MaterialIdentity.canonical(u));
    if (n) out[u] = sanitizeDisplayName(n, u, 0);
  }
  return out;
}

/** 简易 CSV 解析（支持引号字段、BOM、逗号/分号/制表符） */
function parseCsvText(text, delimiter) {
  const raw = String(text || "").replace(/^\uFEFF/, "");
  const delim = delimiter || ",";
  const rows = [];
  let row = [];
  let cell = "";
  let i = 0;
  let inQuotes = false;
  while (i < raw.length) {
    const ch = raw[i];
    if (inQuotes) {
      if (ch === '"') {
        if (raw[i + 1] === '"') {
          cell += '"';
          i += 2;
          continue;
        }
        inQuotes = false;
        i += 1;
        continue;
      }
      cell += ch;
      i += 1;
      continue;
    }
    if (ch === '"') {
      inQuotes = true;
      i += 1;
      continue;
    }
    if (ch === delim) {
      row.push(cell);
      cell = "";
      i += 1;
      continue;
    }
    if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && raw[i + 1] === "\n") i += 1;
      row.push(cell);
      cell = "";
      if (row.some((x) => String(x).trim() !== "")) rows.push(row);
      row = [];
      i += 1;
      continue;
    }
    cell += ch;
    i += 1;
  }
  row.push(cell);
  if (row.some((x) => String(x).trim() !== "")) rows.push(row);
  return rows;
}

function detectCsvDelimiter(text) {
  const first = String(text || "")
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .find((l) => l.trim()) || "";
  // 去掉引号内内容再统计，避免字段里的逗号干扰
  const stripped = first.replace(/"[^"]*"/g, '""');
  const counts = {
    ",": (stripped.match(/,/g) || []).length,
    ";": (stripped.match(/;/g) || []).length,
    "\t": (stripped.match(/\t/g) || []).length,
  };
  const best = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
  return best && best[1] > 0 ? best[0] : ",";
}

function normalizeCsvHeader(h) {
  return String(h || "")
    .replace(/^\uFEFF/, "")
    .trim()
    .toLowerCase()
    .replace(/[\s\u00a0]+/g, "_")
    .replace(/[“”"']/g, "");
}

function findHeaderRow(table) {
  const nameHints = ["name", "material_name", "filename", "file_name", "文件名", "素材名称", "素材名"];
  const urlHints = ["video_url", "file_url", "url", "media_url", "play_url", "视频地址", "预览地址"];
  let bestIdx = 0;
  let bestScore = -1;
  const limit = Math.min(table.length, 8);
  for (let i = 0; i < limit; i += 1) {
    const headers = (table[i] || []).map(normalizeCsvHeader);
    let score = 0;
    for (const h of headers) {
      if (nameHints.some((k) => h === k || h.endsWith(`_${k}`) || h.includes(k))) score += 3;
      if (urlHints.some((k) => h === k || h.includes(k))) score += 2;
    }
    if (score > bestScore) {
      bestScore = score;
      bestIdx = i;
    }
  }
  return bestIdx;
}

function findNameColumnIndex(headers) {
  const exact = ["name", "material_name", "filename", "file_name", "文件名", "素材名称", "素材名"];
  let idx = headers.findIndex((h) => exact.includes(h));
  if (idx >= 0) return idx;
  // 模糊：列名就是 name，或以 name 结尾；避免误匹配 media_ref_kind
  idx = headers.findIndex((h) => h === "name" || /(^|_)(file_)?name$/.test(h) || h.includes("文件名") || h.includes("素材名"));
  if (idx >= 0) return idx;
  // 再退一步：某列多数值像 xxx.mp4（在 apply 里用数据探测）
  return -1;
}

function findUrlColumnIndexes(headers) {
  const exact = [
    "video_url",
    "file_url",
    "url",
    "media_url",
    "play_url",
    "视频地址",
    "预览地址",
    "链接",
  ];
  const idxs = headers
    .map((h, idx) => (exact.includes(h) || exact.some((k) => h.includes(k)) ? idx : -1))
    .filter((idx) => idx >= 0);
  return Array.from(new Set(idxs));
}

function guessNameColumnByData(table, headerIdx) {
  const rows = table.slice(headerIdx + 1, headerIdx + 30);
  if (!rows.length || !table[headerIdx]) return -1;
  const colCount = table[headerIdx].length;
  let best = -1;
  let bestHits = 0;
  for (let c = 0; c < colCount; c += 1) {
    let hits = 0;
    for (const row of rows) {
      const v = String(row[c] || "").trim();
      if (/\.(mp4|mov|mkv|webm|m4v|avi)\b/i.test(v) && !/^https?:\/\//i.test(v)) hits += 1;
    }
    if (hits > bestHits) {
      bestHits = hits;
      best = c;
    }
  }
  return bestHits >= 1 ? best : -1;
}

function guessUrlColumnByData(table, headerIdx) {
  const rows = table.slice(headerIdx + 1, headerIdx + 30);
  if (!rows.length || !table[headerIdx]) return [];
  const colCount = table[headerIdx].length;
  const idxs = [];
  for (let c = 0; c < colCount; c += 1) {
    let hits = 0;
    for (const row of rows) {
      const v = String(row[c] || "").trim();
      if (/^https?:\/\//i.test(v) && /(\.mp4|video|oss|cdn|material)/i.test(v)) hits += 1;
    }
    if (hits >= 1) idxs.push(c);
  }
  return idxs;
}

function decodeCsvArrayBuffer(buf) {
  const u8 = new Uint8Array(buf);
  if (u8.length >= 2 && u8[0] === 0xff && u8[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(u8);
  }
  if (u8.length >= 2 && u8[0] === 0xfe && u8[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(u8);
  }
  // xlsx / zip — 交给后端 openpyxl 解析
  if (u8.length >= 2 && u8[0] === 0x50 && u8[1] === 0x4b) {
    throw new Error("XLSX_NEED_SERVER");
  }
  let text = new TextDecoder("utf-8", { fatal: false }).decode(u8);
  const bad = (text.match(/\uFFFD/g) || []).length;
  if (bad > 3) {
    try {
      text = new TextDecoder("gbk").decode(u8);
    } catch {
      try {
        text = new TextDecoder("gb18030").decode(u8);
      } catch {
        /* keep utf-8 */
      }
    }
  }
  return text;
}

/**
 * 从 XMP 导出 CSV（或同类表）建立 url → name。
 * 识别列：name / material_name / 文件名；video_url / file_url / url
 */
function applyNamesFromCsvText(text, { alsoAddUrls = true } = {}) {
  const delim = detectCsvDelimiter(text);
  const table = parseCsvText(text, delim);
  if (table.length < 2) throw new Error("CSV 至少需要表头 + 一行数据");
  const headerIdx = findHeaderRow(table);
  const headers = (table[headerIdx] || []).map(normalizeCsvHeader);
  let nameIdx = findNameColumnIndex(headers);
  let urlIdxs = findUrlColumnIndexes(headers);
  if (nameIdx < 0) nameIdx = guessNameColumnByData(table, headerIdx);
  if (!urlIdxs.length) urlIdxs = guessUrlColumnByData(table, headerIdx);

  if (nameIdx < 0) {
    const preview = headers.filter(Boolean).slice(0, 12).join(" | ") || "(空)";
    throw new Error(
      `CSV 未找到名称列（需要 name / material_name / 文件名）。当前表头：${preview}`,
    );
  }
  if (!urlIdxs.length) {
    const preview = headers.filter(Boolean).slice(0, 12).join(" | ") || "(空)";
    throw new Error(
      `CSV 未找到链接列（需要 video_url / file_url / url）。当前表头：${preview}`,
    );
  }

  let mapped = 0;
  const urls = [];
  for (let r = headerIdx + 1; r < table.length; r += 1) {
    const cells = table[r] || [];
    const name = String(cells[nameIdx] || "").trim();
    if (!name || /^https?:\/\//i.test(name)) continue;
    for (const ui of urlIdxs) {
      const url = String(cells[ui] || "").trim();
      if (!/^https?:\/\//i.test(url)) continue;
      rememberUrlName(url, name);
      mapped += 1;
      urls.push(url);
    }
  }
  if (!mapped) throw new Error("CSV 中没有可用的 name↔链接 对应行");

  if (alsoAddUrls) {
    applyMappedUrlsToUi(urls, { labelPrefix: "CSV" });
  }

  return {
    mapped,
    urls: Array.from(new Set(urls)),
    nameCount: mapped,
    nameHeader: headers[nameIdx] || "name",
    delim: delim === "\t" ? "TAB" : delim,
  };
}

function applyMappedUrlsToUi(urls, { labelPrefix = "表" } = {}) {
  const pending = urlBoxPending();
  const merged = Array.from(new Set([...pending, ...urls.filter((u) => !isLikelyPageUrl(u))]));
  el.urlBox.value = merged.join("\n");
  Array.from(new Set(urls)).forEach((u, i) => {
    const nice = urlDisplayNames.get(u);
    const identities=materialRecords([u]);
    const labels=identities.length ? identities.map(r=>`${labelPrefix} · ${r.local_id} · ${r.original_filename}`) : [`${labelPrefix} · ${nice || fileNameFromUrl(u, i)}`];
    for(const label of labels) if(!items.includes(label)) items.push(label);
  });
  renderItems();
  syncStartEnabled();
}

/** 将后端 /name-map 返回的 mappings 写入展示名，并可选填入链接框 */
function applyNamesFromMappings(mappings, { alsoAddUrls = true, labelPrefix = "表" } = {}) {
  const map = mappings && typeof mappings === "object" ? mappings : {};
  const urls = [];
  let mapped = 0;
  for (const [url, name] of Object.entries(map)) {
    const u = String(url || "").trim();
    const n = String(name || "").trim();
    if (!/^https?:\/\//i.test(u) || !n) continue;
    rememberUrlName(u, n);
    mapped += 1;
    urls.push(u);
  }
  if (!mapped) throw new Error("映射表中没有可用的 name↔链接");
  if (alsoAddUrls) applyMappedUrlsToUi(urls, { labelPrefix });
  return { mapped, urls: Array.from(new Set(urls)) };
}

async function uploadNameMapFile(file) {
  const fd = new FormData();
  fd.append("file", file, file.name);
  const res = await fetch(`${baseUrl}/api/tools/video-review/name-map`, {
    method: "POST",
    body: fd,
    credentials: "include",
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 || res.status === 403) {
    throw new Error("请登录 EVA 并确认对应模块及企业素材权限；免登录审核不授予 XMP 权限");
  }
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `解析失败 HTTP ${res.status}`);
  }
  return data;
}

function isExcelNameMapFile(file, buf) {
  const name = String(file?.name || "").toLowerCase();
  if (/\.(xlsx|xlsm)$/i.test(name)) return true;
  if (buf instanceof ArrayBuffer) {
    const u8 = new Uint8Array(buf);
    if (u8.length >= 2 && u8[0] === 0x50 && u8[1] === 0x4b) return true;
  }
  return false;
}

function isLikelyPageUrl(url) {
  const u = String(url).toLowerCase();
  if (/v\.douyin\.com|www\.douyin\.com|tiktok\.com|bilibili\.com|youtube\.com|youtu\.be/.test(u)) {
    return true;
  }
  // 封面图 / 非视频资源
  if (/\.(jpg|jpeg|png|gif|webp|bmp|svg|ico)(\?|#|$)/i.test(u)) return true;
  if (/\/video_cover(_multi)?\b/i.test(u)) return true;
  if (/\.(mp4|mov|mkv|webm|m4v|avi)(\?|#|$)/i.test(u)) return false;
  // 无扩展名的短链/落地页
  if (!/\.[a-z0-9]{2,5}(\?|#|$)/i.test(u.split("/").pop() || "")) return true;
  return false;
}

async function downloadViaPage(url, idx) {
  return new Promise((resolve, reject) => {
    const reqId = `dl_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const timer = setTimeout(() => {
      window.removeEventListener("message", onMsg);
      reject(new Error("页面取片超时（可改本地上传）"));
    }, 5 * 60 * 1000);
    function onMsg(ev) {
      if (ev?.data?.type !== "EVR_DOWNLOAD_DONE" || ev.data.reqId !== reqId) return;
      clearTimeout(timer);
      window.removeEventListener("message", onMsg);
      if (!ev.data.ok) {
        reject(new Error(ev.data.error || "页面取片失败"));
        return;
      }
      const name = sanitizeDisplayName(
        ev.data.name || urlDisplayNames.get(url) || "",
        url,
        idx,
      );
      resolve(
        new File([ev.data.buf], name, {
          type: ev.data.contentType || "video/mp4",
        }),
      );
    }
    window.addEventListener("message", onMsg);
    window.parent.postMessage(
      {
        type: "EVR_DOWNLOAD_URL",
        url,
        reqId,
        idx,
        displayName: displayNameForUrl(url, idx),
      },
      "*",
    );
  });
}

async function downloadViaBackgroundUpload(url, idx) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage(
      {
        type: "EVR_FETCH_UPLOAD",
        url,
        idx,
        baseUrl,
        displayName: displayNameForUrl(url, idx),
      },
      (resp) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        if (!resp?.ok) {
          reject(new Error(resp?.error || "带登录态取片失败"));
          return;
        }
        resolve(resp);
      },
    );
  });
}

async function downloadAsFile(url, idx) {
  if (isLikelyPageUrl(url) && !/\.(mp4|mov|mkv|webm|m4v)(\?|#|$)/i.test(url)) {
    throw new Error(
      `不是视频直链（如抖音短链无法直接下载）。请用素材站「下载」得到的 .mp4 地址，或先下载到电脑再上传`,
    );
  }
  // 1) 页面上下文取片（带素材站 Cookie/Referer，规避 CDN 403）
  try {
    return await downloadViaPage(url, idx);
  } catch (e1) {
    // 2) 扩展后台带 Cookie 取片并直接上传（返回 batch，不是 File）
    try {
      const uploaded = await downloadViaBackgroundUpload(url, idx);
      if (uploaded?.batch_dir) {
        return {
          __batch_dir: uploaded.batch_dir,
          name: displayNameForUrl(url, idx),
        };
      }
    } catch (e2) {
      // 3) 最后再试面板直连（通常仍会 403）
      try {
        const res = await fetch(url, { credentials: "include", redirect: "follow" });
        if (!res.ok) {
          throw new Error(
            `下载失败 HTTP ${res.status}（页面：${friendlyError(e1)}；登录态：${friendlyError(e2)}）`,
          );
        }
        const blob = await res.blob();
        if (!blob || blob.size < 1024) throw new Error("下载内容过小，可能不是视频");
        const name = displayNameForUrl(url, idx);
        return new File([blob], name, { type: blob.type || "video/mp4" });
      } catch (e3) {
        throw new Error(friendlyError(e3));
      }
    }
  }
  throw new Error("取片失败");
}

async function uploadFiles(fileList) {
  const fd = new FormData();
  fileList.forEach((f) => {
    fd.append("files", f, f.name);
    fd.append("relpaths", f.name);
  });
  const res = await fetch(`${baseUrl}/api/tools/video-review/upload`, {
    method: "POST",
    body: fd,
    credentials: "include",
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 || res.status === 403) {
    throw new Error("请登录 EVA 并确认对应模块及企业素材权限；免登录审核不授予 XMP 权限");
  }
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `上传失败 HTTP ${res.status}`);
  }
  return data;
}

async function refreshMeta() {
  try {
    const m = await api("/meta");
    if(m.protocol_version !== 2) throw new Error('EVA 后端版本未支持新版审核证据，请先升级本机服务；尚未提交模型');
    // 悬浮快审固定默认极速，不被平台「均衡」默认覆盖
    el.mode.value = "turbo";
    if (typeof m.default_lang === "string" && m.default_lang) el.lang.value = m.default_lang;
    modelApiReady=Boolean(m.has_api_key);
    catalogCandidateBackendSupported=m.supports_catalog_candidate_labels === true;
    serverOwnedQueueSupported=m.supports_durable_batch_queue === true;
    // Keep client-side batches bounded even if the server has a larger quota.
    // Leave one backend slot for other users/jobs.
    reviewConcurrencyLimit=Math.max(1,Math.min(3,Number(m.max_concurrent)||4));
    youtubeBackendSupported=Array.isArray(m.supported_viol_regions) &&
      m.supported_viol_regions.includes("youtube_channel");
    if (selectedViolRegion()==="youtube_channel" && !youtubeBackendSupported) {
      reviewWarning("当前 EVA 后端尚未启用 YouTube V1.0；已阻止该规则开审，以免被误按通用标准审核。");
    }
    const modelStatus=document.getElementById('modelStatus');
    if(modelStatus) {modelStatus.hidden=modelApiReady;modelStatus.textContent=modelApiReady ? '' : '当前连接的 EVA 服务尚无审核模型 API Key。可抓取视频，但暂不能开始付费审核；请管理员检查服务地址及公司共享模型配置。';}
    if (!modelApiReady) showBanner('当前 EVA 服务未配置审核模型 API Key（与 XMP 素材 API 权限无关）。', 'err');
    else showBanner('');
    refreshStartButton();
    await refreshReviewPolicy();
    return true;
  } catch (e) {
    modelApiReady=null;
    showBanner(friendlyError(e), "err");
    refreshStartButton();
    return false;
  }
}

async function importRemoteUrls(urls, labelPrefix, itemsWithNames, {lookup=true}={}) {
  const named = Array.isArray(itemsWithNames) ? itemsWithNames : [];
  for (const it of named) {
    if (it?.url) rememberUrlName(it.url, it.name);
  }
  let list = Array.from(new Set((urls || []).filter((u) => /^https?:\/\//i.test(u))));
  if (!list.length) {
    showBanner("未找到可用链接。请粘贴 mp4 直链，或勾选素材后抓取", "err");
    return false;
  }
  if (lookup) {
    const markUnknown=()=>{if(pagePlatform==='xmp') for(const url of list) if(![...xmpMaterials.values()].some(r=>MaterialIdentity.canonical(r.video_url)===MaterialIdentity.canonical(url))) storeMaterial({platform:'xmp',local_id:null,workspace_id:null,material_id:null,original_filename:null,video_url:url,url_status:'unresolved',metadata_source:'xmp_url',error_message:'CDN地址不足以确认原名，请补充真实Local ID后查询'});};
    try {
      for(let i=0;i<list.length;i+=100) {
        const result=await api('/materials/lookup-url',{apiPrefix:'/api/tools/xmp-creative',json:{urls:list.slice(i,i+100)}});
        for(const r of result.items || []) if(r.platform==='xmp' && r.local_id && r.url_status==='ready') {storeMaterial(r);list=list.map(u=>MaterialIdentity.canonical(u)===MaterialIdentity.canonical(r.requested_url) ? r.video_url : u);}
        const uncertain=(result.items || []).filter(r=>r.url_status!=='ready');
        if (uncertain.length) document.getElementById('materialScopeHint').textContent='部分链接无法唯一关联XMP身份；普通视频可照常审核，XMP原名需要补充Local ID。';
      }
    } catch { document.getElementById('materialScopeHint').textContent='链接未验证XMP身份；原始文件名未知。可补充Local ID后重新查询。'; }
    markUnknown();
    renderMaterialPreview();
  }
  const pageLike = list.filter((u) => isLikelyPageUrl(u));
  const ok = list.filter((u) => !isLikelyPageUrl(u));
  if (!ok.length) {
    showBanner(
      "这些不像视频直链（如抖音短链）。请用素材站下载得到的 .mp4 地址",
      "err",
    );
    return false;
  }
  const merged = Array.from(new Set([...urlBoxPending(), ...ok]));
  el.urlBox.value = merged.join("\n");
  renderMaterialPreview();
  let namedCount = 0;
  ok.forEach((u, i) => {
    const nice = urlDisplayNames.get(u);
    if (nice) namedCount += 1;
    const identities=materialRecords([u]);
    const labels=identities.length ? identities.map(r=>`${labelPrefix} · ${r.local_id} · ${r.original_filename}`) : [`${labelPrefix} · ${nice || fileNameFromUrl(u, i)}`];
    for(const label of labels) if(!items.includes(label)) items.push(label);
  });
  renderItems();
  const warn = pageLike.length ? `；已跳过 ${pageLike.length} 条非直链` : "";
  const nameHint = namedCount
    ? `；已识别 ${namedCount} 个素材名（审核结果将显示 name 而非 CDN 路径）`
    : "";
  showBanner(`已加入 ${ok.length} 条直链${warn}${nameHint}`, "ok");
  syncStartEnabled();
  return true;
}

async function startFromUrls(urls, urlHeaders, { clearUi = true, poll = true } = {}) {
  urls = await eligibleUrls(urls);
  if (!urls.length) return { skipped: true };
  const body = {
    urls,
    inputs: [],
    mode: el.mode.value,
    lang: el.lang.value || undefined,
    blooper: el.blooper.checked,
    cncheck: el.cncheck.checked,
    stylecheck: el.stylecheck.checked,
    contcheck: el.contcheck.checked,
    violcheck: el.violcheck.checked,
    viol_region: selectedViolRegion(),
    soft_continue: true,
    url_names: urlNamesPayload(urls),
    materials: materialRecords(urls),
    catalog_candidates: catalogCandidates(urls),
  };
  if (urlHeaders && Object.keys(urlHeaders).length) {
    body.url_headers = urlHeaders;
  }
  const r = await api("/start", {
    method: "POST",
    json: body,
  });
  jobId = r.job_id;
  if (clearUi) {
    el.urlBox.value = "";
    files = [];
    batches = [];
    items = [];
    urlDisplayNames.clear();
    xmpMaterials.clear(); renderMaterialPreview();
    renderItems();
  }
  showBanner(r.message || "已开始直链审核", "ok");
  if (poll && jobId) await pollJob(jobId);
  return r;
}

function preferAuthStream(url) {
  // Mobvista 等 CDN：带 Cookie 给服务端 Range 抽帧，避免整包「取片」
  try {
    const host = new URL(url).hostname.toLowerCase();
    return (
      /mobvista\.com$/i.test(host) ||
      /xmp-material/i.test(host) ||
      /material-cdn\./i.test(host) ||
      /\.aliyuncs\.com$/i.test(host) ||
      /\.amazonaws\.com$/i.test(host)
    );
  } catch {
    return false;
  }
}

/** @deprecated 旧名：曾强制整包下载 */
function preferBrowserDownload(url) {
  return preferAuthStream(url);
}

async function collectAuthHeaders(url) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage({ type: "EVR_COLLECT_AUTH", url }, (resp) => {
      if (chrome.runtime.lastError) {
        reject(new Error(chrome.runtime.lastError.message));
        return;
      }
      if (!resp?.ok) {
        reject(new Error(resp?.error || "无法读取素材站登录态"));
        return;
      }
      const headers = {};
      if (resp.cookie) headers.Cookie = resp.cookie;
      if (resp.referer) headers.Referer = resp.referer;
      if (resp.origin) headers.Origin = resp.origin;
      resolve(headers);
    });
  });
}

function catalogProgressStorageKey() {
  return CATALOG_PROGRESS_KEY + ":" + serviceScope;
}
async function saveCatalogProgress(urls) {
  const catalog = new Set(catalogInboxRows.map(r => MaterialIdentity.canonical(r.video_url)));
  const remaining = ReviewCache.unique(urls).filter(u => catalog.has(MaterialIdentity.canonical(u)));
  const progress = {
    version: 1, sourceUpdatedAt: catalogInboxUpdatedAt,
    sourceUrls: [...catalog], remaining, updatedAt: Date.now(),
  };
  await chrome.storage.local.set({ [catalogProgressStorageKey()]: progress });
  return progress;
}
async function loadCatalogInbox({ force = false } = {}) {
  try {
    const data = await catalogInbox.snapshot();
    const rows = data.items || [];
    const fingerprint = String(data.updated_at) + ":" + rows.length;
    if (!force && fingerprint === lastCatalogInboxFingerprint) {
      refreshPendingSummary();
      return true;
    }
    const catalogUrls = ReviewCache.unique(rows.filter(r => r.video_url && r.name).map(r => r.video_url));
    const catalogSet = new Set(catalogUrls.map(MaterialIdentity.canonical));
    // Do not bring submitted rows back merely because the CSV source stays in storage.
    const manualExtras = urlBoxPending().filter(u => !catalogSet.has(MaterialIdentity.canonical(u)));
    const key = catalogProgressStorageKey();
    const old = (await chrome.storage.local.get({ [key]: null }))[key];
    const oldValid = old?.version === 1 && Array.isArray(old.remaining) && Array.isArray(old.sourceUrls);
    const saved = await loadSubmitQueue();
    const queued = saved?.service === serviceScope && Array.isArray(saved.remaining) &&
      (!oldValid || Number(saved.updatedAt || 0) >= Number(old.updatedAt || 0))
      ? saved.remaining.filter(u => catalogSet.has(MaterialIdentity.canonical(u))) : null;
    let remaining;
    if (oldValid) {
      const seen = new Set(old.sourceUrls.map(MaterialIdentity.canonical));
      const added = catalogUrls.filter(u => !seen.has(MaterialIdentity.canonical(u)));
      remaining = ReviewCache.unique([...(queued ?? old.remaining), ...added])
        .filter(u => catalogSet.has(MaterialIdentity.canonical(u)));
    } else if (queued) {
      // Upgrade from v1.14.5: the durable remaining queue outranks the full CSV.
      remaining = queued;
    } else {
      // Legacy browser without a queue snapshot: prevent previously submitted
      // tasks (including partial and still pending) from being charged again.
      const snapshot = await reviewMessage("snapshot");
      const scope = snapshot.services?.[serviceScope] || {};
      const submitted = new Set(Object.values(scope.jobs || {}).flatMap(job =>
        (job.entries || []).map(entry => MaterialIdentity.canonical(entry.url))));
      remaining = catalogUrls.filter(u => !submitted.has(MaterialIdentity.canonical(u)));
    }
    catalogInboxRows = rows;
    catalogInboxUpdatedAt = Number(data.updated_at) || 0;
    lastCatalogInboxFingerprint = fingerprint;
    for (const row of rows) if (row.video_url && row.name) rememberUrlName(row.video_url, row.name);
    await saveCatalogProgress(remaining);
    el.urlBox.value = ReviewCache.unique([...remaining, ...manualExtras]).join("\n");
    renderItems();
    refreshPendingSummary();
    return true;
  } catch (e) {
    el.catalogImportInfo.textContent = "队列恢复失败（不会覆盖历史）：" + String(e.message || e);
    reviewCacheFailure = String(e.message || e);
    refreshStartButton();
    return false;
  }
}

// Click-to-open help, shared outside/Esc listener so popovers cannot conflict.
function toggleCatalogHelp(show) {
  el.catalogHelpPopup.hidden = !show;
  el.catalogHelpToggle.setAttribute("aria-expanded", show ? "true" : "false");
}
function toggleRuleHelp(show) {
  el.ruleHelpPopup.hidden = !show;
  el.ruleHelpToggle.setAttribute("aria-expanded", show ? "true" : "false");
}
el.catalogHelpToggle.addEventListener("click", event => {
  event.stopPropagation();
  const next = el.catalogHelpPopup.hidden;
  toggleRuleHelp(false);
  toggleCatalogHelp(next);
});
el.ruleHelpToggle.addEventListener("click", event => {
  event.stopPropagation();
  const next = el.ruleHelpPopup.hidden;
  toggleCatalogHelp(false);
  toggleRuleHelp(next);
});
document.addEventListener("pointerdown", event => {
  if (!el.catalogHelpPopup.hidden && !el.catalogHelpPopup.contains(event.target) &&
      !el.catalogHelpToggle.contains(event.target)) toggleCatalogHelp(false);
  if (!el.ruleHelpPopup.hidden && !el.ruleHelpPopup.contains(event.target) &&
      !el.ruleHelpToggle.contains(event.target)) toggleRuleHelp(false);
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (!el.catalogHelpPopup.hidden) {
    toggleCatalogHelp(false);
    el.catalogHelpToggle.focus();
  }
  if (!el.ruleHelpPopup.hidden) {
    toggleRuleHelp(false);
    el.ruleHelpToggle.focus();
  }
});

// This is a WORKSPACE clear, not just deleting a storage key. Preserve
// completed review evidence and reports, never cancel already-submitted jobs.
async function clearCurrentPendingReview() {
  if (submitBusy || xmpQueryBusy || clearingPendingQueue) {
    showBanner("当前正在导入或审核，请完成/停止当前操作后清空", "err");
    return false;
  }
  const urlCount = urlBoxPending().length;
  const count = catalogInboxRows.length;
  if (!window.confirm(
    "确认清空本次待审核素材？\n" +
    "将同时删除本次 EVA 导入 " + count + " 条缓存、输入框 " + urlCount +
    " 条链接、已关联 Local ID、其他待审核文件及本机未提交的续跑队列。\n" +
    "已质检历史、审核报告和已经提交到服务器的任务不会删除或取消。"
  )) return false;
  clearingPendingQueue = true;
  refreshPendingSummary();
  try {
    await catalogInbox.clear();
    // Clear only this EVA service's paused submission; do not touch other services.
    await chrome.storage.local.remove(QUEUE_KEY + ":" + serviceScope);
    await chrome.storage.local.remove(catalogProgressStorageKey());
    const legacy = await chrome.storage.local.get({ [QUEUE_KEY]: null });
    if (legacy[QUEUE_KEY]?.service === serviceScope) await chrome.storage.local.remove(QUEUE_KEY);
    el.urlBox.value = "";
    files = [];
    batches = [];
    items = [];
    xmpMaterials.clear();
    urlDisplayNames.clear();
    selectionIncomplete = false;
    pageLinkOnlyReview = false;
    operationSummary = "";
    operationStats = null;
    document.getElementById("confirmMaterials").checked = false;
    document.getElementById("materialScopeHint").textContent = "";
    catalogInboxRows = [];
    catalogInboxUpdatedAt = 0;
    lastCatalogInboxFingerprint = "";
    toggleCatalogHelp(false);
    renderMaterialPreview();
    renderItems();
    const refreshed = await loadCatalogInbox({ force: true });
    if (!refreshed) throw new Error("清空存储后刷新状态失败");
    showBanner("已清空本次待审核素材；已质检历史和报告保留，没有取消已提交任务。", "ok");
    return true;
  } catch (e) {
    showBanner("未能完整清空待审核素材：" + String(e.message || e) +
      "。请点击「刷新状态」复核；没有删除已质检历史。", "err");
    return false;
  } finally {
    clearingPendingQueue = false;
    syncStartEnabled();
  }
}
el.catalogImportClear.addEventListener("click", () => void clearCurrentPendingReview());
el.catalogRefresh.addEventListener("click", async () => {
  if (submitBusy || xmpQueryBusy || clearingPendingQueue) return;
  const ok = await loadCatalogInbox({ force: true });
  renderMaterialPreview();
  syncStartEnabled();
  showBanner(ok
    ? "已刷新本地待审核队列；没有调用模型，也不会覆盖已质检历史。"
    : "刷新失败，请检查扩展本地存储是否可用。", ok ? "ok" : "err");
});

async function loadSubmitQueue() {
  try {
    const scopedKey = `${QUEUE_KEY}:${serviceScope}`;
    const progressKey = catalogProgressStorageKey();
    const data = await chrome.storage.local.get({
      [scopedKey]: null, [QUEUE_KEY]: null, [progressKey]: null,
    });
    const q = data[scopedKey] || data[QUEUE_KEY];
    if (!q || !Array.isArray(q.remaining) || !q.remaining.length) return null;
    const progress = data[progressKey];
    if (progress?.version === 1 && Array.isArray(progress.remaining) &&
        Array.isArray(progress.sourceUrls) &&
        Number(progress.sourceUpdatedAt) === catalogInboxUpdatedAt &&
        Number(progress.updatedAt || 0) > Number(q.updatedAt || 0)) {
      // Crash window: progress was saved after the old batch queue snapshot.
      // Preserve any independently pasted URLs, not stale CSV rows.
      const source = new Set(progress.sourceUrls.map(MaterialIdentity.canonical));
      const manual = q.remaining.filter(u => !source.has(MaterialIdentity.canonical(u)));
      const remaining = ReviewCache.unique([...progress.remaining, ...manual]);
      return remaining.length ? { ...q, remaining } : null;
    }
    return q;
  } catch {
    return null;
  }
}

async function saveSubmitQueue(payload) {
  // Disk/quota failure must not be hidden before the next paid batch.
  await chrome.storage.local.set({ [`${QUEUE_KEY}:${serviceScope}`]: payload });
}

async function clearSubmitQueue() {
  try {
    await chrome.storage.local.remove(`${QUEUE_KEY}:${serviceScope}`);
  } catch {
    /* ignore */
  }
}

function reviewOptionsPayload() {
  return {
    mode: el.mode.value,
    lang: el.lang.value || undefined,
    blooper: el.blooper.checked,
    cncheck: el.cncheck.checked,
    stylecheck: el.stylecheck.checked,
    contcheck: el.contcheck.checked,
    violcheck: el.violcheck.checked,
    viol_region: selectedViolRegion(),
    soft_continue: true,
  };
}

async function refreshReviewPolicy() {
  if (selectedViolRegion()==="youtube_channel" && !youtubeBackendSupported) {
    reviewVersion=null;
    throw new Error("当前 EVA 审核后端尚未支持 YouTube 频道规则 V1.0；未调用模型");
  }
  const response=await api('/policy',{json:reviewOptionsPayload()});
  if(response.protocol_version!==2 || !/^vr2:[a-f0-9]{64}$/.test(response.review_version || '')) {
    reviewVersion=null;throw new Error('EVA 后端尚未支持新版审核证据，请升级本机服务后再试');
  }
  reviewVersion=response.review_version;
}

async function startJobWithWait(body) {
  throwIfCancelled();
  return api('/start',{method:'POST',json:body});
}

// The service has a global concurrency cap. A single "Start review" action
// may submit many batches, but it must not submit batch 5 while batches 1–4
// are still running. This only polls existing read-only job status. It never
// retries a rejected/uncertain /start or launches a job in the background.
async function waitForReviewSlot(activeJobIds, limit = reviewConcurrencyLimit) {
  const finalStates = new Set(["success","partial","failed","cancelled","canceled","stopped","timeout"]);
  const validInProgress = new Set(["running","queued","pending"]);
  let consecutiveOutages = 0;
  // Query lightweight, access-controlled status endpoints IN PARALLEL. A
  // transient 10-second GET timeout must not be mistaken for a failed /start.
  // Valid running jobs can legitimately take a long time. Do not impose a
  // 20-minute queue timeout while the server continues reporting progress.
  // Never abandon already accepted server jobs merely due to VPN fluctuation.
  // Users can explicitly cancel, and the queue remains durable in local storage
  // if Chrome closes. No extra /start is sent during waiting.
  while (activeJobIds.length >= limit) {
    throwIfCancelled();
    const ids = activeJobIds.slice();
    const results = await Promise.allSettled(ids.map(id =>
      api("/jobs/" + encodeURIComponent(id) + "/status", {timeoutMs:20000})));
    const finished = new Set();
    let readable = 0;
    for (let i=0;i<results.length;i++) {
      const r=results[i];
      if (r.status === "fulfilled") {
        const state = String(r.value?.status || "");
        if (!finalStates.has(state) && !validInProgress.has(state))
          throw new Error("任务状态未知，已暂停后续开审，待审核队列已保存。");
        readable++;
        if (finalStates.has(state)) finished.add(ids[i]);
      } else {
        const message = friendlyError(r.reason);
        // Auth, missing job and data issues are NOT transient. Never continue
        // submitting while the owner or provenance of a job is uncertain.
        if (!/超时|timeout|abort|network|网络|failed to fetch|fetch failed|ECONN/i.test(message))
          throw new Error("无法确认已有审核任务状态：" + message + "；尚未提交的队列已保存。");
      }
    }
    for (let i=activeJobIds.length-1;i>=0;i--) {
      if (finished.has(activeJobIds[i])) activeJobIds.splice(i,1);
    }
    if (activeJobIds.length<limit) return;
    if (readable === 0) {
      consecutiveOutages++;
      showBanner("无法读取服务器任务状态，VPN/网络恢复后自动继续查询原任务；没有重新提交或重复计费（断线次数 " + consecutiveOutages + "）…", "ok");
    } else {
      consecutiveOutages = 0;
      showBanner("已有 " + activeJobIds.length + " 批正在处理（限额 " + limit +
        "），等待释放位置后再提交下一批；未重复开审…", "ok");
    }
    await sleep(consecutiveOutages > 3 ? Math.min(30000, 4000 * consecutiveOutages) : 4000);
  }
}
async function submitServerOwnedBatch(urls) {
  // The entire name map is accepted atomically before any model call. Neither
  // refresh nor the MV3 service-worker lifetime owns the subsequent queue.
  const complete = Array.from(new Set(urls.filter(u => /^https?:\/\//i.test(u))));
  if (!complete.length) return;
  const names = urlNamesPayload(complete);
  const candidates = catalogCandidates(complete);
  const opts = reviewOptionsPayload();
  const options = {...opts,review_version:reviewVersion,save_to_selected_folder:el.reportAuto.checked};
  const service = serviceScope;
  // Persist idempotency token BEFORE network transmission; an uncertain 200
  // response never creates a fresh paid batch on retry.
  const bytes = await crypto.subtle.digest("SHA-256",new TextEncoder().encode(
    JSON.stringify([service,complete,names,options,candidates])));
  const fingerprint = Array.from(new Uint8Array(bytes),x=>x.toString(16).padStart(2,"0")).join("");
  const key = SERVER_BATCH_RECEIPT_KEY + ":" + service;
  const stored = (await chrome.storage.local.get({[key]:{}}))[key] || {};
  const clientKey = stored[fingerprint]?.clientKey || crypto.randomUUID();
  stored[fingerprint] = {clientKey,createdAt:Date.now(),batchId:stored[fingerprint]?.batchId || null};
  await chrome.storage.local.set({[key]:stored});
  const accepted = await api("/batches",{
    base:baseUrl,method:"POST",timeoutMs:120000,
    json:{client_key:clientKey,urls:complete,url_names:names,
          catalog_candidates:candidates,...options},
  });
  if (!accepted.batch_id) throw new Error("服务端尚未确认完整任务入库，请勿重新创建任务");
  stored[fingerprint].batchId=accepted.batch_id;
  await chrome.storage.local.set({[key]:stored});
  el.urlBox.value="";
  files=[];batches=[];items=[];
  xmpMaterials.clear();renderMaterialPreview();renderItems();
  showBanner("整批 " + accepted.total_items + " 条视频已交给 EVA 后台（总任务 " +
      accepted.batch_id.slice(0,8) + "），可关闭插件或刷新。审核进度请查看 EVA 视频审核任务页。","ok");
  syncStartEnabled();
  // Do not keep the extension at "准备中" while clearing large Chrome caches.
  // The server has already committed the manifest and the idempotency receipt
  // is persisted before this non-critical local cleanup is scheduled.
  void clearSubmitQueue().catch(e => reviewWarning(
    "后台任务已提交成功，但旧插件待提交缓存清理失败：" + explainExtensionError(e)
  ));
}

async function showServerBatchStatus() {
  if (!serverOwnedQueueSupported || submitBusy) return;
  try {
    const r=await api("/batches?limit=5",{base:baseUrl,timeoutMs:12000});
    const first=(r.items || [])[0];
    if (!first) return;
    const count=first.parts || {};
    const complete=(count.done || 0)+(count.done_partial || 0);
    const total=first.total_parts || 0;
    if (first.status==="success") {
      showBanner("后台审核已完成：" + first.total_items + " 条，" + total +
          " 批全部结束。请前往 EVA 视频审核页面查看并下载报告。","ok");
    } else if(first.status==="partial") {
      showBanner("整批审核已完成，但有 " + (count.done_partial || 0) +
        " 批包含失败视频。请查看异常报告，已完成素材不会自动重复审核。","err");
    } else if(first.status==="attention") {
      showBanner("后台审核需要处理：" + first.batch_id.slice(0,8) +
          "。已暂停未提交的批次，防止重复计费。请在 EVA 查看异常任务。","err");
    } else if(first.status==="queued") {
      showBanner("服务端审核中：" + complete + "/" + total +
          " 批完成，浏览器关闭后任务继续执行。","ok");
    }
  } catch (e) {
    // Do not claim a job stopped because the browser is offline.
  }
}

async function startViaAuthStream(urls) {
  urls = await eligibleUrls(urls);
  if (!urls.length) return;
  if (serverOwnedQueueSupported) {
    if (materialRecords(urls).length)
      throw new Error("官方素材身份须采用已验收的官方核验流程；不能当作普通候选直链提交");
    // Central-catalog candidates travel as UNVERIFIED snapshots. Only the
    // Mac mini worker calls the official API and can release paid work.
    return submitServerOwnedBatch(urls);
  }
  showBanner("携带素材站登录态 · 直链抽帧（不整包下载）…", "ok");
  throwIfCancelled();
  let headers = {};
  try {
    headers = await collectAuthHeaders(urls[0]);
  } catch {
    headers = {};
  }
  throwIfCancelled();
  if (!materialRecords(urls).length && !catalogCandidates(urls).length &&
      !headers.Cookie && !headers.Referer) {
    throw new Error("未读到素材站 Cookie，请先在当前页登录后再审");
  }

  const CHUNK = 40;
  const allUrls = Array.from(new Set((urls || []).filter((u) => /^https?:\/\//i.test(u))));
  const namesSnapshot = { ...urlNamesPayload(allUrls) };
  const materialsSnapshot=materialRecords(allUrls).map(r=>({...r}));
  const opts = reviewOptionsPayload();
  const total = allUrls.length;
  let remaining = allUrls.slice();
  const jobIds = [];
  const activeJobIds = [];
  let submitted = 0;

  const persist = async () => {
    // Save before submitting additional paid jobs; refresh only restores this.
    await saveCatalogProgress(remaining);
    if (!remaining.length) {
      await clearSubmitQueue();
      el.urlBox.value = "";
      return;
    }
    await saveSubmitQueue({
      service: serviceScope,
      remaining,
      names: namesSnapshot,
      materials: MaterialIdentity.forUrls(materialsSnapshot,remaining),
      options: opts,
      total,
      submitted,
      updatedAt: Date.now(),
    });
    // 输入框保留未提交链接，便于中断后续跑
    el.urlBox.value = remaining.join("\n");
  };

  await persist();

  try {
    while (remaining.length) {
      throwIfCancelled();
      await waitForReviewSlot(activeJobIds);
      const candidates = remaining.slice(0, CHUNK);
      const part = await eligibleUrls(candidates, { stats: false, entries: MaterialIdentity.entries(materialsSnapshot,candidates,url=>({url,reportName:namesSnapshot[url]})) });
      if (!part.length) {
        remaining = remaining.slice(candidates.length);
        await persist();
        continue;
      }
      const partNames = {};
      for (const u of part) {
        if (namesSnapshot[u]) partNames[u] = namesSnapshot[u];
      }
      const doneCount = total - remaining.length;
      showBanner(
        `直链开审 ${Math.min(doneCount + part.length, total)}/${total}（已提交 ${jobIds.length} 批，排队不等你重试）…`,
        "ok",
      );
      if (jobIds.length > 0) await sleep(400);

      const body = {
        urls: part,
        inputs: [],
        ...opts,
        url_names: partNames,
        materials: MaterialIdentity.forUrls(materialsSnapshot,part),
        catalog_candidates: catalogCandidates(part),
        url_headers: headers,
        save_to_selected_folder: el.reportAuto.checked,
      };
      const r = await startJobWithWait(body, {
        label: `第 ${jobIds.length + 1} 批`,
      });
      if (r?.job_id) {
        jobIds.push(r.job_id);
        activeJobIds.push(r.job_id);
        jobId = r.job_id;
      }
      submitted += part.length;
      remaining = remaining.slice(candidates.length);
      await persist();
    }

    await clearSubmitQueue();
    el.urlBox.value = "";
    files = [];
    batches = [];
    items = [];
    xmpMaterials.clear(); renderMaterialPreview();
    // 保留 urlDisplayNames，方便结果对照；队列已清空
    renderItems();
    showBanner(`已全部提交 ${jobIds.length} 批直链审核（共 ${total} 条）`, "ok");
    if (jobId) await pollJob(jobId);
  } catch (e) {
    await persist();
    if (/已停止/.test(e instanceof Error ? e.message : String(e || ""))) {
      showBanner(
        `已停止 · 剩余 ${remaining.length}/${total} 条已保存，再点「开始审核」将从未完成处继续`,
        "ok",
      );
      syncStartEnabled();
      return;
    }
    throw e;
  }
}

/** 有限并发执行（不中断已在跑的任务；仅加速本面板后续取片） */
async function mapPool(items, concurrency, worker) {
  const list = Array.from(items || []);
  const n = Math.max(1, Math.min(concurrency || 3, list.length || 1));
  const out = new Array(list.length);
  let next = 0;
  async function run() {
    while (next < list.length) {
      throwIfCancelled();
      const i = next;
      next += 1;
      out[i] = await worker(list[i], i);
    }
  }
  await Promise.all(Array.from({ length: n }, () => run()));
  return out;
}

/**
 * 整包取片兜底：并行取片 → 立刻上传 → 攒满一块就开审（边传边审）。
 * 不依赖重启后端；进行中的其它上传/审核不受影响。
 */
async function startViaBrowserDownload(urls) {
  urls = await eligibleUrls(urls);
  if (!urls.length) return;
  const total = urls.length;
  const concurrency = Math.min(3, Math.max(1, total));
  showBanner(`整包取片兜底（并行 ${concurrency}，边传边审）…`, "ok");
  const errors = [];
  const pendingInputs = [];
  let done = 0;
  let startedJobs = 0;
  const REVIEW_CHUNK = 8;

  async function flushReview(force) {
    throwIfCancelled();
    if (!pendingInputs.length) return;
    if (!force && pendingInputs.length < REVIEW_CHUNK) return;
    const pendingChunk = pendingInputs.splice(0, pendingInputs.length);
    const allowed = new Set(await eligibleUrls(pendingChunk.map(x => x.url), { stats: false }));
    const records = pendingChunk.filter(x => allowed.has(x.url));
    if (!records.length) return;
    const chunk = records.map(x => x.input);
    startedJobs += 1;
    showBanner(
      `边传边审：提交第 ${startedJobs} 批（${chunk.length} 个）· 已取片 ${done}/${total}`,
      "ok",
    );
    const r = await api("/start", {
      method: "POST",
      reviewEntries: reviewEntries(records.map(x => x.url), Object.fromEntries(records.map(x => [x.url, x.name]))),
      json: {
        inputs: chunk,
        mode: el.mode.value,
        lang: el.lang.value || undefined,
        blooper: el.blooper.checked,
        cncheck: el.cncheck.checked,
        stylecheck: el.stylecheck.checked,
        contcheck: el.contcheck.checked,
        violcheck: el.violcheck.checked,
        viol_region: selectedViolRegion(),
        soft_continue: true,
      },
    });
    jobId = r.job_id || jobId;
  }

  await mapPool(urls, concurrency, async (url, i) => {
    throwIfCancelled();
    showBanner(`取片 ${done + 1}/${total}（并行 ${concurrency}）…`, "ok");
    try {
      const got = await downloadAsFile(url, i);
      throwIfCancelled();
      if (got && got.__batch_dir) {
        pendingInputs.push({ input: got.__batch_dir, url, name: got.name });
      } else if (got instanceof File) {
        const uploaded = await uploadFiles([got]);
        if (uploaded.batch_dir) pendingInputs.push({ input: uploaded.batch_dir, url, name: got.name });
      }
      done += 1;
      await flushReview(false);
    } catch (e) {
      if (cancelRequested || /已停止/.test(e instanceof Error ? e.message : String(e || ""))) {
        throw new Error("已停止");
      }
      done += 1;
      errors.push(friendlyError(e));
    }
  });

  await flushReview(true);

  if (!startedJobs) {
    throw new Error(
      errors[0] || "取片失败（CDN 403）。请确认已登录素材站，或先下载到本地再上传",
    );
  }

  el.urlBox.value = "";
  files = [];
  batches = [];
  items = [];
  urlDisplayNames.clear();
  renderItems();
  showBanner(
    `已提交 ${startedJobs} 批审核` + (errors.length ? `（${errors.length} 个链接失败）` : ""),
    "ok",
  );
  if (jobId) await pollJob(jobId);
}

async function uploadLocalFiles() {
  const chunk = 12;
  for (let i = 0; i < files.length; i += chunk) {
    const part = files.slice(i, i + chunk);
    showBanner(`上传中… ${Math.min(i + part.length, files.length)}/${files.length}`, "ok");
    const data = await uploadFiles(part);
    batches.push(data.batch_dir);
  }
}

async function pollJob(id) {
  if (pollTimer) clearTimeout(pollTimer);
  const generation = ++pollGeneration;
  let finished = false;
  let transientReadErrors = 0;
  const tick = async () => {
    if (generation !== pollGeneration || finished) return;
    if (cancelRequested) {
      clearInterval(pollTimer);
      pollTimer = null;
      el.btnStart.disabled = false;
      el.btnStop.disabled = true;
      showBanner("已停止", "ok");
      syncStartEnabled();
      return;
    }
    try {
      // Avoid expensive full logs while the paid job is still running.
      // Poll only the status field; detailed reports are read once terminal.
      const state = await api("/jobs/" + encodeURIComponent(id) + "/status", {timeoutMs:20000});
      const terminal = ["success","partial","failed","cancelled","canceled","stopped","timeout"].includes(state.status);
      const j = terminal
        ? await api("/jobs/" + encodeURIComponent(id), {timeoutMs:30000})
        : state;
      transientReadErrors = 0;
      if (generation !== pollGeneration) return;
      const vc = Number(j.video_count) || 0;
      const logs = Array.isArray(j.logs) ? j.logs : [];
      const lastLog = logs.length ? logs[logs.length - 1] : "";
      const status = j.status || "running";
      const shortId = (j.job_id || id).slice(0, 10);
      const head = [status, vc ? `${vc} 个视频` : "", shortId].filter(Boolean).join(" · ");
      if (!["success","partial","failed","cancelled","canceled","stopped","timeout"].includes(status)) {
        showBanner(lastLog ? `${head} · ${String(lastLog).slice(0, 48)}` : head, "ok");
      }
      const paths = j.report_paths || [];
      if (["success","partial","failed"].includes(j.status) && paths.length) {
        finished = true;
        reportUrl = `${baseUrl}/api/tools/video-review/jobs/${encodeURIComponent(id)}/report?idx=0`;
        el.btnStart.disabled = false;
        if (operationJobs.size <= 1) el.btnStop.disabled = true;
        await rememberJob({
          job_id: j.job_id || id,
          summary: j.input_summary || `任务 ${shortId}`,
          video_count: vc,
          report_count: paths.length,
          at: Date.now(),
          page_host: pageHost || "",
          status: j.status,
        });
        showBanner(
          `${j.status === "success" ? "审核完成" : "审核未全部完成，请查看异常原因"} · ${paths.length} 份报告，已记入「结果」可随时下载`,
          j.status === "success" ? "ok" : "err",
        );
        clearInterval(pollTimer);
        pollTimer = null;
        await loadResultPreview(id);
      } else if (["failed", "cancelled", "canceled", "stopped", "timeout"].includes(j.status)) {
        finished = true;
        el.btnStart.disabled = false;
        if (operationJobs.size <= 1) el.btnStop.disabled = true;
        showBanner(j.error_summary || "审核失败", "err");
        clearInterval(pollTimer);
        pollTimer = null;
      }
    } catch (e) {
      const reason = friendlyError(e);
      if (/超时|timeout|abort|failed to fetch|networkerror|网络|ECONN|扩展后台无响应/i.test(reason)) {
        transientReadErrors += 1;
        // A slow GET is not evidence of a failed or resubmittable job.
        showBanner("任务已提交，进度同步暂时较慢（第 " + transientReadErrors +
          " 次重试）；会自动查询原任务，不会重新调用模型。", "ok");
      } else {
        showBanner("无法读取当前任务进度：" + reason + "；请从历史任务核对。", "err");
      }
    }
    if (!finished && !cancelRequested && generation === pollGeneration)
      pollTimer = setTimeout(tick, transientReadErrors >= 2 ? 15000 : 5000);
  };
  await tick();
}

el.drop.addEventListener("click", (e) => {
  if (e.target === el.drop || e.target.tagName === "P") el.file.click();
});
el.file.addEventListener("change", () => {
  addLocalFiles(el.file.files);
  el.file.value = "";
});

["dragenter", "dragover"].forEach((t) => {
  el.drop.addEventListener(t, (e) => {
    e.preventDefault();
    el.drop.classList.add("is-over");
  });
});
["dragleave", "drop"].forEach((t) => {
  el.drop.addEventListener(t, (e) => {
    e.preventDefault();
    el.drop.classList.remove("is-over");
  });
});

el.drop.addEventListener("drop", async (e) => {
  const fileList = e.dataTransfer?.files;
  if (fileList && fileList.length) {
    addLocalFiles(fileList);
    return;
  }
  const urls = extractUrlsFromDataTransfer(e.dataTransfer);
  if (urls.length) {
    await importRemoteUrls(urls, "链接");
    return;
  }
  showBanner("拖入无效。请勾选素材点「抓取本页选中」，或粘贴 mp4 直链", "err");
});

el.urlBox.addEventListener("input", () => syncStartEnabled());
el.urlBox.addEventListener("paste", () => {
  window.setTimeout(() => {
    const ta = el.urlBox;
    if (!ta) return;
    let v = String(ta.value || "").replace(/\s+$/g, "");
    if (v.length) {
      ta.value = `${v}\n`;
      const pos = ta.value.length;
      try {
        ta.setSelectionRange(pos, pos);
      } catch {
        /* ignore */
      }
    }
    syncStartEnabled();
  }, 0);
});
el.urlBox.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    void onAddUrls();
  }
});

let csvImportMode = "names";

async function nameMapQueueBlocker() {
  const saved = await loadSubmitQueue();
  return EvrNameMapQueue.queueBlockReason({
    busy: submitBusy || xmpQueryBusy || clearingPendingQueue,
    localFiles: files.length,
    pendingUrls: urlBoxPending().length,
    catalogRows: catalogInboxRows.length,
    stagedBatches: batches.length,
    resumedUrls: saved?.service === serviceScope ? (saved.remaining || []).length : 0,
  });
}

async function enqueueNameMapUrls(urls, filename) {
  const blocked = await nameMapQueueBlocker();
  if (blocked) throw new Error(blocked);
  const prepared = EvrNameMapQueue.prepare(urls, {
    isPageUrl: isLikelyPageUrl,
    canonical: MaterialIdentity.canonical,
  });
  if (!prepared.urls.length) throw new Error("名称表没有可用于审核的视频直链，请检查 video_url 列");
  const warning = prepared.invalid ? `，跳过非视频/无效链接 ${prepared.invalid} 条` : "";
  if (!window.confirm(
      `名称表 ${filename} 共识别 ${prepared.urls.length} 条待审核视频${warning}。\n` +
      "只加入待审核队列，当前不会调用审核模型或扣费。确定加入？"
  )) {
    showBanner("已保留名称映射，未把表中视频加入审核队列，也没有调用模型", "ok");
    return false;
  }
  // Only prepare pending input; no model request or charge occurs during import.
  // Avoid 3,786 per-row DOM tags (quadratic items.includes and sidebar freeze).
  el.urlBox.value = prepared.urls.join("\n");
  items = [`名称表 · ${filename} · ${prepared.urls.length} 条待审核视频`];
  renderItems();
  syncStartEnabled();
  const extra = prepared.duplicates ? `，去重 ${prepared.duplicates} 条` : "";
  showBanner(`已从名称表加入 ${prepared.urls.length} 条视频${warning}${extra}；请核对审核平台和规则，再点击开始审核。尚未提交模型任务。`, "ok");
  return true;
}

el.btnCsvNames?.addEventListener("click", () => {
  csvImportMode = "names";
  el.csvFile?.click();
});

el.btnCsvQueue?.addEventListener("click", async () => {
  try {
    const blocked = await nameMapQueueBlocker();
    if (blocked) throw new Error(blocked);
    csvImportMode = "queue";
    el.csvFile?.click();
  } catch (e) {
    showBanner(e instanceof Error ? e.message : String(e), "err");
  }
});

el.csvFile?.addEventListener("change", () => {
  const f = el.csvFile.files?.[0];
  if (!f) return;
  const queueFromMap = csvImportMode === "queue";
  csvImportMode = "names";
  void (async () => {
    try {
      if (queueFromMap) {
        const blocked = await nameMapQueueBlocker();
        if (blocked) throw new Error(blocked);
      }
      const lower = String(f.name || "").toLowerCase();
      if (lower.endsWith(".xls") && !lower.endsWith(".xlsx") && !lower.endsWith(".xlsm")) {
        throw new Error("暂不支持旧版 .xls，请另存为 .xlsx 或 CSV UTF-8");
      }

      const useServer =
        lower.endsWith(".xlsx") || lower.endsWith(".xlsm") || isExcelNameMapFile(f);

      if (useServer) {
        showBanner("正在解析 Excel…", "ok");
        const data = await uploadNameMapFile(f);
        const r = applyNamesFromMappings(data.mappings || {}, {
          alsoAddUrls: false,
          labelPrefix: "XLSX",
        });
        const msg = `已映射 ${r.urls.length} 条（Excel · 名称列=${data.name_header || "name"}）`;
        const joined = queueFromMap ? await enqueueNameMapUrls(r.urls, f.name) : false;
        if (!queueFromMap) showBanner(msg + "；未加入待审核队列", "ok");
        if (el.csvHint) {
          el.csvHint.hidden = false;
          el.csvHint.textContent = `${f.name} · ${msg}。${joined ? "表中视频已加入待审核队列（未调用模型）。" : "仅名称映射；如需审核表中视频，选择「从名称表加入待审核」。"}`;
        }
        return;
      }

      const buf = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error("读取文件失败"));
        reader.readAsArrayBuffer(f);
      });
      if (!(buf instanceof ArrayBuffer)) throw new Error("读取文件失败");

      if (isExcelNameMapFile(f, buf)) {
        showBanner("正在解析 Excel…", "ok");
        const data = await uploadNameMapFile(f);
        const r = applyNamesFromMappings(data.mappings || {}, {
          alsoAddUrls: false,
          labelPrefix: "XLSX",
        });
        const msg = `已映射 ${r.urls.length} 条（Excel · 名称列=${data.name_header || "name"}）`;
        const joined = queueFromMap ? await enqueueNameMapUrls(r.urls, f.name) : false;
        if (!queueFromMap) showBanner(msg + "；未加入待审核队列", "ok");
        if (el.csvHint) {
          el.csvHint.hidden = false;
          el.csvHint.textContent = `${f.name} · ${msg}。${joined ? "表中视频已加入待审核队列（未调用模型）。" : "仅名称映射；如需审核表中视频，选择「从名称表加入待审核」。"}`;
        }
        return;
      }

      try {
        const text = decodeCsvArrayBuffer(buf);
        const r = applyNamesFromCsvText(text, { alsoAddUrls: false });
        const msg = `已映射 ${r.urls.length} 条（名称列=${r.nameHeader}，分隔符=${r.delim}）`;
        const joined = queueFromMap ? await enqueueNameMapUrls(r.urls, f.name) : false;
        if (!queueFromMap) showBanner(msg + "；未加入待审核队列", "ok");
        if (el.csvHint) {
          el.csvHint.hidden = false;
          el.csvHint.textContent = `${f.name} · ${msg}。${joined ? "表中视频已加入待审核队列（未调用模型）。" : "仅名称映射；如需审核表中视频，选择「从名称表加入待审核」。"}`;
        }
      } catch (e) {
        if (e instanceof Error && e.message === "XLSX_NEED_SERVER") {
          const data = await uploadNameMapFile(f);
          const r = applyNamesFromMappings(data.mappings || {}, {
            alsoAddUrls: false,
            labelPrefix: "XLSX",
          });
          const msg = `已映射 ${r.urls.length} 条（Excel · 名称列=${data.name_header || "name"}）`;
          const joined = queueFromMap ? await enqueueNameMapUrls(r.urls, f.name) : false;
          if (!queueFromMap) showBanner(msg + "；未加入待审核队列", "ok");
          if (el.csvHint) {
            el.csvHint.hidden = false;
            el.csvHint.textContent = `${f.name} · ${msg}。${joined ? "表中视频已加入待审核队列（未调用模型）。" : "仅名称映射；如需审核表中视频，选择「从名称表加入待审核」。"}`;
          }
          return;
        }
        throw e;
      }
    } catch (e) {
      showBanner(e instanceof Error ? e.message : "名称表解析失败", "err");
      if (el.csvHint) {
        el.csvHint.hidden = false;
        el.csvHint.textContent =
          "支持 .csv / .xlsx（含 name + video_url/file_url）。推荐 EvaDance 导出的 export_all_* 表。";
      }
    } finally {
      el.csvFile.value = "";
    }
  })();
});

async function requestPageCapture(previewIds=[]) {
  const captureRequestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  return await new Promise((resolve) => {
    // Real XMP drawer rendering/closing took 58.6 s for five items. The old
    // 35.5 s parent deadline discarded a valid, identity-checked late response.
    // Child polling deadlines do not include synchronous page work or delayed
    // browser timers. Keep a bounded budget with room for that overhead.
    const timeoutMs=previewIds.length ? Math.min(660000,Math.max(60000,previewIds.length*30000+10000)) : 5000;
    const timer = window.setTimeout(() => {window.removeEventListener('message',onMsg);resolve(null);}, timeoutMs);
    function onMsg(ev) {
      if(ev?.data?.type==='EVR_COLLECTED') console.info('EVA capture received',JSON.stringify({parent:ev.source===window.parent,matching:ev.data.requestId===captureRequestId,requestId:ev.data.requestId,expected:captureRequestId}));
      if(ev.source===window.parent && ev?.data?.type==='EVR_CAPTURE_PROGRESS' && ev.data.requestId===captureRequestId) showBanner(`正在读取预览视频地址 ${ev.data.current}/${ev.data.total}…`,'ok');
      if (ev.source !== window.parent || ev?.data?.type !== "EVR_COLLECTED" || ev.data.requestId!==captureRequestId) return;
      window.clearTimeout(timer);
      window.removeEventListener("message", onMsg);
      resolve({
        urls: Array.isArray(ev.data.urls) ? ev.data.urls : [],
        items: Array.isArray(ev.data.items) ? ev.data.items : [],
        selectionInfo: ev.data.selectionInfo,
        error: ev.data.error,
      });
    }
    window.addEventListener("message", onMsg);
    try {
      window.parent.postMessage({ type: "EVR_REQUEST_COLLECT", requestId:captureRequestId, previewIds }, "*");
    } catch {
      window.clearTimeout(timer);
      window.removeEventListener("message", onMsg);
      resolve(null);
    }
  });

}

el.btnGrab.addEventListener("click", async () => {
  if(xmpQueryBusy || submitBusy) return;
  showBanner("正在抓取本页选中素材…", "ok");
  xmpQueryBusy=true;renderMaterialPreview();syncStartEnabled();
  const collected=await requestPageCapture();
  xmpQueryBusy=false;renderMaterialPreview();syncStartEnabled();
  if (!collected && pagePlatform==='xmp') {
    selectionIncomplete=true;
    xmpMaterials.clear();el.urlBox.value='';
    renderMaterialPreview();syncStartEnabled();
    showBanner('抓取超时或插件失去连接，请刷新 XMP 页面后重试。旧素材已移除，未提交审核。','err');
    return;
  }
  const selected = (collected?.items || []).filter(r=>r.platform==='xmp');
  if (selected.length) {
    selectionIncomplete=collected.selectionInfo?.complete === false;
    // A new capture replaces the previous selection; saved history remains untouched.
    // A new XMP selection replaces the entire previous input, including stale
    // manually pasted URLs; otherwise four selected items could submit six.
    el.urlBox.value='';
    xmpMaterials.clear();
    for(const r of selected) storeMaterial(r);
    document.getElementById('materialScopeHint').textContent=collected.selectionInfo?.message || '仅导入当前DOM可读取的选中素材。';
    renderMaterialPreview(); await resolveMaterials();
    xmpQueryBusy=true;renderMaterialPreview();syncStartEnabled();
    let captureIssue=null;
    try {
      if(selectionIncomplete) throw new Error('当前选中素材未全部读取，请加载完整选中行后重新抓取');
      const previewIds=[...xmpMaterials.values()].filter(r=>r.url_status!=='ready' && (r.page_candidate||r).url_source!=='row_url').map(r=>r.local_id).filter(Boolean);
      if(previewIds.length) {
        const previewCapture=await requestPageCapture(previewIds);
        if(previewCapture?.selectionInfo?.complete===false || !previewCapture) {
          selectionIncomplete=true;
          throw new Error(previewCapture?.error || previewCapture?.selectionInfo?.message || '预览抓取超时，请重新抓取');
        }
        const selectionSignature=items=>JSON.stringify(items.filter(r=>r.platform==='xmp').map(r=>[String(r.local_id),r.original_filename]).sort((a,b)=>a[0].localeCompare(b[0])));
        if(selectionSignature(selected)!==selectionSignature(previewCapture.items || [])) {selectionIncomplete=true;throw new Error('两阶段抓取之间勾选素材或名称已变化，请重新抓取');}
        for(const row of previewCapture.items || []) if(previewIds.includes(row.local_id)) {
          const old=xmpMaterials.get(`xmp:${row.local_id}`);
          if(old && old.page_candidate?.original_filename!==row.original_filename) {selectionIncomplete=true;throw new Error('预览期间素材名称已变化，请重新抓取');}
          const diagnostic=(previewCapture.selectionInfo?.preview_timings || []).find(t=>t.local_id===row.local_id);
          storeMaterial({...row,
            error_message:row.error || row.error_message || null,
            preview_diagnostic:diagnostic || null,
            page_candidate:{...row}});
        }
      }
      const linksToCheck=[...xmpMaterials].filter(([,r])=>r.url_status!=='ready' && (r.page_candidate || r).video_url);
      if(linksToCheck.length) showBanner(`真实视频链接已读取，正在快速检查链接（共${linksToCheck.length}条，不调用审核模型）…`,'ok');
      // Do not serialize four 30-second backend timeouts after previews complete.
      // Limit concurrent HEAD checks; failure means "not checked", not "invalid URL".
      let nextLink=0;
      await Promise.all(Array.from({length:Math.min(4,linksToCheck.length)},async()=>{
        while(nextLink<linksToCheck.length) {
          const [id,r]=linksToCheck[nextLink++],candidate=r.page_candidate || r;
          try {
            const checked=await api('/page-materials/check-link',{base:baseUrl,json:{material:candidate},timeoutMs:6000});
            const current=xmpMaterials.get(id);
            if(current) xmpMaterials.set(id,{...current,link_check:checked});
          } catch(e) {
            const current=xmpMaterials.get(id);
            if(current) xmpMaterials.set(id,{...current,link_check:{accessible:null},link_check_error:explainExtensionError(e)});
          }
        }
      }));
    } catch(e) {captureIssue=e;showBanner(explainExtensionError(e),'err');}
    finally {xmpQueryBusy=false;renderMaterialPreview();syncStartEnabled();}
    if(!captureIssue) {
      const rows=[...xmpMaterials.values()];
      const realLinks=rows.filter(r=>{
        const p=r.page_candidate || r;
        return (r.url_status==='ready' && r.video_url) || (p.video_url && ['preview_player','row_url'].includes(p.url_source));
      }).length;
      const ready=rows.filter(r=>r.url_status==='ready').length;
      const direct=verifiedPreviewLinks();
      if(direct) {
        for (const r of direct) rememberUrlName((r.page_candidate || r).video_url || r.video_url,r.original_filename);
      }
      const incomplete=rows.length-realLinks;
      const endState=incomplete ? `，还有${incomplete}条未能确认真实链接` : '，链接读取完成';
      const blocked=rows.find(r=>r.preview_diagnostic?.closed===false);
      const blockedReason=blocked ? ` 第${rows.indexOf(blocked)+1}条关闭异常：${blocked.preview_diagnostic.error || '预览弹窗未能安全关闭'}。` : '';
      const next=ready===rows.length ? '可按已验证的XMP素材身份审核。' : direct ? '已确认页面真实URL；仅按本机相同视频URL及审核规则版本识别已质检，不代表XMP官方身份，也不能自动删除素材。' : '尚有候选链接未从实际播放器/选中行核实；请重新抓取，不得把封面推导地址当作真实链接。';
      const history=direct ? await filterReviewed(currentReviewUrls()) : null;
      const status=history && el.skipReviewed.checked && history.known ? ` 本机发现${history.known}条同版本已质检，本次仅需审核${history.urls.length}条。` : '';
      showBanner(`本次选中${rows.length}条，已获得${realLinks}条真实视频链接${endState}。${blockedReason}${next}${status}`,incomplete ? 'err' : 'ok');
    }
    return;
  }
  if (collected?.selectionInfo?.recognized) {
    selectionIncomplete=true;
    // Do not present a previous capture as the current selection.
    xmpMaterials.clear();el.urlBox.value='';
    renderMaterialPreview();syncStartEnabled();
    showBanner('本次没有读取到 XMP 选中素材。已清除旧的待审列表，请刷新页面后重试。','err');
    return;
  }
  const urls = collected?.urls || [];
  if (urls.length) {
    await importRemoteUrls(urls, "页面", collected?.items || []);
    return;
  }
  // 抓取失败时，若输入框已有链接，提示改用添加链接
  if (urlBoxPending().length) {
    showBanner("页面未抓到直链；检测到输入框已有链接，请点「添加链接」或「开始审核」", "err");
    return;
  }
  showBanner(
    "未抓到视频直链。请粘贴下载得到的 .mp4 地址后点「添加链接」，或上传本地文件",
    "err",
  );
});

el.btnStart.addEventListener("click", async () => {
  submitBusy = true;
  operationJobs.clear();
  operationStats = null;
  operationSummary = "";
  cancelRequested = false;
  el.btnStart.disabled = true;
  el.btnStop.disabled = false;
  el.btnReport.hidden = true;
  el.btnReportAll.hidden = true;
  reportUrl = "";
  reportList = [];
  if (el.jobVideoCount) el.jobVideoCount.textContent = "";
  switchTab("input");
  el.resultMeta.textContent = "审核中…";
  el.resultView.innerHTML = "";
  showBanner("准备中…", "ok");
  try {
    // 若有中断队列，优先从未完成链接继续，并恢复素材名
    const saved = await loadSubmitQueue();
    if (saved?.remaining?.length && saved.service === serviceScope && !verifiedPreviewLinks()) {
      for (const [u, n] of Object.entries(saved.names || {})) {
        if (u && n) rememberUrlName(u, n);
      }
      if (saved.options) {
        if (saved.options.mode) el.mode.value = saved.options.mode;
        if (typeof saved.options.blooper === "boolean") el.blooper.checked = saved.options.blooper;
        if (typeof saved.options.cncheck === "boolean") el.cncheck.checked = saved.options.cncheck;
        if (typeof saved.options.stylecheck === "boolean") el.stylecheck.checked = saved.options.stylecheck;
        if (typeof saved.options.contcheck === "boolean") el.contcheck.checked = saved.options.contcheck;
        if (typeof saved.options.violcheck === "boolean") el.violcheck.checked = saved.options.violcheck;
        if (VALID_VIOL_REGIONS.has(saved.options.viol_region)) el.violRegion.value = saved.options.viol_region;
      }
      const box = urlBoxPending();
      const catalog = new Set(catalogInboxRows.map(r => MaterialIdentity.canonical(r.video_url)));
      const extras = box.filter(u => !catalog.has(MaterialIdentity.canonical(u)));
      const merged = ReviewCache.unique([...saved.remaining, ...extras]);
      el.urlBox.value = merged.join("\n");
      showBanner(
        `继续未完成队列：剩余 ${saved.remaining.length} 条（整表约 ${saved.total || "?"}）…`,
        "ok",
      );
    }

    await restoreMaterials(saved);
    // EVA CSV entries already have name/URL/Local ID in local storage.
    // Do not hit the legacy official XMP POST resolver (403), build 1,434
    // duplicate display tags, or accidentally elevate unverified identity.
    // A server-owned name-map manifest contains thousands of URL/name pairs.
    // Do not expand them into thousands of synthetic XMP identities, render
    // thousands of DOM rows or hit the legacy /materials/lookup-url endpoint.
    // The server will validate submitted URLs and track review status.
    if (!serverOwnedQueueSupported && !xmpMaterials.size && urlBoxPending().length &&
        !catalogCandidates(urlBoxPending()).length) {
      await importRemoteUrls(urlBoxPending(),'链接');
    }
    const directRows=verifiedPreviewLinks();
    const officialRows=xmpMaterials.size && [...xmpMaterials.values()].every(r=>r.url_status==='ready' && r.md5_file_id && r.metadata_scope);
    const manualLinks=xmpMaterials.size && [...xmpMaterials.values()].every(r=>r.metadata_source==='xmp_url' && !r.local_id && r.video_url && urlBoxPending().some(u=>MaterialIdentity.canonical(u)===MaterialIdentity.canonical(r.video_url)));
    const centralCandidates=xmpMaterials.size && [...xmpMaterials.values()].every(r=>r.metadata_source==='central_catalog' && r.url_status==='unverified' &&
      r.local_id && r.video_url && urlBoxPending().some(u=>MaterialIdentity.canonical(u)===MaterialIdentity.canonical(r.video_url)));
    if(xmpMaterials.size && !officialRows && !directRows && !manualLinks && !centralCandidates) throw new Error('还有素材身份和真实链接对应关系未确认（可能仅有封面候选链接）；请重新抓取后再审核');
    pageLinkOnlyReview=Boolean((directRows || manualLinks || centralCandidates) && !officialRows);
    if(pageLinkOnlyReview) {
      if(!window.confirm(centralCandidates
        ? '当前链接来自EVA中央索引，仅供候选使用；尚未确认身份和可播放性。只按本机视频URL去重，不支持公司级历史去重或自动删除。请先核对 Local ID、名称、URL，确认后继续？'
        : '将按已确认的页面视频URL审核：同一本机相同视频URL及规则版本，如有完整成功报告将自动跳过；不代表XMP官方身份，不支持跨设备去重或自动删除素材。继续吗？')) throw new Error('已取消普通视频审核，没有调用模型');
      for(const r of directRows || []) rememberUrlName((r.page_candidate || r).video_url || r.video_url,r.original_filename);
    }
    ensureMaterialConfirmation();
    if(modelApiReady!==true) throw new Error('当前 EVA 服务未配置审核模型 API Key，请管理员检查当前服务地址与共享配置；本次没有提交审核');
    await refreshReviewPolicy();
    const originalPending = pageLinkOnlyReview && directRows ? directRows.map(r=>(r.page_candidate || r).video_url || r.video_url) : urlBoxPending();
    operationStats = await filterReviewed(originalPending, { strict: true });
    if(operationStats.pending) throw new Error('部分素材已有待确认审核任务，请先查看历史任务');
    const pending = operationStats.urls;
    if (originalPending.length && !pending.length && !files.length && !batches.length) {
      showBanner("本次素材全部已质检，无需重复提交；关闭自动跳过可重新审核", "ok");
      if (saved?.service === serviceScope) await clearSubmitQueue();
      return;
    }
    // 有素材名也不再强制整包下载：直链 + url_names 即可在报告显示 name（快几个数量级）
    if (pending.length) {
      if (serverOwnedQueueSupported && catalogCandidates(pending).length) {
        await startViaAuthStream(pending);
        return;
      }
      if (materialRecords(pending).length) {
        // Keep stable identities on every batch. Never fall back to anonymous uploads.
        if (pending.length>40 || pending.every(preferAuthStream)) await startViaAuthStream(pending);
        else await startFromUrls(pending);
        return;
      }
      if (pending.every(preferAuthStream)) await startViaAuthStream(pending);
      else await startFromUrls(pending);
      return;
    }

    if (files.length) await uploadLocalFiles();
    const inputs = Array.from(new Set(batches.filter(Boolean)));
    if (!inputs.length) {
      throw new Error("请粘贴 mp4 直链后点「开始审核」，或选择本地文件");
    }
    const r = await api("/start", {
      method: "POST",
      json: {
        inputs,
        mode: el.mode.value,
        lang: el.lang.value || undefined,
        blooper: el.blooper.checked,
        cncheck: el.cncheck.checked,
        stylecheck: el.stylecheck.checked,
        contcheck: el.contcheck.checked,
        violcheck: el.violcheck.checked,
        viol_region: selectedViolRegion(),
        soft_continue: true,
      },
    });
    files = [];
    batches = [];
    items = [];
    urlDisplayNames.clear();
    xmpMaterials.clear(); renderMaterialPreview();
    renderItems();
    jobId = r.job_id;
    showBanner(r.message || "已开始审核", "ok");
    if (jobId) await pollJob(jobId);
  } catch (e) {
    el.btnStart.disabled = false;
    el.btnStop.disabled = true;
    const msg = friendlyError(e);
    if (/已停止/.test(msg)) {
      showBanner("已停止", "ok");
    } else if (/已安全暂停|已安全保存|未提交的链接仍保留|队列等待超时/.test(msg)) {
      showBanner(msg, "ok");
    } else {
      showBanner(msg, "err");
    }
    syncStartEnabled();
  } finally {
    submitBusy = false;
    pageLinkOnlyReview=false;
    try { updateOperationSummary(await reviewMessage("snapshot")); } catch { /* Filtering below reports storage failure. */ }
    syncStartEnabled();
  }
});

el.btnStop.addEventListener("click", () => {
  cancelRequested = true;
  pollGeneration += 1;
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  el.btnStop.disabled = true;
  el.btnStart.disabled = false;
  showBanner("已停止 · 未完成链接已保留，再点开始将继续", "ok");
  syncStartEnabled();
  // Only this operation's submitted jobs; do not stop other users' tasks.
  for (const jid of operationJobs) {
    void api("/stop", { method: "POST", json: { job_id: jid } }).catch(() => {});
  }
});

el.tabInput.addEventListener("click", () => switchTab("input"));
el.tabResult.addEventListener("click", async () => {
  switchTab("result");
  renderHistory(await loadHistory());
});

if (el.historyList) {
  el.historyList.addEventListener("click", async (e) => {
    const saveAs = e.target?.closest?.("[data-saveas]");
    const locate = e.target?.closest?.("[data-show]");
    if (saveAs || locate) {
      e.preventDefault(); e.stopPropagation(); const button = saveAs || locate;
      button.disabled = true;
      try {
        if (saveAs) { await downloadJobReports(saveAs.getAttribute("data-saveas"), { saveAs: true, queueOnly: true }); showBanner("已交给浏览器下载队列；实际保存结果请查看下载记录", "ok"); }
        else { const result = await reportMessage("show", { item: { base: serviceScope, endpointBase: baseUrl, job_id: locate.getAttribute("data-show"), idx: 0 } }); el.downloadStatus.textContent = result.note; }
      } catch (err) { showBanner(friendlyError(err), "err"); }
      finally { button.disabled = false; }
      return;
    }
    const dl = e.target?.closest?.("[data-dl]");
    if (dl) {
      e.preventDefault();
      e.stopPropagation();
      const id = dl.getAttribute("data-dl");
      dl.disabled = true;
      try {
        await downloadJobReports(id, { queueOnly: true });
        showBanner("已交给浏览器下载队列；实际保存结果请查看下载记录", "ok");
      } catch (err) {
        showBanner(friendlyError(err), "err");
      } finally {
        dl.disabled = false;
      }
      return;
    }
    const row = e.target?.closest?.("[data-job]");
    if (!row) return;
    const id = row.getAttribute("data-job");
    try {
      await selectHistoryJob(id);
    } catch (err) {
      showBanner(friendlyError(err), "err");
    }
  });
}

window.addEventListener("message", (ev) => {
  if (ev?.data?.type === "EVR_PAGE_INFO" && ev.data.href) {
    if(ev.source===window.parent) pagePlatform=ev.data.platform==='xmp' ? 'xmp' : null;
    try {
      pageHost = new URL(ev.data.href).hostname;
    } catch {
      pageHost = "";
    }
    void loadHistory().then(renderHistory);
  }
});

let reportActionBusy = false;
async function runReportAction(action) {
  if (reportActionBusy) return;
  reportActionBusy = true;
  const buttons = [el.btnReport,el.btnReportAll,el.btnReportSaveAs,el.btnReportShow];
  buttons.forEach(b => { b.disabled = true; });
  try {
    await action();
  } catch (e) {
    showBanner(friendlyError(e), "err");
  } finally {
    reportActionBusy = false;
    buttons.forEach(b => { b.disabled = false; });
  }
}
el.btnReport.addEventListener("click", () => runReportAction(async () => {
  await downloadReportInPanel({ queueOnly: true });
  showBanner("已提交 Chrome/Edge 后台下载队列。请在浏览器下载记录确认完成；如失败，可从 EVA「视频审核→近期任务」直接下载报告。", "ok");
}));
el.btnReportAll.addEventListener("click", () => runReportAction(async () => {
  const result = await downloadAllReports();
  showBanner(result?.message || "报告已加入下载队列，请查看 Chrome 下载列表", "ok");
}));
el.btnReportSaveAs.addEventListener("click", () => runReportAction(async () => {
  await downloadReportInPanel({ saveAs: true, queueOnly: true });
  showBanner("已请求 Chrome/Edge 打开另存为对话框；请检查是否被其他窗口遮挡，并在下载记录确认保存完成。", "ok");
}));
el.btnReportShow.addEventListener("click", () => runReportAction(async () => {
  const result = await reportMessage("show", { item: selectedReport() }); el.downloadStatus.textContent = result.note;
}));
el.reportSelect.addEventListener("change", () => { el.downloadStatus.textContent = "已切换报告；定位将检查 Chrome 下载记录"; });
el.saveReportSettings.addEventListener("click", async () => {
  el.saveReportSettings.disabled = true;
  try {
    // EVA-side auto archival is per backend and does NOT enqueue browser
    // downloads. Keep manual downloads / Save As available independently.
    await chrome.storage.local.set({ [EVA_AUTO_SAVE_KEY + ":" + serviceScope]: el.reportAuto.checked });
    await reportMessage("saveSettings", { values: { subdir: el.reportSubdir.value, saveAs: el.reportSaveAs.checked, auto: false } });
    el.downloadStatus.textContent = "报告偏好已保存。后端只要配置了有效的 EVA 报告输出目录，后续任务就会自动另存；浏览器下载子目录仅用于手动下载，两者独立。";
  } catch (e) { el.downloadStatus.textContent = friendlyError(e); }
  finally { el.saveReportSettings.disabled = false; }
});

el.btnClose.addEventListener("click", () => {
  window.parent.postMessage({ type: "EVR_CLOSE_DRAWER" }, "*");
});

document.addEventListener("paste", (e) => {
  if (document.activeElement === el.urlBox) return;
  const text = e.clipboardData?.getData("text/plain") || "";
  const urls = extractUrlsFromText(text);
  if (urls.length) {
    el.urlBox.value = [el.urlBox.value, urls.join("\n")].filter(Boolean).join("\n");
    showBanner(`已粘贴 ${urls.length} 条，点「添加链接」导入`, "ok");
  }
});

(async () => {
  baseUrl = await getBase();
  serviceScope = ReviewCache.serviceKey(baseUrl);
  try {
    const settings = await chrome.storage.local.get({ [ReviewCache.SETTINGS]: true });
    el.skipReviewed.checked = settings[ReviewCache.SETTINGS] !== false;
    await reviewMessage("resume");
  } catch (e) { reviewWarning(`本机记录初始化失败：${e.message}；未确认的视频不会跳过。`); }
  settingsReady = true;
  try {
    const selected = await chrome.storage.local.get({[VIOL_REGION_STORAGE_KEY]: "general"});
    if (VALID_VIOL_REGIONS.has(selected[VIOL_REGION_STORAGE_KEY]))
      el.violRegion.value = selected[VIOL_REGION_STORAGE_KEY];
  } catch { el.violRegion.value = "general"; }
  void loadReportSettings().catch(e => { el.downloadStatus.textContent = `报告设置无法读取：${friendlyError(e)}`; });
  window.parent.postMessage({ type: "EVR_REQUEST_PAGE" }, "*");
  renderHistory(await loadHistory());
  // Show offline-persisted EVA imports even if the review API is temporarily offline.
  await loadCatalogInbox();
  await refreshMeta();
  void showServerBatchStatus();
  // Poll only while this panel is open. The backend owns the jobs even when
  // this timer is stopped by browser sleep, reload or a closed tab.
  setInterval(() => void showServerBatchStatus(), 15000);
  const q = await loadSubmitQueue();
  await restoreMaterials(q);
  if (q?.remaining?.length && q.service === serviceScope) {
    for (const [u, n] of Object.entries(q.names || {})) {
      if (u && n) rememberUrlName(u, n);
    }
    const box = urlBoxPending();
    const catalog = new Set(catalogInboxRows.map(r => MaterialIdentity.canonical(r.video_url)));
    const extras = box.filter(u => !catalog.has(MaterialIdentity.canonical(u)));
    const merged = ReviewCache.unique([...q.remaining, ...extras]);
    el.urlBox.value = merged.join("\n");
    showBanner(
      `检测到未完成队列 ${q.remaining.length} 条，点「开始审核」将继续（无需整表重来）`,
      "ok",
    );
    syncStartEnabled();
  }
  if (q?.remaining?.length && q.service !== serviceScope) reviewWarning("已有未提交队列缺少服务标识或属于其他 EVA 地址，未自动恢复；请重新导入本服务素材。原队列未删除。 ");
  syncStartEnabled();
})();

el.urlBox.addEventListener("input", () => {
  // If the user manually deletes a link, do not leave a stale material
  // association that can silently re-enter the next audit request.
  const remaining = new Set(urlBoxPending().map(MaterialIdentity.canonical));
  let removed = false;
  for (const [key, record] of xmpMaterials) {
    const linked = record.video_url || record.page_candidate?.video_url;
    if (linked && !remaining.has(MaterialIdentity.canonical(linked))) {
      xmpMaterials.delete(key);
      removed = true;
    }
  }
  if (removed) {
    document.getElementById("confirmMaterials").checked = false;
    renderMaterialPreview();
  }
  // Manual removal must survive Refresh/reopen without re-importing.
  if (catalogInboxRows.length) void saveCatalogProgress(urlBoxPending()).catch(e => {
    reviewCacheFailure = "未能保存待审核队列：" + String(e.message || e);
    reviewWarning(reviewCacheFailure + "；已阻止直接开审");
    refreshStartButton();
  });
  syncStartEnabled();
});
el.skipReviewed.addEventListener("change", async () => {
  try { await chrome.storage.local.set({ [ReviewCache.SETTINGS]: el.skipReviewed.checked }); }
  catch (e) { reviewWarning(`开关无法保存：${e.message}`); }
  await filterReviewed(currentReviewUrls());
});
el.clearReviewed.addEventListener("click", async () => {
  if (!window.confirm("仅清空当前 EVA 地址的本机已质检记录？历史任务、Excel 和未提交队列会保留；进行中任务完成后仍可新增记录。")) return;
  try { await reviewMessage("clear"); await filterReviewed(urlBoxPending()); showBanner("已清空当前 EVA 地址的本机已质检记录", "ok"); }
  catch (e) { reviewWarning(`清空失败：${e.message}`); }
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local") return;
  if (changes[ReviewCache.KEY]) {
    updateOperationSummary(changes[ReviewCache.KEY].newValue);
    void filterReviewed(currentReviewUrls());
  }
  if (changes[HISTORY_KEY]) renderHistory(changes[HISTORY_KEY].newValue || []);
  if (changes[EvrCatalogImport.KEY] && !clearingPendingQueue) void loadCatalogInbox();
  if (changes.evr_report_downloads_v1 && !reportActionBusy &&
      reportArchiveDownloadKeys.size > 0) {
    const all = Object.values(changes.evr_report_downloads_v1.newValue?.records || {});
    // The freshest attempt for each report is the current visible state.
    const relevant = new Map();
    for (const r of all) {
      if (!reportArchiveDownloadKeys.has(r.key)) continue;
      const existing = relevant.get(r.key);
      if (!existing || Number(r.createdAt || 0) > Number(existing.createdAt || 0))
        relevant.set(r.key, r);
    }
    const values = [...relevant.values()];
    const done = values.filter(r => r.state === "complete").length;
    const failed = values.filter(r => ["failed", "cancelled", "missing"].includes(r.state)).length;
    const remaining = reportArchiveDownloadKeys.size - done - failed;
    el.downloadStatus.textContent = "今日历史报告下载：已保存 " + done + "/" +
      reportArchiveDownloadKeys.size + " 份" +
      (remaining ? "，进行中/等待 " + remaining + " 份" : "") +
      (failed ? "，失败或取消 " + failed + " 份（可按任务重试）" : "");
  } else if (changes.evr_report_downloads_v1 && reportList.length && !reportActionBusy) {
    const item = reportList[Number(el.reportSelect.value) || 0];
    const records = Object.values(changes.evr_report_downloads_v1.newValue?.records || {}).filter(r => r.base === item?.base && r.job_id === item?.job_id && r.idx === item?.idx).sort((a,b) => b.createdAt - a.createdAt);
    if (records.length) {
      const r = records[0], labels = { waiting: "等待下载", fetching: "正在获取报告", downloading: "正在保存", complete: "已保存到本机", failed: "下载失败", cancelled: "用户取消", missing: "文件不存在" };
      el.downloadStatus.textContent = `${labels[r.state] || "状态未确认"}${r.error ? "：" + r.error : ""}`;
    }
  }
});

function updateOperationSummary(state) {
  const scope = state?.services?.[serviceScope];
  const completed = [...operationJobs].map(id => scope?.jobs?.[id]).filter(Boolean);
  if (!submitBusy && completed.length === operationJobs.size && completed.length && completed.every(j => j.state !== "pending")) {
    const count = completed.reduce((n,j) => n + (j.completedCount || 0), 0);
    operationSummary = `本次确认有效质检：${count}条｜已跳过：${operationStats?.skipped || 0}条历史素材；未确认或技术失败的视频下次仍可审核`;
    el.btnStop.disabled = true;
  }
}

document.getElementById('retryMaterials').addEventListener('click',()=>resolveMaterials(true));
document.getElementById('confirmMaterials').addEventListener('change',syncStartEnabled);
document.getElementById('manualMaterial').addEventListener('click', async()=>{
  if(xmpQueryBusy || submitBusy) return;
  const value=window.prompt('输入真实XMP Local ID（多个用逗号或换行分隔）；不从文件名猜ID');
  if(!value) return;
  const ids=[...new Set(value.split(/[\s,，]+/).filter(Boolean))];
  if(ids.some(id=>!/^[1-9]\d{0,19}$/.test(id))) {showBanner('Local ID应为正整数','err');return;}
  if(ids.length>100) { showBanner('一次最多补充100个 Local ID','err');return; }
  for(const local_id of ids) {
    if(!xmpMaterials.has('xmp:'+local_id)) storeMaterial({
      platform:'xmp',local_id,workspace_id:null,material_id:null,original_filename:null,
      video_url:null,url_status:'missing',metadata_source:'manual_local_id'});
  }
  await resolveCentralLocalIds(ids);
});

async function verifyPageMaterials() {
  if(xmpQueryBusy || submitBusy) return;
  xmpQueryBusy=true;document.getElementById('confirmMaterials').checked=false;
  renderMaterialPreview();syncStartEnabled();
  try {
    if(selectionIncomplete) throw new Error('选中行尚未全部读取，请先重新抓取');
    const records=[...xmpMaterials.values()];
    if(!records.length) throw new Error('请先抓取 XMP 选中素材');
    const preparationBase=baseUrl;
    for(let i=0;i<records.length;i++) {
      const r=records[i], candidate=r.page_candidate || r;
      if(!candidate.video_url || !candidate.local_id) throw new Error(`Local ID ${r.local_id || '未知'} 缺少行内候选视频，请使用官方查询`);
      if(r.url_status==='ready' && ['xmp_api','sync_cache'].includes(r.metadata_source)) continue;
      showBanner(`核验视频 ${i+1}/${records.length}：${r.original_filename}（不调用模型）`,'ok');
      let result=await api('/page-materials/prepare',{base:preparationBase,json:{material:candidate},timeoutMs:15000});
      const deadline=Date.now()+((Number(result.max_seconds)||1800)+60)*1000;
      while(result.state==='pending') {
        if(!/^[a-f0-9]{48}$/.test(result.preparation_id)) throw new Error('核验服务返回无效记录，请检查前后端版本');
        if(Date.now()>deadline) throw new Error('等待核验超时；未提交审核，可再次点击核验查询已有进度');
        const received=(Number(result.received_bytes||0)/1048576).toFixed(1);
        const total=result.total_bytes ? ` / ${(result.total_bytes/1048576).toFixed(1)}` : '';
        showBanner(`核验视频 ${i+1}/${records.length}：${r.original_filename}｜${result.phase==='checking'?'正在检查视频内容':`已接收 ${received}${total} MB`}（不调用模型）`,'ok');
        await new Promise(resolve=>setTimeout(resolve,1000));
        result=await api(`/page-materials/preparations/${result.preparation_id}`,{base:preparationBase,timeoutMs:15000});
      }
      if(result.state==='failed' || !result.item) throw new Error(result.error || '视频核验未完成，未提交审核');
      storeMaterial({...result.item,page_candidate:candidate}); renderMaterialPreview();
    }
    await importRemoteUrls([...xmpMaterials.values()].map(r=>r.video_url),'XMP',[],{lookup:false});
    showBanner('页面关联和视频检查完成；请核对 Local ID、文件名后确认。未获得官方身份，不自动跳过历史。','ok');
  } catch(e) {showBanner(e.message,'err');}
  finally {xmpQueryBusy=false;renderMaterialPreview();syncStartEnabled();}
}
document.getElementById('verifyPageMaterials').addEventListener('click',verifyPageMaterials);
for(const control of [el.mode,el.lang,el.blooper,el.cncheck,el.stylecheck,el.contcheck,el.violcheck,el.violRegion]) control.addEventListener('change',()=>{
  if(control===el.violRegion) void chrome.storage.local.set({[VIOL_REGION_STORAGE_KEY]:selectedViolRegion()});
  reviewVersion=null; void refreshReviewPolicy().then(()=>filterReviewed(urlBoxPending())).catch(e=>reviewWarning(e.message));
});
