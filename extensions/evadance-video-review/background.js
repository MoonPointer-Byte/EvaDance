importScripts("review-cache.js");
importScripts("catalog-import.js");
const catalogInbox = EvrCatalogImport.createStore(chrome.storage.local);
importScripts("report-downloads.js");
let creatingReportDocument;
async function reportDocument() {
  const contexts = await chrome.runtime.getContexts({ contextTypes: ["OFFSCREEN_DOCUMENT"], documentUrls: [chrome.runtime.getURL("report-offscreen.html")] });
  if (contexts.length) return;
  if (!creatingReportDocument) creatingReportDocument = chrome.offscreen.createDocument({ url: "report-offscreen.html", reasons: ["BLOBS"], justification: "获取登录态 Excel 报告并暂存 Blob，交由 Chrome 保存到用户电脑" }).finally(() => { creatingReportDocument = null; });
  await creatingReportDocument;
}
const reportManager = chrome.downloads ? ReportDownloads.createManager(chrome.storage.local, chrome.downloads, {
  async prepare(token, url) {
    await reportDocument();
    const jobId = jobIdFromPath(new URL(url).pathname.replace("/api/tools/video-review", ""));
    const secret = jobId && await jobCapability(new URL(url).origin, jobId);
    const headers = secret ? { "X-EVA-Review-Request-ID": secret } : {};
    const response = await chrome.runtime.sendMessage({ target: "evr-report-offscreen", action: "prepare", token, url, headers });
    if (!response?.ok) throw new Error(response?.error || "报告下载上下文不可用");
    return response;
  },
  async release(token) {
    const contexts = await chrome.runtime.getContexts({ contextTypes: ["OFFSCREEN_DOCUMENT"], documentUrls: [chrome.runtime.getURL("report-offscreen.html")] });
    if (contexts.length) await chrome.runtime.sendMessage({ target: "evr-report-offscreen", action: "release", token });
  },
}) : null;
if (reportManager) {
  chrome.downloads.onChanged.addListener(delta => { void reportManager.changed(delta).catch(console.warn); });
  chrome.downloads.onErased.addListener(id => { void reportManager.changed({ id }).catch(console.warn); });
}
const DEFAULT_BASE = "http://127.0.0.1:8000";
const reviewStore = ReviewCache.createStore(chrome.storage.local);
const CAPABILITIES = "evr_review_job_capabilities_v1";
function guestJobKey(base, jobId) {
  const url = new URL(base);
  const port = ["5173", "8000"].includes(url.port) ? "8000" : url.port;
  return JSON.stringify([url.protocol, url.hostname, port, String(jobId)]);
}
async function jobCapability(base, jobId) {
  const state = (await chrome.storage.local.get({ [CAPABILITIES]: {} }))[CAPABILITIES];
  return state[guestJobKey(base, jobId)] || "";
}
async function saveJobCapability(base, jobId, requestId) {
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(String(jobId)) ||
      !/^[a-f0-9-]{32,36}$/.test(String(requestId))) throw new Error("审核提交凭证无效");
  const state = (await chrome.storage.local.get({ [CAPABILITIES]: {} }))[CAPABILITIES];
  state[guestJobKey(base, jobId)] = requestId;
  await chrome.storage.local.set({ [CAPABILITIES]: state });
}
function jobIdFromPath(path) {
  const match = String(path).match(/^\/jobs\/([a-zA-Z0-9_-]{1,64})(?:\/(?:status|report(?:\/preview)?))?(?:\?.*)?$/);
  return match?.[1] || "";
}
const REVIEW_ALARM = "evr_confirm_reviews_v1";
let historyWrites = Promise.resolve();
let submissionWrites = Promise.resolve();
function saveReviewHistory(entry) {
  const task = historyWrites.then(async () => {
    const key = "evr_audit_history_v1";
    const data = await chrome.storage.local.get({ [key]: [] });
    const list = Array.isArray(data[key]) ? data[key] : [];
    const old = list.find(x => x.job_id === entry.job_id && (!x.service || x.service === entry.service));
    const next = [{ ...old, ...entry }, ...list.filter(x => x !== old)].slice(0, 50);
    await chrome.storage.local.set({ [key]: next });
    return next;
  });
  historyWrites = task.catch(() => {});
  return task;
}
const confirmReviews = ReviewCache.createTracker(reviewStore, async (base, path) => {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 15000);
  try {
    const jobId = jobIdFromPath(path);
    const secret = jobId && await jobCapability(base, jobId);
    const headers = secret ? { "X-EVA-Review-Request-ID": secret } : {};
    const response = await fetch(`${base}/api/tools/video-review${path}`, { credentials: "include", headers, signal: ctrl.signal });
    if (!response.ok) throw new Error(`结果确认 HTTP ${response.status}`);
    const detail = await response.json();
    // Server report readiness is independent of per-video/preview confirmation.
    // Old EVA without preview can still auto-download; dedupe remains conservative.
    if (reportManager && /^\/jobs\/[^/]+$/.test(path) && ["success","partial","failed"].includes(detail.status) && detail.report_paths?.length) {
      // EVA backend archives configured reports; do not trigger browser auto-download.
    }
    return detail;
  } finally { clearTimeout(timer); }
}, async (job, detail, count) => {
  const entry = { job_id: job.job_id, service: job.base, summary: detail.input_summary, video_count: detail.video_count, report_count: detail.report_paths.length, at: Date.now(), page_host: job.pageHost, status: detail.status, confirmed_count: count };
  await saveReviewHistory(entry);
  // Download errors never change the review result or completion index.
  // Report stays in EVA's internal store and optional selected local folder.
});
async function wakeReviews() {
  await chrome.alarms.create(REVIEW_ALARM, { periodInMinutes: 1 });
  // Browser-side recovery only: GET the existing reports to repair local
  // completed evidence; this NEVER starts or re-submits a paid job.
  const reviewState = await reviewStore.read();
  for (const base of Object.keys(reviewState.services || {})) {
    await reviewStore.reopenZeroEvidence(base);
  }
  await confirmReviews();
  await wakeReports();
}
async function wakeReports() {
  if (!reportManager) return;
  await reportManager.reconcile();
  const settings = await reportManager.settings();
  if (settings.auto) {
    // v1.15: browser auto-save is replaced by EVA backend archival.
    // Migrate the previous browser setting so Edge cannot pop Save As.
    await reportManager.saveSettings({ subdir: settings.subdir, saveAs: settings.saveAs, auto: false });
  }
  return;
}
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === REVIEW_ALARM) void confirmReviews().catch(console.warn);
  if (alarm.name === REVIEW_ALARM) void wakeReports().catch(console.warn);
});
chrome.runtime.onStartup.addListener(() => { void wakeReviews().catch(console.warn); });
async function initializeInstallAddress(details) {
  // Existing installations keep their saved address and the historical :8000 fallback.
  if (details?.reason !== "install") return;
  const saved = await chrome.storage.sync.get({ baseUrl: null });
  if (!saved.baseUrl) await chrome.storage.sync.set({ baseUrl: "http://127.0.0.1:5173" });
}
chrome.runtime.onInstalled.addListener((details) => {
  void initializeInstallAddress(details).then(wakeReviews).catch(console.warn);
});
void wakeReviews().catch(console.warn);

