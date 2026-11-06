import { useEffect, useState } from 'react';
import { xmpCreativeApi, type XmpCatalogFolder } from '../../api/xmpCreative';

const today = () => new Date().toISOString().slice(0, 10);

export default function XmpManualSyncPage() {
  const [startDate, setStartDate] = useState(today);
  const [endDate, setEndDate] = useState(today);
  const [folderQuery, setFolderQuery] = useState('');
  const [folders, setFolders] = useState<XmpCatalogFolder[]>([]);
  const [folderId, setFolderId] = useState('');
  const [jobId, setJobId] = useState('');
  const [jobState, setJobState] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  async function searchFolders() {
    try {
      const res = await xmpCreativeApi.catalogFolders(folderQuery);
      setFolders(res.items);
    } catch (e) { setMessage(e instanceof Error ? e.message : '目录获取失败'); }
  }

  async function sync() {
    if (!window.confirm('提交到 Mac mini 中央同步队列？同事电脑不会直接抓取 XMP 数据。')) return;
    setBusy(true); setMessage('');
    try {
      const res = await xmpCreativeApi.crawl({
        start_date: startDate, end_date: endDate,
        folder_type: 2, folder_ids: folderId ? [Number(folderId)] : undefined,
      });
      if (!res.job_id) throw new Error('未获得有效同步任务编号');
      setJobId(res.job_id); setJobState(res.status || 'queued');
      setMessage(res.deduplicated ? '相同范围已有中央同步任务，已关联原任务。' : '已提交中央任务，Mac mini 将在空闲时自动执行。');
    } catch (e) { setMessage(e instanceof Error ? e.message : '同步发起失败'); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    if (!jobId || ['done', 'error', 'failed', 'cancelled'].includes(jobState)) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void xmpCreativeApi.job(jobId).then(r => {
        if (!cancelled) {
          setJobState(r.status || 'running');
          if (r.status === 'error' || r.status === 'failed') setMessage(r.error_summary || '任务失败，请查看后台任务日志');
          if (r.status === 'done')
            setMessage('XMP 抓取任务结束。请切换到「中央素材查询」核实记录是否已经入库。');
        }
      }).catch(e => { if (!cancelled) setMessage(e instanceof Error ? e.message : '任务状态获取失败'); });
    }, 6000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [jobId, jobState]);

  return (
    <section className="xmp-central">
      <div className="xmp-central-intro">
        <h2>手动补同步最新素材</h2>
        <p>只有发现刚上传的视频尚未进入中央索引时才需要补同步；普通查询无需调用 XMP API。</p>
      </div>
      <div className="xmp-central-form">
        <label>创建开始日期<input type="date" value={startDate} onChange={e => setStartDate(e.target.value)} /></label>
        <label>创建结束日期<input type="date" value={endDate} onChange={e => setEndDate(e.target.value)} /></label>
        <label>搜索目标文件夹<div className="xmp-central-inline">
          <input value={folderQuery} onChange={e => setFolderQuery(e.target.value)} placeholder="按文件夹名或编号搜索" />
          <button type="button" className="xmp-central-secondary" onClick={() => void searchFolders()}>查找</button>
        </div></label>
        <label>指定文件夹（可选）<select value={folderId} onChange={e => setFolderId(e.target.value)}>
          <option value="">不限制文件夹，按所选日期同步</option>
          {folders.map(f => <option key={f.folder_id} value={String(f.folder_id)}>{f.folder_name || f.folder_id}</option>)}
        </select></label>
        <div className="xmp-central-actions">
          <button type="button" disabled={busy || !startDate || !endDate} onClick={() => void sync()}>
            {busy ? '正在提交…' : '从 XMP 补同步到中央素材库'}
          </button>
        </div>
      </div>
      {message ? <p className="xmp-central-message" role="status">{message}</p> : null}
      {jobId ? <p className="xmp-central-note">同步任务：{jobId} · 状态：{jobState || '查询中'}。此处不把“抓取成功”误认为“全部入库成功”，最终以中央查询结果为准。</p> : null}
      <p className="xmp-central-note">Mac mini 每天 07:00 仍自动同步；手动补同步走同一 XMP Open API，经中央服务执行而非在同事电脑独立抓取。</p>
    </section>
  );
}
