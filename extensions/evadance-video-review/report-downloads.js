/* Browser-local report records. Deliberately independent of ReviewCache. */
(function (root) {
  "use strict";
  const KEY = "evr_report_downloads_v1", SETTINGS = "evr_report_settings_v1";
  const DEFAULTS = { subdir: "EVA视频审核报告", saveAs: false, auto: false };
  const ACTIVE = ["waiting", "fetching", "downloading"];
  function service(base) {
    const u = new URL(base);
    if (!/^https?:$/.test(u.protocol) || u.username || u.password || u.search || u.hash) throw new Error("无效 EVA 服务地址");
    return u.origin + u.pathname.replace(/\/+$/, "");
  }
  function subdir(value) {
    const text = String(value || "").trim();
    const parts = text.split("/");
    if (!text || text.length > 160 || parts.length > 3 || parts.some(p => !p || p === "." || p === ".." || p.endsWith(".") || p.endsWith(" ") || /[<>:"\\|?*\x00-\x1f]/.test(p) || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)/i.test(p))) throw new Error("保存子目录必须是下载目录内的相对目录，不能包含绝对路径、.. 或非法字符");
    return text;
  }
  function keyOf(base, jobId, idx) { return JSON.stringify([service(base), String(jobId), Number(idx)]); }
  function descriptor(input) {
    const base = service(input.base), endpoint = service(input.endpointBase || input.base);
    const a = new URL(base), b = new URL(endpoint);
    if (a.protocol !== b.protocol || a.hostname !== b.hostname || a.pathname !== b.pathname || (a.port !== b.port && !(["5173", "8000"].includes(a.port) && ["5173", "8000"].includes(b.port)))) throw new Error("报告地址与 EVA 服务不一致，拒绝下载");
    const job_id = String(input.job_id || ""); const idx = Number(input.idx);
    if (!/^[\w-]{1,128}$/.test(job_id) || !Number.isInteger(idx) || idx < 0 || idx > 999) throw new Error("报告任务编号或序号无效");
    return { base, endpointBase: endpoint, job_id, idx, key: keyOf(base, job_id, idx) };
  }
  function filename(item, settings, date = new Date()) {
    // Local browser date, not a server timestamp. Full job id avoids short-id collisions.
    const day = `${date.getFullYear()}${String(date.getMonth()+1).padStart(2,"0")}${String(date.getDate()).padStart(2,"0")}`;
    return `${subdir(settings.subdir)}/质检报告_${day}_${item.job_id}_${String(item.idx + 1).padStart(2,"0")}.xlsx`;
  }
  function createManager(storage, downloads, transport) {
    let writes = Promise.resolve(), pumping = null, reconciling = null;
    let pumpRequested = false, lastStatusReconcile = 0;
    const read = async () => {
      const result = await storage.get({ [KEY]: { version: 1, records: {} } });
      if (result[KEY]?.version !== 1 || !result[KEY].records) throw new Error("本机报告下载记录无法读取");
      return result[KEY];
    };
    const mutate = fn => {
      const task = writes.then(async () => { const state = await read(); const result = fn(state); await storage.set({ [KEY]: state }); return result; });
      writes = task.catch(() => {}); return task;
    };
    const settings = async () => {
      const values = await storage.get({ [SETTINGS]: DEFAULTS });
      return { ...DEFAULTS, ...values[SETTINGS] };
    };
    async function release(record) { try { await transport.release(record.attempt); } catch { /* Reconcile retries after wake. */ } }
    async function refresh(record) {
      if (!record.downloadId) return record;
      const items = await downloads.search({ id: record.downloadId });
      const item = items[0];
      const result = await mutate(state => {
        const r = state.records[record.attempt]; if (!r) return record;
        if (!item) { r.state = "missing"; r.error = "Chrome 下载记录已清理，请重新下载"; }
        else if (item.state === "complete" && item.exists === false) { r.state = "missing"; r.error = "文件已移动或删除，请重新下载"; }
        else if (item.state === "complete") {
          r.state = "complete"; r.completedAt = item.endTime || r.completedAt || new Date().toISOString(); r.localFilename = item.filename; r.error = "";
        } else if (item.state === "interrupted") { r.state = item.error === "USER_CANCELED" ? "cancelled" : "failed"; r.error = item.error || "下载中断"; }
        else { r.state = "downloading"; r.error = ""; }
        return { ...r };
      });
      if (!ACTIVE.includes(result.state)) await release(result);
      return result;
    }
    function pump() {
      // Completion event may arrive while the old pump is still unwinding.
      // Remember the wake-up so the next report cannot remain stuck forever.
      if (pumping) { pumpRequested = true; return pumping; }
      pumping = (async () => {
        while (true) {
          await writes;
          const state = await read(), records = Object.values(state.records);
          if (records.some(r => ["fetching", "downloading"].includes(r.state))) return;
          const next = records.filter(r => r.state === "waiting").sort((a,b) => a.createdAt - b.createdAt)[0];
          if (!next) return;
          await mutate(s => { s.records[next.attempt].state = "fetching"; s.records[next.attempt].startedAt = Date.now(); });
          try {
            const url = `${next.endpointBase}/api/tools/video-review/jobs/${encodeURIComponent(next.job_id)}/report?idx=${next.idx}`;
            const payload = await transport.prepare(next.attempt, url);
            if (!payload?.url?.startsWith("blob:") || !(payload.size > 0)) throw new Error("报告传输失败，未保存文件");
            const downloadId = await downloads.download({ url: payload.url, filename: next.filename, saveAs: next.saveAs, conflictAction: "uniquify" });
            await mutate(s => { Object.assign(s.records[next.attempt], { downloadId, state: "downloading" }); });
            const updated = await refresh({ ...next, downloadId });
            if (ACTIVE.includes(updated.state)) return;
          } catch (e) {
            // Do not retry a download whose browser acceptance is uncertain.
            await mutate(s => { Object.assign(s.records[next.attempt], { state: /cancel/i.test(e.message) ? "cancelled" : "failed", error: e.message || "报告下载失败" }); });
            await release(next);
          }
        }
      })().finally(() => {
        pumping = null;
        if (pumpRequested) {
          pumpRequested = false;
          void pump().catch(console.warn);
        }
      });
      return pumping;
    }
    async function enqueue(input, options = {}) {
      const item = descriptor(input), config = await settings();
      if (options.automatic && !config.auto) return null;
      const record = await mutate(state => {
        const same = Object.values(state.records).filter(r => r.key === item.key).sort((a,b) => b.createdAt - a.createdAt);
        // Auto attempts persist even after cancellation/deletion; manual retry remains available.
        if (options.automatic && same.some(r => r.automatic || r.autoRequested || r.completedAt || r.state === "complete")) return null;
        const active = same.find(r => ACTIVE.includes(r.state));
        if (active) { if (options.automatic) active.autoRequested = true; return { ...active }; }
        const attempt = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
        state.clock = Math.max(Date.now(), (state.clock || 0) + 1);
        const r = { ...item, attempt, createdAt: state.clock, filename: filename(item, config), saveAs: options.automatic ? false : (options.saveAs ?? config.saveAs), automatic: !!options.automatic, state: "waiting" };
        state.records[attempt] = r; return { ...r };
      });
      if (record) void pump().catch(console.warn);
      return record;
    }
    function reconcile() {
      if (reconciling) return reconciling;
      reconciling = (async () => {
        await writes;
        const records = Object.values((await read()).records);
        for (const r of records) {
          if (r.downloadId && ACTIVE.includes(r.state)) await refresh(r);
          else if (r.state === "fetching" && !pumping && Date.now() - r.startedAt > 120000) {
            await mutate(s => { s.records[r.attempt].state = "failed"; s.records[r.attempt].error = "后台中断，无法确认下载是否已启动；请检查 Chrome 下载列表后手动重试"; });
            await release(r);
          } else if (!ACTIVE.includes(r.state)) await release(r);
        }
        await pump();
      })().finally(() => { reconciling = null; });
      return reconciling;
    }
    return {
      read, settings, enqueue, pump, reconcile,
      async saveSettings(values) {
        const previous = await settings();
        const clean = { subdir: subdir(values.subdir), saveAs: !!values.saveAs, auto: !!values.auto, autoSince: values.auto ? (previous.auto ? previous.autoSince || Date.now() : Date.now()) : 0 };
        await storage.set({ [SETTINGS]: clean }); return clean;
      },
      async status(attempt) {
        await writes;
        const r = (await read()).records[attempt];
        if (!r) throw new Error("报告下载记录不存在，请重新下载");
        const current = await refresh(r);
        if (ACTIVE.includes(current.state) && Date.now() - lastStatusReconcile >= 2500) {
          // If Edge/Chrome missed a downloads.onChanged event, polling the
          // visible report queue re-checks browser downloads and unblocks the
          // next report. This never reissues a paid review request.
          lastStatusReconcile = Date.now();
          await reconcile();
          const updated = (await read()).records[attempt];
          return updated.downloadId ? refresh(updated) : updated;
        }
        return current;
      },
      async changed(delta) {
        const r = Object.values((await read()).records).find(r => r.downloadId === delta.id);
        if (!r) return;
        await refresh(r);
        await pump();
      },
      async show(input) {
        const d = descriptor(input);
        const records = Object.values((await read()).records).filter(r => r.key === d.key && r.downloadId).sort((a,b) => b.createdAt - a.createdAt);
        if (!records.length) throw new Error("请先下载报告");
        const r = await refresh(records[0]);
        if (r.state === "missing") throw new Error(r.error);
        if (r.state !== "complete") throw new Error("报告尚未成功保存，请先完成下载或重新下载");
        downloads.show(r.downloadId);
        return { state: r.state, localFilename: r.localFilename, note: "已请求 Chrome 定位文件；若文件已移动或未显示，请重新下载" };
      },
      async autoJob(job, detail) {
        if (!(await settings()).auto || !["success", "partial", "failed"].includes(detail.status)) return;
        for (let idx = 0; idx < (detail.report_paths?.length || 0); idx++) await enqueue({ base: job.base, job_id: job.job_id, idx }, { automatic: true });
      },
    };
  }
  root.ReportDownloads = { KEY, SETTINGS, DEFAULTS, service, subdir, descriptor, filename, createManager };
  if (typeof module !== "undefined") module.exports = root.ReportDownloads;
})(globalThis);
