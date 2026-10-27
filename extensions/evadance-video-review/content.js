(() => {
  const EVR_VER = "1.14.2";
  if (window.__evrFloatVer === EVR_VER && window.__evrFloatInstalled) return;
  if (window.__evrFloatInstalled && !window.__evrDispose) {
    // Old releases have anonymous listeners that cannot be safely removed.
    document.querySelectorAll('#evadance-vr-root,[data-evadance-vr]').forEach(n=>n.remove());
    window.__evrNeedsRefresh = true; return;
  }
  window.__evrDispose?.();
  window.__evrFloatInstalled = true;
  window.__evrFloatVer = EVR_VER;

  if (location.search.includes("embed=1") || location.pathname.startsWith("/embed/")) {
    return;
  }

  const ROOT_ID = "evadance-vr-root";
  // 清掉旧版残留（未刷新时可能仍是「审」）
  document.querySelectorAll(`#${ROOT_ID}, [data-evadance-vr]`).forEach((n) => n.remove());

  const root = document.createElement("div");
  root.id = ROOT_ID;
  root.setAttribute("data-evadance-vr", "1");
  root.setAttribute("data-evr-ver", EVR_VER);
  document.documentElement.appendChild(root);

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "evr-float-btn";
  btn.title = "EvaDance 视频审核（可拖动）";
  btn.setAttribute("aria-label", "打开 EvaDance 审核面板");
  btn.setAttribute("data-evr-fab", EVR_VER);
  btn.textContent = "ED";

  const drawer = document.createElement("div");
  drawer.className = "evr-drawer";
  drawer.setAttribute("aria-hidden", "true");

  const frame = document.createElement("iframe");
  frame.className = "evr-drawer-frame";
  frame.title = "EvaDance 视频审核";
  frame.src = chrome.runtime.getURL("panel.html");
  drawer.appendChild(frame);

  let drag = null;
  const POS_KEY = "evr-float-pos";

  function applyPos(x, y) {
    const maxX = Math.max(8, window.innerWidth - 56);
    const maxY = Math.max(8, window.innerHeight - 56);
    const left = Math.min(maxX, Math.max(8, x));
    const top = Math.min(maxY, Math.max(8, y));
    btn.style.left = `${left}px`;
    btn.style.top = `${top}px`;
    btn.style.right = "auto";
    btn.style.bottom = "auto";
    try {
      sessionStorage.setItem(POS_KEY, JSON.stringify({ left, top }));
    } catch {
      /* ignore */
    }
  }

  try {
    const saved = JSON.parse(sessionStorage.getItem(POS_KEY) || "null");
    if (saved && typeof saved.left === "number" && typeof saved.top === "number") {
      applyPos(saved.left, saved.top);
    }
  } catch {
    /* default */
  }

  function setFabVisible(visible) {
    btn.hidden = !visible;
    btn.style.display = visible ? "" : "none";
    btn.style.opacity = visible ? "" : "0";
    btn.style.visibility = visible ? "" : "hidden";
    btn.style.pointerEvents = visible ? "" : "none";
    btn.setAttribute("aria-hidden", visible ? "false" : "true");
  }

  function setOpen(open) {
    drawer.classList.toggle("is-open", open);
    drawer.setAttribute("aria-hidden", open ? "false" : "true");
    btn.classList.toggle("is-open", open);
    root.classList.toggle("is-drawer-open", open);
    setFabVisible(!open);
    if (open) {
      try {
        frame.contentWindow?.postMessage(
          { type: "EVR_PAGE_INFO", href: location.href, platform: MaterialIdentity.capture(document).recognized ? "xmp" : null },
          "*",
        );
      } catch {
        /* ignore */
      }
    }
  }

  function toggle() {
    setOpen(!drawer.classList.contains("is-open"));
  }

  function absUrl(href) {
    try {
      return new URL(href, location.href).href;
    } catch {
      return "";
    }
  }

  function looksMedia(u) {
    if (!u || !/^https?:\/\//i.test(u)) return false;
    // 封面/缩略图：XMP 的 video_cover*、普通图片扩展名
    if (/\.(jpg|jpeg|png|gif|webp|bmp|svg|ico)(\?|#|$)/i.test(u)) return false;
    if (/\/video_cover(_multi)?\b/i.test(u)) return false;
    if (/\/(cover|thumb|thumbnail|poster|snapshot)\b/i.test(u)) return false;
    if (/\.(mp4|mov|mkv|avi|m4v|webm|flv|wmv|ts|m3u8)(\?|#|$)/i.test(u)) return true;
    if (/\/(video|media|play|stream|download|oss|cdn)\b/i.test(u)) return true;
    if (/\b(mp4|videoUrl|video_url|playUrl|play_url|fileUrl|file_url)\b/i.test(u)) return true;
    return false;
  }

  function pushUrl(set, raw) {
    const u = absUrl(String(raw || "").trim());
    if (looksMedia(u)) set.add(u);
  }

  function collectFromEl(el, set) {
    if (!el || el.nodeType !== 1) return;
    const attrs = [
      "href",
      "src",
      "data-url",
      "data-src",
      "data-href",
      "data-video",
      "data-video-url",
      "data-file",
      "data-path",
      "data-original",
      "data-download",
    ];
    for (const a of attrs) {
      const v = el.getAttribute?.(a);
      if (v) pushUrl(set, v);
    }
    // data-* 里可能塞了 JSON
    for (const attr of Array.from(el.attributes || [])) {
      if (!/^data-/i.test(attr.name)) continue;
      const val = attr.value || "";
      if (val.length > 8 && /https?:\/\//i.test(val)) {
        const m = val.match(/https?:\/\/[^\s"'<>\\]+/gi) || [];
        m.forEach((x) => pushUrl(set, x.replace(/[,)\]}]+$/, "")));
      }
    }
  }

  /** 从表格行提取素材展示名（XMP material_name / 文件名列），不要 CDN 路径。 */
  function extractRowName(row) {
    if (!row || row.nodeType !== 1) return "";
    const attrKeys = [
      "data-name",
      "data-title",
      "data-material-name",
      "data-filename",
      "data-file-name",
      "title",
      "aria-label",
    ];
    for (const a of attrKeys) {
      const v = String(row.getAttribute?.(a) || "").trim();
      if (v.length >= 3 && !/^https?:\/\//i.test(v) && v.length <= 220) return v.slice(0, 200);
    }
    const cells = Array.from(
      row.querySelectorAll?.("td, th, [role='cell'], [role='gridcell'], .ant-table-cell") || [],
    );
    // 优先：单元格文本本身像「xxx.mp4」素材名
    for (const c of cells) {
      for (const a of attrKeys) {
        const v = String(c.getAttribute?.(a) || "").trim();
        if (v.length >= 3 && !/^https?:\/\//i.test(v) && v.length <= 220) return v.slice(0, 200);
      }
      const t = String(c.innerText || c.textContent || "")
        .trim()
        .replace(/\s+/g, " ");
      if (!t || t.length > 220 || /^https?:\/\//i.test(t)) continue;
      if (/\.(mp4|mov|mkv|webm|m4v|avi)\b/i.test(t)) return t.slice(0, 200);
    }
    // 次选：较长的非日期/纯数字单元格（常见素材名列）
    let best = "";
    for (const c of cells) {
      const t = String(c.innerText || c.textContent || "")
        .trim()
        .replace(/\s+/g, " ");
      if (!t || t.length < 6 || t.length > 200) continue;
      if (/^https?:\/\//i.test(t)) continue;
      if (/^\d{4}[-/]\d{1,2}[-/]\d{1,2}/.test(t)) continue;
      if (/^\d+(\.\d+)?(s|秒|min|分钟)?$/i.test(t)) continue;
      if (/^(视频|图片|image|video|未删除|已删除)$/i.test(t)) continue;
      if (t.length > best.length) best = t;
    }
    return best.slice(0, 200);
  }

  let selectionInfo = null;
  async function collectWithPreviews(previewIds,requestId) {
    const started=Date.now();
    const initial=MaterialIdentity.capture(document);
    if(!initial.recognized || !Array.isArray(previewIds) || !previewIds.length) return collectMediaItems();
    console.info('EVA preview capture started',JSON.stringify({version:EVR_VER,count:previewIds.length,at:started}));
    const result=await MaterialIdentity.captureWithPreviews(document,{localIds:previewIds,onProgress:(current,total)=>frame.contentWindow?.postMessage({type:'EVR_CAPTURE_PROGRESS',requestId,current,total},'*')});
    selectionInfo=result.selectionInfo;
    console.info('EVA preview capture completed',JSON.stringify({version:EVR_VER,elapsed_ms:Date.now()-started,complete:selectionInfo.complete,timings:selectionInfo.preview_timings}));
    return result.items;
  }
  function collectMediaItems() {
    const capture = MaterialIdentity.capture(document);
    selectionInfo = capture.selectionInfo;
    if (capture.recognized) return capture.items;
    /** @type {Map<string, string>} */
    const urlToName = new Map();

    const rowSelectors = [
      "tr:has(input[type=checkbox]:checked)",
      "tr:has(input:checked)",
      "[role=row]:has(input:checked)",
      ".ant-table-row-selected",
      ".is-selected",
      ".selected",
      "[aria-selected=true]",
      "tr.on",
      "tr.active",
    ];

    let rows = [];
    for (const sel of rowSelectors) {
      try {
        rows = Array.from(document.querySelectorAll(sel));
      } catch {
        rows = [];
      }
      if (rows.length) break;
    }

    const scopes = rows.length ? rows : [document.body];
    for (const scope of scopes) {
      const set = new Set();
      collectFromEl(scope, set);
      scope.querySelectorAll?.("a, video, source, img, [data-url], [data-src], [href], [src]").forEach((n) => {
        collectFromEl(n, set);
      });
      const rowName = rows.length ? extractRowName(scope) : "";
      for (const u of set) {
        if (!urlToName.has(u) || (rowName && !urlToName.get(u))) {
          urlToName.set(u, rowName || urlToName.get(u) || "");
        }
      }
    }

    // 页面上已打开的播放器（可能没有行名）
    document.querySelectorAll("video").forEach((v) => {
      const set = new Set();
      if (v.currentSrc) pushUrl(set, v.currentSrc);
      if (v.src) pushUrl(set, v.src);
      v.querySelectorAll("source").forEach((s) => pushUrl(set, s.src));
      const near =
        extractRowName(v.closest?.("tr, [role=row], .ant-table-row, li, .list-item") || null) ||
        String(v.getAttribute("title") || v.getAttribute("aria-label") || "").trim();
      for (const u of set) {
        if (!urlToName.has(u)) urlToName.set(u, near.slice(0, 200));
        else if (near && !urlToName.get(u)) urlToName.set(u, near.slice(0, 200));
      }
    });

    // 选中文本里的链接
    const selText = String(window.getSelection?.()?.toString() || "");
    (selText.match(/https?:\/\/[^\s]+/gi) || []).forEach((x) => {
      const u = absUrl(x);
      if (looksMedia(u) && !urlToName.has(u)) urlToName.set(u, "");
    });

    return Array.from(urlToName.entries()).map(([url, name]) => ({
      url,
      name: String(name || "").trim(),
    }));
  }

  function collectMediaUrls() {
    return collectMediaItems().map((x) => x.url);
  }

  btn.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    drag = {
      pid: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origLeft: btn.offsetLeft,
      origTop: btn.offsetTop,
      moved: false,
    };
    btn.setPointerCapture(e.pointerId);
  });

  btn.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.pid) return;
    const dx = e.clientX - drag.startX;
    const dy = e.clientY - drag.startY;
    if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
    if (drag.moved) applyPos(drag.origLeft + dx, drag.origTop + dy);
  });

  function endDrag(e) {
    if (!drag || e.pointerId !== drag.pid) return;
    const wasDrag = drag.moved;
    drag = null;
    try {
      btn.releasePointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    if (!wasDrag) toggle();
  }

  btn.addEventListener("pointerup", endDrag);
  btn.addEventListener("pointercancel", endDrag);

  const runtimeListener = (msg, _s, sendResponse) => {
    if (msg?.type === 'EVR_CONTENT_PING') {sendResponse({ok:true,version:EVR_VER,canDispose:true});return false;}
    if (msg?.version && msg.version !== EVR_VER) {sendResponse({ok:false,error:'页面脚本版本不一致，请刷新页面'});return false;}
    if (msg?.type === "EVR_TOGGLE_DRAWER") {
      toggle();
      sendResponse({ ok: true });
      return true;
    }
    if (msg?.type === "EVR_CLOSE_DRAWER") {
      setOpen(false);
      sendResponse({ ok: true });
      return true;
    }
    if (msg?.type === "EVR_COLLECT_MEDIA") {
      void collectWithPreviews(msg.previewIds).then(items=>sendResponse({
        ok: true,
        urls:items.map(x=>x.url).filter(Boolean),
        items,
        count: items.length,
        page: location.href,
        selectionInfo,
        version: EVR_VER,
      })).catch(e=>sendResponse({ok:false,error:e.message}));
      return true;
    }
    return false;
  };

  const windowListener = (ev) => {
    if (ev.source !== frame.contentWindow || ev.origin !== new URL(chrome.runtime.getURL('panel.html')).origin) return;
    if (ev?.data?.type === "EVR_CLOSE_DRAWER") setOpen(false);
    if (ev?.data?.type === "EVR_REQUEST_PAGE") {
      frame.contentWindow?.postMessage(
        { type: "EVR_PAGE_INFO", href: location.href, platform: MaterialIdentity.capture(document).recognized ? "xmp" : null },
        "*",
      );
    }
    if (ev?.data?.type === "EVR_REQUEST_COLLECT") {
      void collectWithPreviews(ev.data.previewIds,ev.data.requestId).then(items=>{console.info('EVA capture response',JSON.stringify({requestId:ev.data.requestId,count:items.length}));return frame.contentWindow?.postMessage(
        {
          type: "EVR_COLLECTED",
          requestId:ev.data.requestId,
          urls: items.map((x) => x.url).filter(Boolean),
          items,
          selectionInfo,
        },
        "*",
      );}).catch(e=>{console.error('EVA capture failed',e);frame.contentWindow?.postMessage({type:'EVR_COLLECTED',requestId:ev.data.requestId,error:e.message,selectionInfo:{recognized:true,complete:false}},'*');});
    }
    if (ev?.data?.type === "EVR_DOWNLOAD_URL" && ev.data.url) {
      const { url, reqId, idx, displayName } = ev.data;
      void (async () => {
        try {
          const res = await fetch(String(url), {
            credentials: "include",
            redirect: "follow",
            // 用页面 referrer，CDN 常校验来路；扩展源会 403
            referrer: location.href,
            referrerPolicy: "unsafe-url",
            headers: {
              Accept: "video/*,application/octet-stream,*/*",
            },
          });
          if (!res.ok) {
            throw new Error(`HTTP ${res.status}`);
          }
          const ct = (res.headers.get("content-type") || "").toLowerCase();
          if (ct.includes("text/html") || ct.includes("application/json")) {
            throw new Error("返回的不是视频文件");
          }
          const buf = await res.arrayBuffer();
          if (!buf || buf.byteLength < 1024) throw new Error("下载内容过小");
          let name = String(displayName || "").trim();
          if (!name) {
            try {
              const last = decodeURIComponent(
                new URL(url).pathname.split("/").filter(Boolean).pop() || "",
              );
              if (last) name = last.slice(0, 180);
            } catch {
              /* ignore */
            }
          }
          if (!name) name = `video_${(idx || 0) + 1}.mp4`;
          name = name.replace(/[\/\\?%*:|"<>]/g, "_").slice(0, 180);
          if (!/\.(mp4|mov|mkv|webm|avi|m4v)$/i.test(name)) name += ".mp4";
          frame.contentWindow?.postMessage(
            {
              type: "EVR_DOWNLOAD_DONE",
              reqId,
              ok: true,
              buf,
              name,
              contentType: ct || "video/mp4",
              size: buf.byteLength,
            },
            "*",
            [buf],
          );
        } catch (e) {
          frame.contentWindow?.postMessage(
            {
              type: "EVR_DOWNLOAD_DONE",
              reqId,
              ok: false,
              error: String(e?.message || e),
            },
            "*",
          );
        }
      })();
    }
  };
  // Browser page -> isolated content script -> extension service worker.
  // The content script never exposes chrome.runtime or accepts arbitrary origins.
  const catalogImportListener = (ev) => {
    if (ev.source !== window || ev.origin !== location.origin ||
        ev.data?.type !== "EVR_CATALOG_IMPORT") return;
    const requestId = ev.data?.requestId;
    if (typeof requestId !== "string" || !/^[0-9a-f-]{36}$/i.test(requestId)) return;
    void (async () => {
      try {
        const page = new URL(location.href);
        if (!/^\/tools\/xmp-creative\/?$/.test(page.pathname))
          throw new Error("此页面不允许导入中央素材");
        const stored = await chrome.storage.sync.get({ baseUrl: "http://127.0.0.1:8000" });
        const base = new URL(String(stored.baseUrl || "http://127.0.0.1:8000"));
        const devLoopback = ["127.0.0.1", "localhost"].includes(page.hostname) &&
          page.hostname === base.hostname &&
          ["5173", "5178", "8000"].includes(page.port || "80") &&
          ["5173", "5178", "8000"].includes(base.port || "80");
        if (page.origin !== base.origin && !devLoopback)
          throw new Error("只能从插件设置的 EVA 地址导入");
        const response = await chrome.runtime.sendMessage({ type: "EVR_CATALOG_IMPORT", csv: ev.data.csv });
        window.postMessage({ type: "EVR_CATALOG_IMPORT_RESULT", requestId,
          ok: response?.ok === true, result: response?.data,
          error: response?.error || "" }, location.origin);
      } catch (error) {
        window.postMessage({ type: "EVR_CATALOG_IMPORT_RESULT", requestId, ok: false,
          error: String(error.message || error) }, location.origin);
      }
    })();
  };
  chrome.runtime.onMessage.addListener(runtimeListener);
  window.addEventListener('message', windowListener);
  window.addEventListener('message', catalogImportListener);
  window.__evrDispose = () => {
    chrome.runtime.onMessage.removeListener(runtimeListener);
    window.removeEventListener('message',windowListener);
    window.removeEventListener('message',catalogImportListener);
    root.remove(); window.__evrFloatInstalled=false;
  };

  root.appendChild(drawer);
  root.appendChild(btn);
})();