async function getBaseUrl() {
  const { baseUrl } = await chrome.storage.sync.get({ baseUrl: DEFAULT_BASE });
  return String(baseUrl || DEFAULT_BASE).replace(/\/+$/, "");
}

async function ensureContent(tabId) {
  const version=chrome.runtime.getManifest().version;
  let ping; try {ping=await chrome.tabs.sendMessage(tabId,{type:'EVR_CONTENT_PING'});}catch{}
  if(ping?.version===version) return version;
  const state=await chrome.scripting.executeScript({target:{tabId},func:()=>({installed:!!window.__evrFloatInstalled,canDispose:typeof window.__evrDispose==='function'})});
  if(state[0]?.result?.installed && !state[0]?.result?.canDispose) throw new Error('插件已更新，此页面仍有旧脚本；请刷新 XMP 页面后再打开插件，原历史和设置会保留');
  await chrome.scripting.executeScript({target:{tabId},files:['review-cache.js','material-identity.js','content.js']});
  await chrome.scripting.insertCSS({target:{tabId},files:['content.css']});
  ping=await chrome.tabs.sendMessage(tabId,{type:'EVR_CONTENT_PING'});
  if(ping?.version!==version) throw new Error('页面脚本版本不一致，请刷新页面');
  return version;
}
async function toggleDrawerOnTab(tabId) {
  try {
    const version=await ensureContent(tabId);
    await chrome.tabs.sendMessage(tabId,{type:'EVR_TOGGLE_DRAWER',version});
  } catch(e) {
    // A passive badge plus an isolated-world alert explains the refresh requirement.
    await chrome.action.setBadgeText({tabId,text:'刷新'});
    await chrome.scripting.executeScript({target:{tabId},func:message=>alert(message),args:[String(e.message || e)]}).catch(()=>{});
  }
}

