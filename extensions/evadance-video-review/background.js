const DEFAULT_BASE = "http://127.0.0.1:5173";

async function getBaseUrl() {
  const { baseUrl } = await chrome.storage.sync.get({ baseUrl: DEFAULT_BASE });
  return String(baseUrl || DEFAULT_BASE).replace(/\/+$/, "");
}

async function toggleDrawerOnTab(tabId) {
  try {
    await chrome.tabs.sendMessage(tabId, { type: "EVR_TOGGLE_DRAWER" });
  } catch {
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"],
      });
      await chrome.scripting.insertCSS({
        target: { tabId },
        files: ["content.css"],
      });
      await chrome.tabs.sendMessage(tabId, { type: "EVR_TOGGLE_DRAWER" });
    } catch (e) {
      console.warn("EVR toggle failed", e);
    }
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

async function fetchUpload({ url, idx, baseUrl, referer }) {
  const { blob, contentType } = await fetchWithCookies(url, referer);
  let name = fileNameFromUrl(url, idx || 0);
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

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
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
      });
      return { ok: true, ...data };
    })()
      .then((r) => sendResponse(r))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e) }));
    return true;
  }
  return false;
});

chrome.action.onClicked.addListener((tab) => {
  if (tab?.id != null) void toggleDrawerOnTab(tab.id);
});
