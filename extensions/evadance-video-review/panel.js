const DEFAULT_BASE = "http://127.0.0.1:8000";

const el = {
  banner: document.getElementById("banner"),
  drop: document.getElementById("drop"),
  file: document.getElementById("file"),
  fileList: document.getElementById("fileList"),
  urlBox: document.getElementById("urlBox"),
  btnAddUrls: document.getElementById("btnAddUrls"),
  btnGrab: document.getElementById("btnGrab"),
  btnCsvNames: document.getElementById("btnCsvNames"),
  csvFile: document.getElementById("csvFile"),
  csvHint: document.getElementById("csvHint"),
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
const QUEUE_KEY = "evr_submit_queue_v1";
const MAX_HISTORY = 50;

let baseUrl = DEFAULT_BASE;
/** @type {File[]} */
let files = [];
/** @type {string[]} */
let batches = [];
/** @type {string[]} */
let items = [];
/** url -> 素材展示名（来自页面 name / material_name，不是 CDN 路径） */
const urlDisplayNames = new Map();
let jobId = null;
let pollTimer = null;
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

async function apiFetchViaBackground(url, init = {}) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error("扩展后台无响应（请到 chrome://extensions 重新加载插件）"));
    }, 50000);
    chrome.runtime.sendMessage(
      {
        type: "EVR_API_FETCH",
        url,
        method: init.method || "GET",
        headers: init.headers || {},
        body: init.body || null,
        timeoutMs: init.timeoutMs || 45000,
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
  if (!alts.includes("http://127.0.0.1:8000")) alts.push("http://127.0.0.1:8000");
  if (!alts.includes("http://127.0.0.1:5173")) alts.push("http://127.0.0.1:5173");
  return [primary, ...alts.filter((x) => x !== primary)];
}

async function api(path, init = {}) {
  const headers = { ...(init.headers || {}) };
  let body = init.body || null;
  if (init.json != null) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.json);
  }
  const method = init.method || (body ? "POST" : "GET");
  const bases = await resolveApiBases();
  let lastErr = null;
  for (const base of bases) {
    const url = `${base}/api/tools/video-review${path}`;
    try {
      // 走扩展后台，避开网页 Privately Network Access / 跨域拦截
      const resp = await apiFetchViaBackground(url, { method, headers, body });
      if (resp.status === 401 || resp.status === 403) {
        throw new Error("EvaDance 未登录或无权限，请检查后端开放访问配置");
      }
      const data = resp.data && typeof resp.data === "object" ? resp.data : {};
      if (!resp.ok) {
        const detail = data.detail;
        throw new Error(typeof detail === "string" ? detail : `请求失败 HTTP ${resp.status}`);
      }
      // 成功则记住可用 base，减少后续抖动
      if (base !== baseUrl) baseUrl = base;
      return data;
    } catch (e) {
      lastErr = e;
      const msg = e instanceof Error ? e.message : String(e || "");
      if (!/failed to fetch|networkerror|网络|ECONNREFUSED|message port closed/i.test(msg)) {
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
}

function displayNameForUrl(url, idx) {
  return sanitizeDisplayName(urlDisplayNames.get(url) || "", url, idx);
}

function urlNamesPayload(urls) {
  const out = {};
  for (const u of urls || []) {
    const n = urlDisplayNames.get(u);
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
    const label = `${labelPrefix} · ${nice || fileNameFromUrl(u, i)}`;
    if (!items.includes(label)) items.push(label);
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
    throw new Error("EvaDance 未登录或无权限，请检查后端开放访问配置");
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

async function importRemoteUrls(urls, labelPrefix, itemsWithNames) {
  const named = Array.isArray(itemsWithNames) ? itemsWithNames : [];
  for (const it of named) {
    if (it?.url) rememberUrlName(it.url, it.name);
  }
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
  let namedCount = 0;
  ok.forEach((u, i) => {
    const nice = urlDisplayNames.get(u);
    if (nice) namedCount += 1;
    const label = `${labelPrefix} · ${nice || fileNameFromUrl(u, i)}`;
    if (!items.includes(label)) items.push(label);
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
    url_names: urlNamesPayload(urls),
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

async function loadSubmitQueue() {
  try {
    const data = await chrome.storage.local.get({ [QUEUE_KEY]: null });
    const q = data[QUEUE_KEY];
    if (!q || !Array.isArray(q.remaining) || !q.remaining.length) return null;
    return q;
  } catch {
    return null;
  }
}

async function saveSubmitQueue(payload) {
  try {
    await chrome.storage.local.set({ [QUEUE_KEY]: payload });
  } catch {
    /* ignore */
  }
}

async function clearSubmitQueue() {
  try {
    await chrome.storage.local.remove(QUEUE_KEY);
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
    viol_region: "general",
    soft_continue: true,
  };
}

/** 并发满/网络抖动时一直等到成功或用户停止，不把失败甩给用户重试 */
async function startJobWithWait(body, { label = "提交" } = {}) {
  let attempt = 0;
  for (;;) {
    throwIfCancelled();
    attempt += 1;
    try {
      return await api("/start", { method: "POST", json: body });
    } catch (e) {
      if (cancelRequested || /已停止/.test(e instanceof Error ? e.message : String(e || ""))) {
        throw new Error("已停止");
      }
      const msg = friendlyError(e);
      const raw = e instanceof Error ? e.message : String(e || "");
      if (/并发|上限|稍后再试/i.test(msg)) {
        showBanner(`并发已满，排队等待空位后继续（${label}）…`, "ok");
        await sleep(5000);
        continue;
      }
      if (/failed to fetch|networkerror|网络失败|ECONNRESET|超时|MySQL|2003|No buffer space|ENOBUFS/i.test(raw + msg)) {
        showBanner(`${label}暂时失败，自动重试中…（${msg.slice(0, 48)}）`, "ok");
        await sleep(Math.min(15000, 2000 + attempt * 500));
        continue;
      }
      throw e;
    }
  }
}

async function startViaAuthStream(urls) {
  showBanner("携带素材站登录态 · 直链抽帧（不整包下载）…", "ok");
  throwIfCancelled();
  let headers = {};
  try {
    headers = await collectAuthHeaders(urls[0]);
  } catch {
    headers = {};
  }
  throwIfCancelled();
  if (!headers.Cookie && !headers.Referer) {
    throw new Error("未读到素材站 Cookie，请先在当前页登录后再审");
  }

  const CHUNK = 40;
  const allUrls = Array.from(new Set((urls || []).filter((u) => /^https?:\/\//i.test(u))));
  const namesSnapshot = { ...urlNamesPayload(allUrls) };
  const opts = reviewOptionsPayload();
  const total = allUrls.length;
  let remaining = allUrls.slice();
  const jobIds = [];
  let submitted = 0;

  const persist = async () => {
    if (!remaining.length) {
      await clearSubmitQueue();
      return;
    }
    await saveSubmitQueue({
      remaining,
      names: namesSnapshot,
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
      const part = remaining.slice(0, CHUNK);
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
        url_headers: headers,
      };
      const r = await startJobWithWait(body, {
        label: `第 ${jobIds.length + 1} 批`,
      });
      if (r?.job_id) {
        jobIds.push(r.job_id);
        jobId = r.job_id;
      }
      submitted += part.length;
      remaining = remaining.slice(part.length);
      await persist();
    }

    await clearSubmitQueue();
    el.urlBox.value = "";
    files = [];
    batches = [];
    items = [];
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
    const chunk = pendingInputs.splice(0, pendingInputs.length);
    startedJobs += 1;
    showBanner(
      `边传边审：提交第 ${startedJobs} 批（${chunk.length} 个）· 已取片 ${done}/${total}`,
      "ok",
    );
    const r = await api("/start", {
      method: "POST",
      json: {
        inputs: chunk,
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
    jobId = r.job_id || jobId;
  }

  await mapPool(urls, concurrency, async (url, i) => {
    throwIfCancelled();
    showBanner(`取片 ${done + 1}/${total}（并行 ${concurrency}）…`, "ok");
    try {
      const got = await downloadAsFile(url, i);
      throwIfCancelled();
      if (got && got.__batch_dir) {
        pendingInputs.push(got.__batch_dir);
      } else if (got instanceof File) {
        const uploaded = await uploadFiles([got]);
        if (uploaded.batch_dir) pendingInputs.push(uploaded.batch_dir);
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
  if (pollTimer) clearInterval(pollTimer);
  const tick = async () => {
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

el.btnCsvNames?.addEventListener("click", () => {
  el.csvFile?.click();
});

el.csvFile?.addEventListener("change", () => {
  const f = el.csvFile.files?.[0];
  if (!f) return;
  void (async () => {
    try {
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
          alsoAddUrls: true,
          labelPrefix: "XLSX",
        });
        const msg = `已映射 ${r.urls.length} 条（Excel · 名称列=${data.name_header || "name"}）`;
        showBanner(msg, "ok");
        if (el.csvHint) {
          el.csvHint.hidden = false;
          el.csvHint.textContent = `${f.name} · ${msg}。开始审核时将按表中的 name 显示。`;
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
          alsoAddUrls: true,
          labelPrefix: "XLSX",
        });
        const msg = `已映射 ${r.urls.length} 条（Excel · 名称列=${data.name_header || "name"}）`;
        showBanner(msg, "ok");
        if (el.csvHint) {
          el.csvHint.hidden = false;
          el.csvHint.textContent = `${f.name} · ${msg}。开始审核时将按表中的 name 显示。`;
        }
        return;
      }

      try {
        const text = decodeCsvArrayBuffer(buf);
        const r = applyNamesFromCsvText(text, { alsoAddUrls: true });
        const msg = `已映射 ${r.urls.length} 条（名称列=${r.nameHeader}，分隔符=${r.delim}）`;
        showBanner(msg, "ok");
        if (el.csvHint) {
          el.csvHint.hidden = false;
          el.csvHint.textContent = `${f.name} · ${msg}。开始审核时将按 CSV 的 name 显示。`;
        }
      } catch (e) {
        if (e instanceof Error && e.message === "XLSX_NEED_SERVER") {
          const data = await uploadNameMapFile(f);
          const r = applyNamesFromMappings(data.mappings || {}, {
            alsoAddUrls: true,
            labelPrefix: "XLSX",
          });
          const msg = `已映射 ${r.urls.length} 条（Excel · 名称列=${data.name_header || "name"}）`;
          showBanner(msg, "ok");
          if (el.csvHint) {
            el.csvHint.hidden = false;
            el.csvHint.textContent = `${f.name} · ${msg}。开始审核时将按表中的 name 显示。`;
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

el.btnGrab.addEventListener("click", async () => {
  showBanner("正在抓取本页选中素材…", "ok");
  const collected = await new Promise((resolve) => {
    const timer = window.setTimeout(() => resolve(null), 3000);
    function onMsg(ev) {
      if (ev?.data?.type !== "EVR_COLLECTED") return;
      window.clearTimeout(timer);
      window.removeEventListener("message", onMsg);
      resolve({
        urls: Array.isArray(ev.data.urls) ? ev.data.urls : [],
        items: Array.isArray(ev.data.items) ? ev.data.items : [],
      });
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
    if (saved?.remaining?.length) {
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
      }
      const box = urlBoxPending();
      // 队列剩余优先；输入框若有新链接则追加在后
      const merged = Array.from(new Set([...saved.remaining, ...box]));
      el.urlBox.value = merged.join("\n");
      showBanner(
        `继续未完成队列：剩余 ${saved.remaining.length} 条（整表约 ${saved.total || "?"}）…`,
        "ok",
      );
    }

    const pending = urlBoxPending();
    // 有素材名也不再强制整包下载：直链 + url_names 即可在报告显示 name（快几个数量级）
    if (pending.length) {
      const allowFullFetch = pending.length <= 15;
      if (pending.every(preferAuthStream) || pending.some((u) => urlDisplayNames.has(u))) {
        try {
          const named = pending.filter((u) => urlDisplayNames.has(u)).length;
          showBanner(
            named
              ? `登录态直链开审（${pending.length}，含 ${named} 个素材名）…`
              : `登录态直链开审（${pending.length}）…`,
            "ok",
          );
          await startViaAuthStream(pending);
          return;
        } catch (e1) {
          if (!allowFullFetch) {
            const detail = friendlyError(e1);
            if (/已停止/.test(detail)) {
              showBanner(detail, "ok");
              syncStartEnabled();
              return;
            }
            const hint = /Cookie|登录态|未读到素材站/i.test(detail)
              ? "。请确认已登录 XMP 后重试"
              : /MySQL|2003|No buffer space|ENOBUFS|55/i.test(detail)
                ? "。本机数据库/网络资源耗尽，请稍等 10 秒后再点开始（不必整包取片）"
                : "。请稍后重试（已禁止整包取片）";
            throw new Error(`直链开审失败（${pending.length} 条）：${detail}${hint}`);
          }
          showBanner(`直链不可用，改整包取片（并行边审）…（${friendlyError(e1).slice(0, 60)}）`, "ok");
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
          if (!allowFullFetch) {
            throw new Error(
              `直链开审失败（已禁止整包取片 ${pending.length} 条）：${friendlyError(e1)}；鉴权：${friendlyError(e2)}`,
            );
          }
          try {
            showBanner("改整包取片兜底（并行边审）…", "ok");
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
    urlDisplayNames.clear();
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
    } else {
      showBanner(msg, "err");
    }
    syncStartEnabled();
  }
});

el.btnStop.addEventListener("click", () => {
  cancelRequested = true;
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  el.btnStop.disabled = true;
  el.btnStart.disabled = false;
  showBanner("已停止 · 未完成链接已保留，再点开始将继续", "ok");
  syncStartEnabled();
  // 不阻塞：只停「当前」任务；队列剩余由 startViaAuthStream persist，勿清后端其它批次
  const jid = jobId;
  void Promise.race([
    api("/stop", { method: "POST", json: jid ? { job_id: jid } : {} }),
    new Promise((r) => setTimeout(r, 2500)),
  ]).catch(() => {});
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
  const q = await loadSubmitQueue();
  if (q?.remaining?.length) {
    for (const [u, n] of Object.entries(q.names || {})) {
      if (u && n) rememberUrlName(u, n);
    }
    const box = urlBoxPending();
    const merged = Array.from(new Set([...q.remaining, ...box]));
    el.urlBox.value = merged.join("\n");
    showBanner(
      `检测到未完成队列 ${q.remaining.length} 条，点「开始审核」将继续（无需整表重来）`,
      "ok",
    );
    syncStartEnabled();
  }
})();
