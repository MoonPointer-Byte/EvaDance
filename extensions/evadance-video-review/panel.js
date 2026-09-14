const DEFAULT_BASE = "http://127.0.0.1:5173";

const el = {
  banner: document.getElementById("banner"),
  drop: document.getElementById("drop"),
  file: document.getElementById("file"),
  fileList: document.getElementById("fileList"),
  urlBox: document.getElementById("urlBox"),
  btnAddUrls: document.getElementById("btnAddUrls"),
  btnGrab: document.getElementById("btnGrab"),
  mode: document.getElementById("mode"),
  lang: document.getElementById("lang"),
  blooper: document.getElementById("blooper"),
  cncheck: document.getElementById("cncheck"),
  stylecheck: document.getElementById("stylecheck"),
  contcheck: document.getElementById("contcheck"),
  violcheck: document.getElementById("violcheck"),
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
};

const HISTORY_KEY = "evr_audit_history_v1";
const MAX_HISTORY = 50;

let baseUrl = DEFAULT_BASE;
/** @type {File[]} */
let files = [];
/** @type {string[]} */
let batches = [];
/** @type {string[]} */
let items = [];
let jobId = null;
let pollTimer = null;
/** @type {{ url: string, name: string, idx: number }[]} */
let reportList = [];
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
  const list = await loadHistory();
  const next = [
    entry,
    ...list.filter((x) => x && x.job_id !== entry.job_id),
  ].slice(0, MAX_HISTORY);
  try {
    await chrome.storage.local.set({ [HISTORY_KEY]: next });
  } catch {
    /* ignore */
  }
  renderHistory(next);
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
  const filtered = pageHost
    ? list.filter((x) => !x.page_host || x.page_host === pageHost)
    : list;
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

async function downloadJobReports(id) {
  const detail = await api(`/jobs/${encodeURIComponent(id)}`);
  const paths = detail.report_paths || [];
  const count = Math.max(paths.length, 1);
  const items = [];
  for (let i = 0; i < count; i++) {
    items.push({
      idx: i,
      url: `${baseUrl}/api/tools/video-review/jobs/${encodeURIComponent(id)}/report?idx=${i}`,
      name: `质检报告_${String(id).slice(0, 8)}_${i + 1}.xlsx`,
    });
  }
  for (let i = 0; i < items.length; i++) {
    if (items.length > 1) showBanner(`下载 ${i + 1}/${items.length}…`, "ok");
    await downloadOneReport(items[i]);
    if (i < items.length - 1) await new Promise((r) => setTimeout(r, 350));
  }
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
  el.btnReportAll.hidden = n <= 1;
  el.btnReport.textContent = n > 1 ? "下载当前" : "下载报告";
}

async function loadResultPreview(id, { switchTo = true } = {}) {
  activeHistoryId = id;
  try {
    const detail = await api(`/jobs/${encodeURIComponent(id)}`);
    const paths = detail.report_paths || [];
    const count = Math.max(paths.length, 1);
    const previews = [];
    reportList = [];
    for (let i = 0; i < count; i++) {
      try {
        const p = await api(
          `/jobs/${encodeURIComponent(id)}/report/preview?idx=${i}&limit=80`,
        );
        previews.push(p);
        reportList.push({
          idx: i,
          url: `${baseUrl}/api/tools/video-review/jobs/${encodeURIComponent(id)}/report?idx=${i}`,
          name: p.filename || `质检报告_${id}_${i + 1}.xlsx`,
        });
      } catch {
        /* skip missing idx */
      }
    }
    if (!previews.length) throw new Error("报告尚未生成");
    reportUrl = reportList[0]?.url || "";
    reportName = reportList[0]?.name || `质检报告_${id}.xlsx`;
    renderMergedResults(previews);
    syncReportButtons();
    if (switchTo) switchTab("result");
    const list = await loadHistory();
    renderHistory(list);
  } catch (e) {
    el.resultMeta.textContent = "结果预览失败";
    el.resultView.innerHTML = `<div class="result-card">${escapeHtml(friendlyError(e))}</div>`;
    syncReportButtons();
    if (switchTo) switchTab("result");
  }
}

async function downloadOneReport(item) {
  const res = await fetch(item.url, { credentials: "include" });
  if (!res.ok) throw new Error(`下载失败 HTTP ${res.status}`);
  const blob = await res.blob();
  const a = document.createElement("a");
  const obj = URL.createObjectURL(blob);
  a.href = obj;
  a.download = item.name || "质检报告.xlsx";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(obj);
}

