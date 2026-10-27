// Offscreen supports Blob URLs; the MV3 service worker does not. No filesystem access.
const reportBlobs = new Map();
chrome.runtime.onMessage.addListener((msg, sender, respond) => {
  if (sender.id !== chrome.runtime.id || msg?.target !== "evr-report-offscreen") return false;
  if (msg.action === "release") {
    const entry = reportBlobs.get(msg.token);
    if (entry) URL.revokeObjectURL(entry.url);
    reportBlobs.delete(msg.token); respond({ ok: true }); return false;
  }
  if (msg.action === "prepare") {
    // Only one download owns a report Blob at a time; bounded to 25 MB.
    if (reportBlobs.size) { respond({ ok: false, error: "上一份报告仍在保存，请稍后重试" }); return false; }
    const ping = setInterval(() => { void chrome.runtime.sendMessage({ type: "EVR_REPORT_PING" }).catch(() => {}); }, 20000);
    ReportBody.fetchReport(msg.url, globalThis.fetch, msg.headers || {}).then(blob => {
      const url = URL.createObjectURL(blob);
      reportBlobs.set(msg.token, { url, at: Date.now() }); respond({ ok: true, url, size: blob.size });
    }).catch(e => respond({ ok: false, error: e.message })).finally(() => clearInterval(ping));
    return true;
  }
  return false;
});
// Recover orphan object URLs if a message/worker dies between preparation and save.
setInterval(async () => {
  if (!reportBlobs.size) return;
  try {
    const response = await chrome.runtime.sendMessage({ type: "EVR_REPORT_DOWNLOAD", action: "leases" });
    if (!response?.ok) return;
    const live = new Set(response.data);
    for (const [token, entry] of reportBlobs) if (!live.has(token) && Date.now() - entry.at > 120000) {
      URL.revokeObjectURL(entry.url); reportBlobs.delete(token);
    }
  } catch { /* No guesses while the worker is restarting. */ }
}, 60000);
