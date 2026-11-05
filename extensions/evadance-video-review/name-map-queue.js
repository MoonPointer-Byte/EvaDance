/* Import video links from a separately chosen name map without triggering any audit.
 * This helper is intentionally independent of Chrome and the server so it can
 * be tested with thousands of synthetic rows and never calls paid model APIs.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.EvrNameMapQueue = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  function prepare(urls, { isPageUrl = () => false, canonical = url => url, max = 10000 } = {}) {
    if (!Array.isArray(urls)) throw new Error("名称表未提供视频链接列表");
    if (urls.length > max) throw new Error("单份名称表超过 " + max + " 条链接，请先分表导入");
    const seen = new Set();
    const accepted = [];
    let invalid = 0;
    let duplicates = 0;
    for (const raw of urls) {
      const url = String(raw || "").trim();
      try {
        const parsed = new URL(url);
        if (!["http:", "https:"].includes(parsed.protocol) || isPageUrl(url)) {
          invalid += 1;
          continue;
        }
        const identity = canonical(url) || parsed.href;
        if (seen.has(identity)) {
          duplicates += 1;
          continue;
        }
        seen.add(identity);
        accepted.push(url);
      } catch {
        invalid += 1;
      }
    }
    return { urls: accepted, invalid, duplicates };
  }

  function queueBlockReason({ busy = false, localFiles = 0, pendingUrls = 0, catalogRows = 0,
                              stagedBatches = 0, resumedUrls = 0 } = {}) {
    if (busy) return "有正在进行的导入/审核操作，请先结束当前操作";
    if (localFiles || pendingUrls || catalogRows || stagedBatches || resumedUrls)
      return "当前已有待审核素材或未完成的续跑队列。请先核对并清空本次待审核，再从名称表导入，避免混入之前的XMP素材或重复提交";
    return "";
  }

  return { prepare, queueBlockReason };
});
