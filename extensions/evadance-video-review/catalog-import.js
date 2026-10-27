/* EVA XMP catalog CSV -> persistent, review-only inbox. No AI calls. */
(function (root) {
  "use strict";
  const KEY = "evr_catalog_inbox_v1";
  const MAX_ROWS = 5000;
  const MAX_BYTES = 3 * 1024 * 1024;
  const MAX_ITEMS = 5000;

  function parseCsv(input) {
    if (typeof input !== "string" || input.length > MAX_BYTES) throw new Error("CSV 超出3MB限制");
    const text = input.replace(/^\uFEFF/, "");
    const rows = [];
    let row = [], cell = "", quoted = false;
    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === '"') {
        if (quoted && text[i + 1] === '"') { cell += '"'; i += 1; }
        else if (quoted) quoted = false;
        else if (!cell) quoted = true;
        else throw new Error("CSV 引号格式错误");
      } else if (quoted) cell += ch;
      else if (ch === ',') { row.push(cell); cell = ""; }
      else if (ch === '\r' || ch === '\n') {
        if (ch === '\r' && text[i + 1] === '\n') i += 1;
        row.push(cell); cell = "";
        if (row.some(x => x.trim())) rows.push(row);
        row = [];
        if (rows.length > MAX_ROWS + 1) throw new Error("单次最多导入5000条素材");
      } else cell += ch;
    }
    if (quoted) throw new Error("CSV 引号没有闭合");
    if (cell || row.length) { row.push(cell); if (row.some(x => x.trim())) rows.push(row); }
    return rows;
  }

  function parseItems(csv) {
    const rows = parseCsv(csv);
    if (rows.length < 2) throw new Error("CSV 不包含素材数据");
    const head = rows[0].map(s => String(s).trim());
    const id = head.indexOf("Local ID"), name = head.indexOf("素材名称"), url = head.indexOf("视频链接");
    if ([id, name, url].some(i => i < 0)) throw new Error("仅接受 EVA 中央素材 CSV（Local ID、素材名称、视频链接）");
    const byId = new Map(), byUrl = new Map();
    let invalid = 0, duplicates = 0;
    for (const cells of rows.slice(1)) {
      const lid = String(cells[id] || "").trim();
      const filename = String(cells[name] || "").trim().slice(0, 220);
      const raw = String(cells[url] || "").trim();
      if (!/^[1-9]\d{0,19}$/.test(lid) || !filename || !raw || /^[=+\-@]/.test(filename)) {
        invalid++; continue;
      }
      let href;
      try {
        const parsed = new URL(raw);
        if (parsed.protocol !== "https:" || parsed.username || parsed.password) throw Error("unsafe");
        parsed.hash = "";
        href = parsed.href;
      } catch { invalid++; continue; }
      if (byId.has(lid) || byUrl.has(href)) {
        const old = byId.get(lid) || byUrl.get(href);
        if (old.local_id !== lid || old.video_url !== href) { invalid++; continue; }
        duplicates++; continue;
      }
      const item = { local_id: lid, name: filename, video_url: href, source: "central_catalog",
        identity_verified: false };
      byId.set(lid, item); byUrl.set(href, item);
    }
    return { items: [...byId.values()], invalid, duplicates, sourceRows: rows.length - 1 };
  }

  function createStore(storage) {
    let chain = Promise.resolve();
    async function snapshot() {
      const data = await storage.get({ [KEY]: { version: 1, items: [], updated_at: 0 } });
      const value = data[KEY];
      if (!value || value.version !== 1 || !Array.isArray(value.items)) throw new Error("插件待审核队列格式异常");
      return value;
    }
    function queue(work) {
      const result = chain.then(work);
      chain = result.catch(() => {});
      return result;
    }
    return {
      snapshot,
      importCsv(csv) {
        return queue(async () => {
          const parsed = parseItems(csv);
          if (!parsed.items.length) throw new Error("CSV 没有可用的 HTTPS 视频链接，请检查导出结果");
          const current = await snapshot();
          const ids = new Map(current.items.map(it => [it.local_id, it]));
          const urls = new Map(current.items.map(it => [it.video_url, it]));
          let added = 0, duplicates = parsed.duplicates, invalid = parsed.invalid;
          const items = [...current.items];
          for (const item of parsed.items) {
            const existing = ids.get(item.local_id) || urls.get(item.video_url);
            if (existing) {
              if (existing.local_id === item.local_id && existing.video_url === item.video_url) duplicates++;
              else invalid++;
              continue;
            }
            if (items.length >= MAX_ITEMS) throw new Error("插件待审核队列达到5000条上限，请处理后再导入");
            items.push(item);
            ids.set(item.local_id, item); urls.set(item.video_url, item); added++;
          }
          const next = { version: 1, items, updated_at: Date.now() };
          if (added) await storage.set({ [KEY]: next });
          return { added, duplicates, invalid, total: items.length,
            sourceRows: parsed.sourceRows, saved: true };
        });
      },
      clear() {
        return queue(async () => {
          await storage.set({ [KEY]: { version: 1, items: [], updated_at: Date.now() } });
          return { ok: true };
        });
      },
    };
  }

  const api = { KEY, MAX_ROWS, parseCsv, parseItems, createStore };
  root.EvrCatalogImport = api;
  if (typeof module !== "undefined") module.exports = api;
})(globalThis);