async function collectCookiesForUrl(url) {
  const u = new URL(url);
  const jar = new Map();
  const domains = new Set([u.hostname]);
  const parts = u.hostname.split(".").filter(Boolean);
  for (let i = 0; i < parts.length - 1; i++) {
    domains.add(parts.slice(i).join("."));
  }
  for (const domain of domains) {
    try {
      const list = await chrome.cookies.getAll({ domain });
      for (const c of list) jar.set(c.name, c.value);
    } catch {
      /* ignore */
    }
  }
  try {
    for (const c of await chrome.cookies.getAll({ url })) {
      jar.set(c.name, c.value);
    }
  } catch {
    /* ignore */
  }
  return [...jar.entries()].map(([k, v]) => `${k}=${v}`).join("; ");
}

async function fetchWithCookies(url, referer) {
  const cookieHeader = await collectCookiesForUrl(url);
  const u = new URL(url);
  const ruleId = 880001 + (Date.now() % 1000);
  const requestHeaders = [
    {
      header: "Referer",
      operation: "set",
      value: referer || `${u.protocol}//${u.hostname}/`,
    },
    {
      header: "Origin",
      operation: "set",
      value: referer ? new URL(referer).origin : `${u.protocol}//${u.hostname}`,
    },
    { header: "Accept", operation: "set", value: "video/*,*/*" },
  ];
  if (cookieHeader) {
    requestHeaders.push({ header: "Cookie", operation: "set", value: cookieHeader });
  }
  await chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [ruleId],
    addRules: [
      {
        id: ruleId,
        priority: 1,
        action: { type: "modifyHeaders", requestHeaders },
        condition: {
          urlFilter: `||${u.hostname}^`,
          resourceTypes: ["xmlhttprequest", "other"],
        },
      },
    ],
  });
  try {
    const res = await fetch(url, { method: "GET", redirect: "follow", cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const ct = (res.headers.get("content-type") || "").toLowerCase();
    if (ct.includes("text/html") || ct.includes("application/json")) {
      throw new Error("返回的不是视频文件");
    }
    const blob = await res.blob();
    if (!blob || blob.size < 1024) throw new Error("下载内容过小");
    return { blob, contentType: ct || "video/mp4" };
  } finally {
    try {
      await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds: [ruleId] });
    } catch {
      /* ignore */
    }
  }
}

function fileNameFromUrl(url, idx) {
  try {
    const last = decodeURIComponent(new URL(url).pathname.split("/").filter(Boolean).pop() || "");
    if (last && /\.[a-z0-9]{2,5}$/i.test(last)) return last.slice(0, 180);
  } catch {
    /* ignore */
  }
  return `video_${idx + 1}.mp4`;
}