async function downloadReportInPanel() {
  if (!reportList.length) throw new Error("报告尚未就绪");
  await downloadOneReport(reportList[0]);
}

async function downloadAllReports() {
  if (!reportList.length) throw new Error("报告尚未就绪");
  for (let i = 0; i < reportList.length; i++) {
    showBanner(`下载报告 ${i + 1}/${reportList.length}…`, "ok");
    await downloadOneReport(reportList[i]);
    await new Promise((r) => setTimeout(r, 350));
  }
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
  items.forEach((it) => {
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

function urlBoxPending() {
  return extractUrlsFromText(el.urlBox?.value || "");
}

function syncStartEnabled() {
  const hasPending = urlBoxPending().length > 0;
  el.btnStart.disabled = files.length === 0 && batches.length === 0 && !hasPending;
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

async function api(path, init = {}) {
  const url = `${baseUrl}/api/tools/video-review${path}`;
  const headers = { ...(init.headers || {}) };
  if (init.json != null) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.json);
    delete init.json;
  }
  const res = await fetch(url, { ...init, headers, credentials: "include" });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 || res.status === 403) {
    throw new Error("EvaDance 未登录或无权限，请检查后端开放访问配置");
  }
  if (!res.ok) {
    const detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : `请求失败 HTTP ${res.status}`);
  }
  return data;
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

function isLikelyPageUrl(url) {
  const u = String(url).toLowerCase();
  if (/v\.douyin\.com|www\.douyin\.com|tiktok\.com|bilibili\.com|youtube\.com|youtu\.be/.test(u)) {
    return true;
  }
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
      const name = ev.data.name || fileNameFromUrl(url, idx);
      resolve(
        new File([ev.data.buf], name, {
          type: ev.data.contentType || "video/mp4",
        }),
      );
    }
    window.addEventListener("message", onMsg);
    window.parent.postMessage({ type: "EVR_DOWNLOAD_URL", url, reqId, idx }, "*");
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
        return { __batch_dir: uploaded.batch_dir, name: fileNameFromUrl(url, idx) };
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
        let name = fileNameFromUrl(url, idx);
        if (!/\.(mp4|mov|mkv|webm|avi|m4v)$/i.test(name)) name += ".mp4";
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
    throw new Error("EvaDance 未登录或无权限，请检查后端开放访问配置");
  }
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `上传失败 HTTP ${res.status}`);
  }
  return data;
}

async function refreshMeta() {
  try {
    const m = await api("/meta");
    // 悬浮快审固定默认极速，不被平台「均衡」默认覆盖
    el.mode.value = "turbo";
    if (typeof m.default_lang === "string" && m.default_lang) el.lang.value = m.default_lang;
    if (!m.has_api_key) {
      showBanner("后端未配置 API Key，审核可能失败", "err");
    } else {
      showBanner("");
    }
    return true;
  } catch (e) {
    showBanner(friendlyError(e), "err");
    return false;
  }
}

