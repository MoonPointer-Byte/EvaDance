/* Authenticated, bounded report transfer shared by the offscreen document and tests. */
(function (root) {
  "use strict";
  const MAX_BYTES = 25 * 1024 * 1024;
  const MAX_EXPANDED = 80 * 1024 * 1024;
  function crc32(bytes) {
    let crc = -1;
    for (const byte of bytes) {
      crc ^= byte;
      for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
    }
    return (crc ^ -1) >>> 0;
  }
  async function validateXlsx(bytes) {
    const bad = () => { throw new Error("服务器返回的不是完整有效的 Excel 报告，请重新下载或检查服务器原件"); };
    if (bytes.length < 22 || bytes.length > MAX_BYTES) bad();
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let end = bytes.length - 22;
    while (end >= Math.max(0, bytes.length - 65557) && view.getUint32(end, true) !== 0x06054b50) end--;
    if (end < 0 || end + 22 > bytes.length || view.getUint32(end, true) !== 0x06054b50 || end + 22 + view.getUint16(end + 20, true) !== bytes.length) bad();
    if (view.getUint16(end + 4, true) || view.getUint16(end + 6, true)) bad();
    const count = view.getUint16(end + 10, true), size = view.getUint32(end + 12, true), start = view.getUint32(end + 16, true);
    if (!count || count > 4096 || start + size !== end) bad();
    const names = new Set(); let cursor = start, expanded = 0;
    for (let i = 0; i < count; i++) {
      if (cursor + 46 > end || view.getUint32(cursor, true) !== 0x02014b50) bad();
      const flags = view.getUint16(cursor + 8, true), method = view.getUint16(cursor + 10, true);
      const crc = view.getUint32(cursor + 16, true), packed = view.getUint32(cursor + 20, true), unpacked = view.getUint32(cursor + 24, true);
      const length = view.getUint16(cursor + 28, true), extra = view.getUint16(cursor + 30, true), comment = view.getUint16(cursor + 32, true), local = view.getUint32(cursor + 42, true);
      if (flags & 1 || ![0, 8].includes(method) || cursor + 46 + length + extra + comment > end || local + 30 > start || view.getUint32(local, true) !== 0x04034b50) bad();
      const name = new TextDecoder().decode(bytes.subarray(cursor + 46, cursor + 46 + length));
      if (names.has(name)) bad(); names.add(name);
      expanded += unpacked; if (expanded > MAX_EXPANDED) throw new Error("Excel 解压体积超过安全限制，未保存文件");
      const offset = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      if (offset + packed > start) bad();
      let contents = bytes.subarray(offset, offset + packed);
      if (method === 8) {
        const reader = new Blob([contents]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
        const chunks = []; let got = 0;
        try {
          while (true) {
            const part = await reader.read(); if (part.done) break;
            got += part.value.length; if (got > unpacked || got > MAX_EXPANDED) bad(); chunks.push(part.value);
          }
          contents = new Uint8Array(got); let at = 0;
          for (const chunk of chunks) { contents.set(chunk, at); at += chunk.length; }
        } finally { await reader.cancel().catch(() => {}); }
      }
      if (contents.length !== unpacked || crc32(contents) !== crc) bad();
      cursor += 46 + length + extra + comment;
    }
    if (cursor !== end || !names.has("[Content_Types].xml") || !names.has("_rels/.rels") || !names.has("xl/workbook.xml") || ![...names].some(n => /^xl\/worksheets\/[^/]+\.xml$/.test(n))) bad();
    return true;
  }
  async function fetchReport(url, fetcher = fetch, headers = {}) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 60000);
    let reader;
    try {
      const response = await fetcher(url, { credentials: "include", redirect: "error", headers, signal: controller.signal });
      if ([401, 403].includes(response.status)) throw new Error("EVA 登录已失效或没有报告权限，请登录当前 EVA 后重新下载");
      if ([404, 410].includes(response.status)) throw new Error("服务器报告原件不存在或已被清理，无法下载");
      if (!response.ok) throw new Error(`报告下载失败 HTTP ${response.status}`);
      if (/html|json/i.test(response.headers.get("content-type") || "")) throw new Error("报告接口返回了登录页或错误信息，不是 Excel；请检查 EVA 登录态");
      if (Number(response.headers.get("content-length")) > MAX_BYTES) throw new Error("报告超过 25 MB 安全限制，请从 EVA 页面直接下载");
      if (!response.body) throw new Error("报告内容为空，未保存文件");
      reader = response.body.getReader(); const chunks = []; let length = 0;
      while (true) {
        const part = await reader.read(); if (part.done) break;
        length += part.value.length;
        if (length > MAX_BYTES) throw new Error("报告超过 25 MB 安全限制，未保存文件");
        chunks.push(part.value);
      }
      const bytes = new Uint8Array(length); let offset = 0;
      for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
      await validateXlsx(bytes);
      return new Blob([bytes], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
    } catch (e) {
      if (e.name === "AbortError") throw new Error("报告下载超时，请检查网络后重试");
      if (e instanceof TypeError) throw new Error("报告网络连接失败或接口发生登录重定向，请检查 EVA 地址及登录态");
      throw e;
    } finally { clearTimeout(timer); if (reader) await reader.cancel().catch(() => {}); }
  }
  root.ReportBody = { MAX_BYTES, validateXlsx, fetchReport, crc32 };
  if (typeof module !== "undefined") module.exports = root.ReportBody;
})(globalThis);
