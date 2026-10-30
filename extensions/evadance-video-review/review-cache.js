/* Shared by the MV3 worker, panel and Node tests. No credentials are persisted. */
(function (root) {
  "use strict";
  const KEY = "evr_review_cache_v1";
  const SETTINGS = "evr_review_skip_v1";
  const VERSION = 1;
  function serviceKey(base) {
    const u = new URL(base);
    if (!/^https?:$/.test(u.protocol) || u.username || u.password) throw new Error("无效 EVA 地址");
    return u.origin + u.pathname.replace(/\/+$/, "");
  }
  // Ordinary URL compatibility: strip playback fragments, retain signing/query parameters.
  function identity(url) {
    const value = String(url || "").trim();
    try {
      const u = new URL(value);
      u.hash='';return /^https?:$/.test(u.protocol) && !u.username && !u.password ? u.href : null;
    } catch { return null; }
  }
  function withoutFragment(url) { try {const u=new URL(url);u.hash='';return u.href;} catch{return String(url || '');} }
  function nameKeys(url) {return [...new Set([String(url || '').trim(),withoutFragment(url)])];}
  function rememberName(map,url,name) {for(const k of nameKeys(url)) if(k && name) map.set(k,name);}
  function lookupName(map,url) {for(const k of nameKeys(url)) if(map.has(k)) return map.get(k);return '';}
  function unique(urls) {
    return [...new Set((urls || []).map(identity).filter(Boolean))];
  }
  function safeName(name) {
    return String(name || "").trim().replace(/[^\p{L}\p{N}_.\-]+/gu, "_").slice(0, 180).replace(/^[._]+|[._]+$/g, "") || "video";
  }
  function basename(url) {
    try { return decodeURIComponent(new URL(url).pathname.split("/").pop() || ""); }
    catch { return ""; }
  }
  function aliases(entry) {
    const values = entry.uploadName ? [entry.uploadName] : [entry.reportName, basename(entry.url)];
    const out = new Set();
    for (const value of values.filter(Boolean)) {
      out.add(value);
      const safe = safeName(value);
      out.add(safe);
      if (!/\.(mp4|mov|mkv|avi|m4v|flv|wmv|ts|webm)$/i.test(safe)) out.add((safe + ".mp4").slice(0, 180));
    }
    return out;
  }
  function completionKey(entry, version=entry.review_version) {
    if (!/^vr2:[a-f0-9]{64}$/.test(version || '')) return null;
    if (entry.platform === 'xmp') {
      if (!['xmp_api','sync_cache'].includes(entry.metadata_source) || !entry.metadata_scope || !entry.local_id || !entry.md5_file_id) return null;
      return JSON.stringify(['xmp',entry.metadata_scope,String(entry.local_id),entry.md5_file_id,version]);
    }
    const url=identity(entry.url); return url ? JSON.stringify(['url',url,version]) : null;
  }
  function completedEntries(job, detail, previews) {
    if (!["success","partial"].includes(detail.status) || !job.entries.length) return [];
    const rows = [];
    for (const p of previews) {
      if (!p || p.ok !== true || p.truncated || !Array.isArray(p.headers) || !Array.isArray(p.rows)) return [];
      if (p.headers.length === 2 && p.headers[0] === "项目" && p.headers[1] === "数值") continue;
      const name = p.headers.indexOf("文件名"), verdict = p.headers.indexOf("总体判定");
      const error = p.headers.findIndex(h => ["备注/错误", "错误", "备注"].includes(h));
      const status=p.headers.indexOf('审核状态'),version=p.headers.indexOf('审核版本');
      if (name < 0 || verdict < 0 || error < 0 || status < 0 || version < 0) return [];
      const asset=p.headers.indexOf("素材键"),local=p.headers.indexOf("Local ID"),original=p.headers.indexOf("原始文件名");
      const source=p.headers.indexOf("元数据来源"),identityStatus=p.headers.indexOf("身份核验");
      for (const row of p.rows) rows.push({ status:String(row[status] || ""),version:String(row[version] || ""),asset:asset<0 ? "" : String(row[asset] || ""),local:local<0 ? "" : String(row[local] || ""),original:original<0 ? "" : String(row[original] || ""), name: String(row[name] || "").trim(), verdict: String(row[verdict] || "").trim(), error: String(row[error] || "").trim(), source:source<0 ? "" : String(row[source] || ""), identityStatus:identityStatus<0 ? "" : String(row[identityStatus] || "") });
    }
    // Missing rows, extra rows and unknown local inputs make URL attribution unsafe.
    if (Number(detail.video_count) !== job.entries.length || rows.length !== job.entries.length) return [];
    const candidateNames = job.entries.map(aliases);
    const assigned = new Map();
    for (const row of rows) {
      const candidates = job.entries.map((entry,i) => {
        if (entry.platform==='xmp') return entry.asset_key && row.asset===entry.asset_key && row.local===String(entry.local_id) && row.original===entry.original_filename ? i : -1;
        // Central-index Local ID is an UNVERIFIED label. Its strict,
        // unique URL+filename matching may still support local-only
        // deduplication, never enterprise-scoped XMP identity.
        const labelIsCandidate = Boolean(row.local) &&
          row.source === 'central_catalog' &&
          row.identityStatus === 'candidate_unverified' &&
          row.asset.startsWith('url:') &&
          candidateNames[i].has(row.original);
        return candidateNames[i].has(row.name) && (!row.local || labelIsCandidate) ? i : -1;
      }).filter(i => i >= 0);
      if (candidates.length !== 1) continue;
      const index = candidates[0];
      const list = assigned.get(index) || [];
      list.push(row); assigned.set(index, list);
    }
    return job.entries.filter((entry, index) => {
      const matches = assigned.get(index) || [];
      return matches.length === 1 && matches[0].status === "已完成" && /^vr2:[a-f0-9]{64}$/.test(entry.review_version || "") && matches[0].version === entry.review_version && !matches[0].error && ["OK", "正常", "异常"].includes(matches[0].verdict);
    });
  }
  function createStore(storage) {
    let chain = Promise.resolve();
    const read = async () => {
      const result = await storage.get({ [KEY]: { version: VERSION, services: {} } });
      const state = result[KEY];
      if (!state || state.version !== VERSION || !state.services || typeof state.services !== "object") throw new Error("已质检记录格式无法读取，暂不跳过");
      return state;
    };
    function mutate(fn) {
      const task = chain.then(async () => {
        const state = await read();
        const value = fn(state);
        await storage.set({ [KEY]: state });
        return value;
      });
      chain = task.catch(() => {}); return task;
    }
    function scope(state, base) {
      const key = serviceKey(base);
      return state.services[key] ||= { completed: {}, jobs: {} };
    }
    return {
      read,
      async filter(base, urls, enabled = true, entries = [], reviewVersion = null) {
        await chain;
        const state = await read(), all = unique(urls), s=scope(state,base), records=s.completed;
        const candidates = u => {
          const matching=entries.filter(e=>identity(e.url)===u);
          return (matching.length ? matching : [{url:u}]).map(e=>({...e,review_version:reviewVersion || e.review_version}));
        };
        const known = new Set(all.filter(u=>candidates(u).every(e=>{
          const key=completionKey(e), r=key && records[key];
          return r?.status==='completed' && r.evidence_version===2 &&
            (e.platform!=='xmp' || (r.original_filename===e.original_filename && r.md5_file_id===e.md5_file_id && r.asset_key===e.asset_key));
        })));
        const pending=new Set(all.filter(u=>candidates(u).some(e=>Object.values(s.jobs).some(j=>j.state==='pending' && !j.cancelRequested && j.entries.some(old=>
          old.review_version===e.review_version && (completionKey(e) ? completionKey(old)===completionKey(e) : identity(old.url)===u))))));
        const unconfirmed=Object.values(records).filter(r=>r.evidence_version!==2).length;
        return {total:all.length,known:known.size,skipped:enabled?known.size:0,pending:pending.size,unconfirmed,
          urls:enabled ? all.filter(u=>!known.has(u)) : all};
      },
      register(base, jobId, entries, pageHost = "") {
        return mutate(state => {
          const s = scope(state, base);
          const old = s.jobs[jobId];
          if (old) return old;
          const clean = (entries || []).filter(e => identity(e.url)).map(e => ({ url: identity(e.url), name: String(e.name || ""), reportName: String(e.reportName || ""), uploadName: String(e.uploadName || ""), platform:e.platform, asset_key:e.asset_key,local_id:e.local_id,md5_file_id:e.md5_file_id,metadata_scope:e.metadata_scope,original_filename:e.original_filename,review_version:e.review_version,metadata_source:e.metadata_source,identity_status:e.identity_status }));
          return s.jobs[jobId] = { job_id: jobId, base: serviceKey(base), entries: clean, pageHost, state: "pending", createdAt: Date.now(), attempts: 0, nextCheck: 0 };
        });
      },
      finish(base, jobId, entries, detail) {
        return mutate(state => {
          const s = scope(state, base), job = s.jobs[jobId];
          if (!job || job.state !== "pending") return 0;
          if (job.cancelRequested) entries = [];
          for (const entry of entries) {
            const key=completionKey(entry); if(!key) continue;
            s.completed[key] = {...entry, evidence_version:2, version:VERSION,
              service:serviceKey(base),job_id:jobId,completedAt:detail.finished_at || new Date().toISOString(),status:'completed'};
          }
          job.state = detail.status === 'success' ? 'confirmed' : detail.status === 'partial' ? 'partial' : 'failed';
          job.completedCount = entries.length; job.finishedAt = Date.now();
          // Preserve the submitted identity snapshot and existing records for traceability.
          return entries.length;
        });
      },
      cancel(base, jobId) {
        return mutate(state => { const job = scope(state, base).jobs[jobId]; if (job) job.cancelRequested = true; });
      },
      defer(base, jobId, error = "") {
        return mutate(state => {
          const job = scope(state, base).jobs[jobId];
          if (!job || job.state !== "pending") return;
          job.attempts += 1; job.lastError = error; job.nextCheck = Date.now() + (error ? Math.min(3600000, 60000 * 2 ** Math.min(job.attempts, 6)) : 30000);
          if (Date.now() - job.createdAt > 7 * 86400000) job.state = "unconfirmed";
        });
      },
      resume(base) {
        return mutate(state => {
          for (const j of Object.values(scope(state, base).jobs)) {
            if (j.state === "unconfirmed") { j.state = "pending"; j.createdAt = Date.now(); }
            if (j.state === "pending") j.nextCheck = 0;
          }
        });
      },
      // Repair evidence indexing after upgrading from a panel that could not
      // match central-catalog labels. Re-read existing reports once, without
      // submitting another model job or clearing previously verified history.
      reopenZeroEvidence(base) {
        return mutate(state => {
          const jobs = Object.values(scope(state, base).jobs);
          let reopened = 0;
          for (const job of jobs) {
            if (!['confirmed', 'partial'].includes(job.state) ||
                job.completedCount !== 0 || job.evidenceRecheckAttempted ||
                !job.entries?.length || Date.now() - job.createdAt > 7 * 86400000) continue;
            job.state = 'pending';
            job.nextCheck = 0;
            job.evidenceRecheckAttempted = true;
            reopened++;
          }
          return reopened;
        });
      },
      clear(base) { return mutate(state => { scope(state, base).completed = {}; }); },
    };
  }
  function createTracker(store, request, onFinished = async () => {}) {
    let running = null;
    return function tick() {
      if (running) return running;
      running = (async () => {
        const state = await store.read();
        const jobs = Object.values(state.services).flatMap(s => Object.values(s.jobs)).filter(j => j.state === "pending" && j.nextCheck <= Date.now()).sort((a,b) => a.nextCheck - b.nextCheck).slice(0, 6);
        for (const job of jobs) {
          try {
            const detail = await request(job.base, `/jobs/${encodeURIComponent(job.job_id)}`);
            if (["failed", "cancelled", "canceled", "stopped", "timeout"].includes(detail.status)) {
              await store.finish(job.base, job.job_id, [], detail); continue;
            }
            if (!["success","partial"].includes(detail.status)) { await store.defer(job.base, job.job_id); continue; }
            if (!detail.report_paths?.length) throw new Error("报告尚未可读取，暂不记录已质检");
            const previews = [];
            for (let idx = 0; idx < detail.report_paths.length; idx++) {
              const first = await request(job.base, `/jobs/${encodeURIComponent(job.job_id)}/report/preview?idx=${idx}&sheet=0&limit=1000`);
              previews.push(first);
              for (let sheet = 1; sheet < (first.sheet_names?.length || 1); sheet++) previews.push(await request(job.base, `/jobs/${encodeURIComponent(job.job_id)}/report/preview?idx=${idx}&sheet=${sheet}&limit=1000`));
            }
            const completed = completedEntries(job, detail, previews);
            await store.finish(job.base, job.job_id, completed, detail);
            await onFinished(job, detail, completed.length);
          } catch (e) { await store.defer(job.base, job.job_id, String(e.message || e)); }
        }
      })().finally(() => { running = null; });
      return running;
    };
  }
  const api = { KEY, SETTINGS, VERSION, serviceKey, identity, withoutFragment, nameKeys, rememberName, lookupName, unique, aliases, completionKey, completedEntries, createStore, createTracker };
  root.ReviewCache = api;
  if (typeof module !== "undefined") module.exports = api;
})(globalThis);