async function importRemoteUrls(urls, labelPrefix) {
  const list = Array.from(new Set((urls || []).filter((u) => /^https?:\/\//i.test(u))));
  if (!list.length) {
    showBanner("未找到可用链接。请粘贴 mp4 直链，或勾选素材后抓取", "err");
    return false;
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
  ok.forEach((u) => {
    const label = `${labelPrefix} · ${fileNameFromUrl(u, 0)}`;
    if (!items.includes(label)) items.push(label);
  });
  renderItems();
  const warn = pageLike.length ? `；已跳过 ${pageLike.length} 条非直链` : "";
  showBanner(`已加入 ${ok.length} 条直链${warn}`, "ok");
  syncStartEnabled();
  return true;
}

async function startFromUrls(urls, urlHeaders) {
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
    viol_region: "general",
    soft_continue: true,
  };
  if (urlHeaders && Object.keys(urlHeaders).length) {
    body.url_headers = urlHeaders;
  }
  const r = await api("/start", {
    method: "POST",
    json: body,
  });
  el.urlBox.value = "";
  files = [];
  batches = [];
  items = [];
  renderItems();
  jobId = r.job_id;
  showBanner(r.message || "已开始直链审核", "ok");
  if (jobId) await pollJob(jobId);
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

async function startViaAuthStream(urls) {
  showBanner("携带素材站登录态 · 直链抽帧（不整包下载）…", "ok");
  let headers = {};
  try {
    headers = await collectAuthHeaders(urls[0]);
  } catch {
    headers = {};
  }
  if (!headers.Cookie && !headers.Referer) {
    throw new Error("未读到素材站 Cookie，请先在当前页登录后再审");
  }
  await startFromUrls(urls, headers);
}

async function startViaBrowserDownload(urls) {
  showBanner("整包取片（较慢，仅作兜底）…", "ok");
  const okFiles = [];
  const batchDirs = [];
  const errors = [];
  for (let i = 0; i < urls.length; i++) {
    showBanner(`取片 ${i + 1}/${urls.length}…`, "ok");
    try {
      const got = await downloadAsFile(urls[i], i);
      if (got && got.__batch_dir) batchDirs.push(got.__batch_dir);
      else okFiles.push(got);
    } catch (e) {
      errors.push(friendlyError(e));
    }
  }
  if (!okFiles.length && !batchDirs.length) {
    throw new Error(
      errors[0] || "取片失败（CDN 403）。请确认已登录素材站，或先下载到本地再上传",
    );
  }
  const inputs = [...batchDirs];
  if (okFiles.length) {
    showBanner(`上传并开审（${okFiles.length} 个）…`, "ok");
    const uploaded = await uploadFiles(okFiles);
    if (uploaded.batch_dir) inputs.push(uploaded.batch_dir);
  }
  if (!inputs.length) throw new Error("上传失败，无有效视频");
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
      viol_region: "general",
      soft_continue: true,
    },
  });
  el.urlBox.value = "";
  files = [];
  batches = [];
  items = [];
  renderItems();
  jobId = r.job_id;
  showBanner(
    (r.message || "已开始审核") + (errors.length ? `（${errors.length} 个链接失败）` : ""),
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
  if (pollTimer) clearInterval(pollTimer);
  const tick = async () => {
    try {
      const j = await api(`/jobs/${encodeURIComponent(id)}`);
      const vc = Number(j.video_count) || 0;
      const logs = Array.isArray(j.logs) ? j.logs : [];
      const lastLog = logs.length ? logs[logs.length - 1] : "";
      const status = j.status || "running";
      const shortId = (j.job_id || id).slice(0, 10);
      const head = [status, vc ? `${vc} 个视频` : "", shortId].filter(Boolean).join(" · ");
      if (status !== "success" && status !== "failed") {
        showBanner(lastLog ? `${head} · ${String(lastLog).slice(0, 48)}` : head, "ok");
      }
      const paths = j.report_paths || [];
      if (j.status === "success" && paths.length) {
        reportUrl = `${baseUrl}/api/tools/video-review/jobs/${encodeURIComponent(id)}/report?idx=0`;
        el.btnStart.disabled = false;
        el.btnStop.disabled = true;
        await rememberJob({
          job_id: j.job_id || id,
          summary: j.input_summary || `任务 ${shortId}`,
          video_count: vc,
          report_count: paths.length,
          at: Date.now(),
          page_host: pageHost || "",
          status: "success",
        });
        showBanner(
          `审核完成 · ${paths.length} 份报告，已记入「结果」可随时下载`,
          "ok",
        );
        clearInterval(pollTimer);
        pollTimer = null;
        await loadResultPreview(id);
      } else if (j.status === "failed") {
        el.btnStart.disabled = false;
        el.btnStop.disabled = true;
        showBanner(j.error_summary || "审核失败", "err");
        clearInterval(pollTimer);
        pollTimer = null;
      }
    } catch (e) {
      showBanner(friendlyError(e), "err");
    }
  };
  await tick();
  pollTimer = setInterval(tick, 2500);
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

async function onAddUrls() {
  const raw = el.urlBox.value || "";
  const urls = extractUrlsFromText(raw);
  if (!urls.length) {
    if (String(raw).trim()) {
      showBanner(
        `无法识别为网址。请确认以 https:// 开头。当前：${String(raw).trim().slice(0, 100)}`,
        "err",
      );
    } else {
      showBanner("请先粘贴 mp4 直链，再点「添加链接」", "err");
    }
    return false;
  }
  return Boolean(await importRemoteUrls(urls, "链接"));
}

el.btnAddUrls.addEventListener("click", () => void onAddUrls());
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

el.btnGrab.addEventListener("click", async () => {
  showBanner("正在抓取本页选中素材…", "ok");
  const urls = await new Promise((resolve) => {
    const timer = window.setTimeout(() => resolve(null), 3000);
    function onMsg(ev) {
      if (ev?.data?.type !== "EVR_COLLECTED") return;
      window.clearTimeout(timer);
      window.removeEventListener("message", onMsg);
      resolve(Array.isArray(ev.data.urls) ? ev.data.urls : []);
    }
    window.addEventListener("message", onMsg);
    try {
      window.parent.postMessage({ type: "EVR_REQUEST_COLLECT" }, "*");
    } catch {
      window.clearTimeout(timer);
      window.removeEventListener("message", onMsg);
      resolve(null);
    }
  });

  if (urls && urls.length) {
    await importRemoteUrls(urls, "页面");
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
    const pending = urlBoxPending();
    // CDN：优先 Cookie 直链抽帧；失败再整包取片兜底
    if (pending.length) {
      if (pending.every(preferAuthStream)) {
        try {
          showBanner(`登录态直链开审（${pending.length}）…`, "ok");
          await startViaAuthStream(pending);
          return;
        } catch (e1) {
          showBanner(`直链不可用，改整包取片…（${friendlyError(e1).slice(0, 60)}）`, "ok");
          await startViaBrowserDownload(pending);
          return;
        }
      }
      showBanner(`直链开审（${pending.length}）…`, "ok");
      try {
        await startFromUrls(pending);
        return;
      } catch (e1) {
        try {
          showBanner("直链不可达，尝试登录态…", "ok");
          await startViaAuthStream(pending);
          return;
        } catch (e2) {
          try {
            showBanner("改整包取片兜底…", "ok");
            await startViaBrowserDownload(pending);
            return;
          } catch (e3) {
            throw new Error(
              `${friendlyError(e1)}；鉴权：${friendlyError(e2)}；取片：${friendlyError(e3)}`,
            );
          }
        }
      }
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
        viol_region: "general",
        soft_continue: true,
      },
    });
    files = [];
    batches = [];
    items = [];
    renderItems();
    jobId = r.job_id;
    showBanner(r.message || "已开始审核", "ok");
    if (jobId) await pollJob(jobId);
  } catch (e) {
    el.btnStart.disabled = false;
    el.btnStop.disabled = true;
    showBanner(friendlyError(e), "err");
    syncStartEnabled();
  }
});

el.btnStop.addEventListener("click", async () => {
  try {
    await api("/stop", { method: "POST", json: jobId ? { job_id: jobId } : {} });
    showBanner("已请求停止", "ok");
  } catch (e) {
    showBanner(friendlyError(e), "err");
  }
});

el.tabInput.addEventListener("click", () => switchTab("input"));
el.tabResult.addEventListener("click", async () => {
  switchTab("result");
  renderHistory(await loadHistory());
});

if (el.historyList) {
  el.historyList.addEventListener("click", async (e) => {
    const dl = e.target?.closest?.("[data-dl]");
    if (dl) {
      e.preventDefault();
      e.stopPropagation();
      const id = dl.getAttribute("data-dl");
      dl.disabled = true;
      try {
        await downloadJobReports(id);
        showBanner("报告已开始下载", "ok");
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
    try {
      pageHost = new URL(ev.data.href).hostname;
    } catch {
      pageHost = "";
    }
    void loadHistory().then(renderHistory);
  }
});

el.btnReport.addEventListener("click", async () => {
  el.btnReport.disabled = true;
  try {
    await downloadReportInPanel();
    showBanner("报告已开始下载", "ok");
  } catch (e) {
    showBanner(friendlyError(e), "err");
  } finally {
    el.btnReport.disabled = false;
  }
});

el.btnReportAll.addEventListener("click", async () => {
  el.btnReportAll.disabled = true;
  el.btnReport.disabled = true;
  try {
    await downloadAllReports();
    showBanner(`已触发 ${reportList.length} 份报告下载`, "ok");
  } catch (e) {
    showBanner(friendlyError(e), "err");
  } finally {
    el.btnReportAll.disabled = false;
    el.btnReport.disabled = false;
  }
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
  window.parent.postMessage({ type: "EVR_REQUEST_PAGE" }, "*");
  renderHistory(await loadHistory());
  await refreshMeta();
})();
