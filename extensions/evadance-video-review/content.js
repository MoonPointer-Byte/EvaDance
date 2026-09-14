(() => {
  const EVR_VER = "1.9.1";
  if (window.__evrFloatVer === EVR_VER && window.__evrFloatInstalled) return;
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
          { type: "EVR_PAGE_INFO", href: location.href },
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

  function collectMediaUrls() {
    const set = new Set();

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
      collectFromEl(scope, set);
      scope.querySelectorAll?.("a, video, source, img, [data-url], [data-src], [href], [src]").forEach((n) => {
        collectFromEl(n, set);
      });
    }

    // 页面上已打开的播放器
    document.querySelectorAll("video").forEach((v) => {
      if (v.currentSrc) pushUrl(set, v.currentSrc);
      if (v.src) pushUrl(set, v.src);
      v.querySelectorAll("source").forEach((s) => pushUrl(set, s.src));
    });

    // 选中文本里的链接
    const selText = String(window.getSelection?.()?.toString() || "");
    (selText.match(/https?:\/\/[^\s]+/gi) || []).forEach((x) => pushUrl(set, x));

    return Array.from(set);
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

  chrome.runtime.onMessage.addListener((msg, _s, sendResponse) => {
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
      const urls = collectMediaUrls();
      sendResponse({
        ok: true,
        urls,
        count: urls.length,
        page: location.href,
      });
      return false;
    }
    return false;
  });

  window.addEventListener("message", (ev) => {
    if (ev?.data?.type === "EVR_CLOSE_DRAWER") setOpen(false);
    if (ev?.data?.type === "EVR_REQUEST_PAGE") {
      frame.contentWindow?.postMessage(
        { type: "EVR_PAGE_INFO", href: location.href },
        "*",
      );
    }
    if (ev?.data?.type === "EVR_REQUEST_COLLECT") {
      const urls = collectMediaUrls();
      frame.contentWindow?.postMessage({ type: "EVR_COLLECTED", urls }, "*");
    }
    if (ev?.data?.type === "EVR_DOWNLOAD_URL" && ev.data.url) {
      const { url, reqId, idx } = ev.data;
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
          let name = "";
          try {
            const last = decodeURIComponent(
              new URL(url).pathname.split("/").filter(Boolean).pop() || "",
            );
            if (last) name = last.slice(0, 180);
          } catch {
            /* ignore */
          }
          if (!name) name = `video_${(idx || 0) + 1}.mp4`;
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
  });

  root.appendChild(drawer);
  root.appendChild(btn);
})();