async function fetchUpload({ url, idx, baseUrl, referer, displayName }) {
  const { blob, contentType } = await fetchWithCookies(url, referer);
  let name = String(displayName || "").trim();
  if (!name) name = fileNameFromUrl(url, idx || 0);
  name = name.replace(/[\/\\?%*:|"<>]/g, "_").slice(0, 180);
  if (!/\.(mp4|mov|mkv|webm|avi|m4v)$/i.test(name)) name += ".mp4";
  const fd = new FormData();
  fd.append("files", new File([blob], name, { type: contentType || "video/mp4" }), name);
  fd.append("relpaths", name);
  const res = await fetch(`${baseUrl}/api/tools/video-review/upload`, {
    method: "POST",
    body: fd,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `上传失败 HTTP ${res.status}`);
  }
  return data;
}

async function authorizedCatalogSender(sender) {
  const url = sender?.tab?.url ? new URL(sender.tab.url) : null;
  if (!url || !/^\/tools\/xmp-creative\/?$/.test(url.pathname) ||
      !["http:", "https:"].includes(url.protocol)) return false;
  const configured = new URL(await getBaseUrl());
  // Allow the three development ports on the SAME loopback host only.
  const loopback = ["localhost", "127.0.0.1"].includes(url.hostname) &&
    url.hostname === configured.hostname &&
    ["5173", "5178", "8000"].includes(url.port || "80") &&
    ["5173", "5178", "8000"].includes(configured.port || "80");
  return url.origin === configured.origin || loopback;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg?.type === "EVR_CATALOG_IMPORT") {
    (async () => {
      if (!(await authorizedCatalogSender(sender)))
        throw new Error("仅允许从已配置的 EVA「XMP 创意视频」页面导入");
      if (typeof msg.csv !== "string") throw new Error("缺少有效 CSV");
      return catalogInbox.importCsv(msg.csv);
    })().then(data => sendResponse({ ok: true, data }))
      .catch(e => sendResponse({ ok: false, error: String(e.message || e) }));
    return true;
  }
  if (msg?.type === "EVR_REPORT_PING") { sendResponse({ ok: true }); return false; }
  if (msg?.type === "EVR_REPORT_DOWNLOAD") {
    (async () => {
      if (!reportManager) throw new Error("Chrome 下载权限不可用，请重新加载插件并确认权限");
      if (msg.action === "settings") return reportManager.settings();
      if (msg.action === "saveSettings") return reportManager.saveSettings(msg.values);
      if (msg.action === "enqueue") return reportManager.enqueue(msg.item, { saveAs: msg.saveAs });
      if (msg.action === "status") return reportManager.status(msg.attempt);
      if (msg.action === "leases") {
        const state = await reportManager.read();
        return Object.values(state.records).filter(r => ["fetching", "downloading"].includes(r.state)).map(r => r.attempt);
      }
      if (msg.action === "show") return reportManager.show(msg.item);
      throw new Error("未知报告下载操作");
    })().then(data => sendResponse({ ok: true, data })).catch(e => sendResponse({ ok: false, error: e.message }));
    return true;
  }
  if (msg?.type === "EVR_REVIEW_CACHE") {
    (async () => {
      if (msg.action === "filter") return reviewStore.filter(msg.base, msg.urls, msg.enabled, msg.entries, msg.reviewVersion);
      if (msg.action === "snapshot") return reviewStore.read();
      if (msg.action === "clear") { await reviewStore.clear(msg.base); return {}; }
      if (msg.action === "resume") { await reviewStore.resume(msg.base); void confirmReviews().catch(console.warn); return {}; }
      if (msg.action === "history") return saveReviewHistory({ ...msg.entry, service: ReviewCache.serviceKey(msg.base) });
      throw new Error("未知已质检记录操作");
    })().then(data => sendResponse({ ok: true, data })).catch(e => sendResponse({ ok: false, error: String(e.message || e) }));
    return true;
  }
  if (msg?.type === "GET_BASE_URL") {
    getBaseUrl()
      .then((baseUrl) => sendResponse({ ok: true, baseUrl }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg?.type === "OPEN_LOGIN") {
    getBaseUrl()
      .then((base) => {
        chrome.tabs.create({ url: `${base}/tools/video-review` });
        sendResponse({ ok: true });
      })
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg?.type === "OPEN_FULL_REPORT" && msg.url) {
    chrome.tabs.create({ url: String(msg.url) });
    sendResponse({ ok: true });
    return true;
  }
  if (msg?.type === "PING") {
    sendResponse({ ok: true, t: Date.now() });
    return true;
  }
  if (msg?.type === "EVR_COLLECT_AUTH" && msg.url) {
    (async () => {
      const url = String(msg.url);
      let referer = msg.referer || "";
      if (!referer && sender?.tab?.url) referer = sender.tab.url;
      if (!referer) {
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        referer = tab?.url || "";
      }
      const cookie = await collectCookiesForUrl(url);
      // 也尝试父域（如 .mobvista.com）
      let cookieExtra = "";
      try {
        const host = new URL(url).hostname;
        const parts = host.split(".");
        if (parts.length >= 2) {
          const parent = parts.slice(-2).join(".");
          cookieExtra = await collectCookiesForUrl(`https://${parent}/`);
        }
      } catch {
        /* ignore */
      }
      const jar = new Map();
      for (const part of `${cookie};${cookieExtra}`.split(";")) {
        const s = part.trim();
        const i = s.indexOf("=");
        if (i > 0) jar.set(s.slice(0, i), s.slice(i + 1));
      }
      const merged = [...jar.entries()].map(([k, v]) => `${k}=${v}`).join("; ");
      return {
        ok: true,
        cookie: merged,
        referer: referer || "",
        origin: referer ? new URL(referer).origin : "",
      };
    })()
      .then((r) => sendResponse(r))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e) }));
    return true;
  }
  if (msg?.type === "EVR_FETCH_UPLOAD" && msg.url) {
    (async () => {
      const baseUrl = String(msg.baseUrl || (await getBaseUrl())).replace(/\/+$/, "");
      let referer = msg.referer || "";
      if (!referer && sender?.tab?.url) referer = sender.tab.url;
      if (!referer) {
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        referer = tab?.url || "";
      }
      const data = await fetchUpload({
        url: String(msg.url),
        idx: Number(msg.idx) || 0,
        baseUrl,
        referer,
        displayName: msg.displayName || "",
      });
      return { ok: true, ...data };
    })()
      .then((r) => sendResponse(r))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e) }));
    return true;
  }
  if (msg?.type === "EVR_API_FETCH" && msg.url) {
    const isStart=String(msg.method).toUpperCase()==='POST' && new URL(msg.url).pathname.endsWith('/video-review/start');
    let release;
    const previous=submissionWrites;
    if(isStart) submissionWrites=new Promise(resolve=>{release=resolve;});
    (async () => {
      if(isStart) await previous;
      const url = String(msg.url);
      const method = String(msg.method || "GET").toUpperCase();
      if (method === "POST" && new URL(url).pathname.endsWith("/video-review/stop")) {
        const payload = typeof msg.body === "string" ? JSON.parse(msg.body) : msg.body;
        if (payload?.job_id) {
          // A local disk/quota failure must never prevent the actual stop request.
          try { await reviewStore.cancel(msg.serviceBase || new URL(url).origin, payload.job_id); }
          catch (e) { console.warn("EVR cancel record unavailable", e); }
        }
      }
      const headers = { ...(msg.headers || {}) };
      const init = { method, headers, credentials: "include" };
      const targetJobId = jobIdFromPath(new URL(url).pathname.replace("/api/tools/video-review", ""));
      const stopBody = method === "POST" && new URL(url).pathname.endsWith("/video-review/stop")
        ? (typeof msg.body === "string" ? JSON.parse(msg.body) : msg.body) : null;
      const scopedJobId = targetJobId || (stopBody?.job_id ? String(stopBody.job_id) : "");
      if (scopedJobId) {
        // A stopped job must still be sent when extension storage is unhealthy.
        // The backend decides whether the logged-in user may cancel without a token.
        let secret = "";
        try { secret = await jobCapability(new URL(url).origin, scopedJobId); }
        catch (e) { if (!stopBody) throw e; }
        if (secret) init.headers["X-EVA-Review-Request-ID"] = secret;
      }
      if (msg.body != null && method !== "GET" && method !== "HEAD") {
        init.body = typeof msg.body === "string" ? msg.body : JSON.stringify(msg.body);
      }
      const timeoutMs = Number(msg.timeoutMs) > 0 ? Number(msg.timeoutMs) : 45000;
      const withTimeout = (href) => {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), timeoutMs);
        return fetch(href, { ...init, signal: ctrl.signal }).finally(() => clearTimeout(timer));
      };
      const trackSubmission = async (res, data, originalEntries = msg.reviewEntries || [], requestId = null) => {
        if (!res.ok || method !== "POST" || !new URL(url).pathname.endsWith("/video-review/start") || !data.job_id) return "";
        try {
          if (requestId) await saveJobCapability(new URL(url).origin, data.job_id, requestId);
          const submitted = data.materials?.length ? [
            ...data.materials.map(r=>({...r,url:r.video_url,name:r.original_filename,reportName:r.original_filename})),
            ...originalEntries.filter(r=>r.platform!=='xmp')
          ] : originalEntries;
          await reviewStore.register(msg.serviceBase || new URL(url).origin, data.job_id, submitted.map(e=>({...e,review_version:data.review_version})), msg.pageHost || "");
          void confirmReviews().catch(console.warn);
          return "";
        } catch (e) {
          // Never retry a successful /start because local storage failed.
          return `任务已提交，但本机完成记录无法保存：${e.message || e}`;
        }
      };
      const receiptKey='evr_pending_submissions_v2';
      let fingerprint, receiptState;
      if(isStart) {
        const payload=JSON.parse(init.body);
        const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([msg.serviceBase || new URL(url).origin,payload])));
        fingerprint=Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,'0')).join('');
        receiptState=(await chrome.storage.local.get({[receiptKey]:{}}))[receiptKey];
        const scope = msg.serviceBase || new URL(url).origin;
        const fields = ['url','name','reportName','uploadName','platform','asset_key','local_id','md5_file_id','metadata_scope','original_filename','metadata_source','identity_status'];
        const originalEntries = (msg.reviewEntries?.length ? msg.reviewEntries : (payload.urls || []).map(url=>({url})))
          .map(entry=>Object.fromEntries(fields.filter(k=>entry[k]!=null).map(k=>[k,entry[k]])));
        const identityKeys = originalEntries.map(entry=>entry.platform==='xmp' && entry.metadata_scope && entry.local_id && entry.md5_file_id
          ? JSON.stringify(['xmp',entry.metadata_scope,String(entry.local_id),entry.md5_file_id])
          : ReviewCache.identity(entry.url)).filter(Boolean);
        // A changed Cookie, option, or signed URL must not evade an unconfirmed submission.
        for (const [key, pending] of Object.entries(receiptState)) {
          if (key===fingerprint || pending.scope!==scope || !pending.identityKeys?.some(k=>identityKeys.includes(k))) continue;
          const response=await fetch(`${pending.base}/api/tools/video-review/submissions/${pending.requestId}`,{credentials:'include',signal:AbortSignal.timeout(15000)});
          if (!response.ok) throw new Error('相同素材的上次提交尚未确认，已阻止再次启动模型');
          const receipt=await response.json();
          if (receipt.state==='rejected') {
            delete receiptState[key];await chrome.storage.local.set({[receiptKey]:receiptState});continue;
          }
          if (receipt.state==='accepted' && receipt.result?.job_id) {
            const warning=await trackSubmission({ok:true},receipt.result,pending.entries || [],pending.requestId);
            if (!warning) {delete receiptState[key];await chrome.storage.local.set({[receiptKey]:receiptState});}
            throw new Error(`上次相同素材已提交（任务 ${receipt.result.job_id}），请先查看结果并重新确认；本次未重复提交`);
          }
          throw new Error('相同素材的上次提交尚未确认，改变设置也不会重复启动模型');
        }
        const old=receiptState[fingerprint];
        if(old) {
          const response=await fetch(`${old.base}/api/tools/video-review/submissions/${old.requestId}`,{credentials:'include',signal:AbortSignal.timeout(15000)});
          if(!response.ok) throw new Error('上次提交结果尚未确认，请查看近期任务；已阻止重复提交');
          const receipt=await response.json();
          if(receipt.state==='accepted' && receipt.result?.job_id) {
            const data=receipt.result;
            const trackingWarning=await trackSubmission({ok:true},data,msg.reviewEntries || [],old.requestId);
            if (!trackingWarning) {delete receiptState[fingerprint];await chrome.storage.local.set({[receiptKey]:receiptState});}
            return {ok:true,status:200,data,trackingWarning};
          }
          if(receipt.state!=='rejected') throw new Error('上次提交已发出但结果尚未确认，请查看近期任务；不会自动重复启动模型');
        }
        const active=await reviewStore.filter(msg.serviceBase || new URL(url).origin,payload.urls || [],false,msg.reviewEntries || [],payload.review_version);
        if(active.pending) throw new Error('相同素材已有进行中的审核任务，已阻止重复提交');
        payload.request_id=crypto.randomUUID();init.body=JSON.stringify(payload);
        receiptState[fingerprint]={requestId:payload.request_id,base:new URL(url).origin,scope,identityKeys,entries:originalEntries,createdAt:Date.now()};
        await chrome.storage.local.set({[receiptKey]:receiptState});
      }
      try {
        const res = await withTimeout(url);
        const data = await res.json().catch(() => ({}));
        if(isStart && res.ok && !data.job_id) throw new Error('提交响应缺少任务编号，结果尚待确认；禁止自动重发');
        const trackingWarning = await trackSubmission(res, data,msg.reviewEntries || [],receiptState?.[fingerprint]?.requestId);
        if(isStart && res.ok && data.job_id && !trackingWarning) {
          delete receiptState[fingerprint];await chrome.storage.local.set({[receiptKey]:receiptState}).catch(()=>{});
        }
        return {
          ok: res.ok,
          status: res.status,
          data,
          networkError: null,
          trackingWarning,
        };
      } catch (e) {
        // A timed-out /start MAY already be accepted by the server. Reconcile
        // its existing durable request_id; never send the paid POST again.
        if (isStart && receiptState?.[fingerprint]?.requestId) {
          const pending = receiptState[fingerprint];
          // Bounded recovery: never leave the panel waiting indefinitely.
          for (let attempt = 0; attempt < 10; attempt++) {
            try {
              const controller = new AbortController();
              const timer = setTimeout(() => controller.abort(), 6000);
              let reply;
              try {
                reply = await fetch(
                  `${pending.base}/api/tools/video-review/submissions/${pending.requestId}`,
                  { credentials: "include", signal: controller.signal },
                );
              } finally { clearTimeout(timer); }
              if (reply?.ok) {
                const receipt = await reply.json();
                if (receipt.state === "accepted" && receipt.result?.job_id) {
                  const trackingWarning = await trackSubmission(
                    {ok:true}, receipt.result, pending.entries || [], pending.requestId);
                  if (!trackingWarning) {
                    delete receiptState[fingerprint];
                    await chrome.storage.local.set({[receiptKey]:receiptState}).catch(()=>{});
                  }
                  return {ok:true,status:200,data:receipt.result,trackingWarning};
                }
                if (receipt.state === "rejected") {
                  delete receiptState[fingerprint];
                  await chrome.storage.local.set({[receiptKey]:receiptState}).catch(()=>{});
                  return {ok:false,status:400,data:{detail:receipt.result?.detail || "后端未接收审核任务"},networkError:null};
                }
              }
            } catch (_) { /* Network issues do not authorize resubmitting. */ }
            if (attempt < 9) await new Promise(resolve => setTimeout(resolve, 1200));
          }
          return {ok:false,status:0,data:{},
            networkError:"审核提交结果仍在确认中；请查询近期任务/提交回执，禁止再次点击开始审核（避免重复计费）。"};
        }
        // 备用直连 :8000（前端 5173 挂了时）
        try {
          const u = new URL(url);
          if (u.port === "5173" && method === "GET") {
            u.port = "8000";
            const res = await withTimeout(u.href);
            const data = await res.json().catch(() => ({}));
            const trackingWarning = await trackSubmission(res, data,msg.reviewEntries || [],receiptState?.[fingerprint]?.requestId);
            return { ok: res.ok, status: res.status, data, networkError: null, trackingWarning };
          }
        } catch {
          /* fall through */
        }
        const raw = String(e?.message || e || "failed to fetch");
        const networkError = /abort/i.test(raw)
          ? `请求超时（${Math.round(timeoutMs / 1000)}s）；请检查当前 EVA 服务地址，不要切换到其他电脑重复提交`
          : raw;
        return {
          ok: false,
          status: 0,
          data: {},
          networkError,
        };
      }
    })()
      .finally(()=>{release?.();})
      .then((r) => sendResponse(r))
      .catch((e) => sendResponse({ok:false,status:0,data:{},networkError:String(e?.message || e)}));
    return true;
  }
  return false;
});

chrome.action.onClicked.addListener((tab) => {
  if (tab?.id != null) void toggleDrawerOnTab(tab.id);
});
