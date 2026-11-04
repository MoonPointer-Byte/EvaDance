import { useEffect, useState } from 'react';
import { xmpCreativeApi, type XmpCatalogItem, type XmpCatalogFolder } from '../../api/xmpCreative';
import ReportOutputFolderSetting from '../../components/ReportOutputFolderSetting';

function isoDaysAgo(days: number) {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
}
const initial = () => ({ start_date: isoDaysAgo(6), end_date: isoDaysAgo(0), folder_id: '', folder_query: '', designer: '', tag: '', query: '' });
type Criteria = ReturnType<typeof initial>;

export default function XmpCentralCatalogPage() {
  const [criteria, setCriteria] = useState<Criteria>(initial);
  const [folders, setFolders] = useState<XmpCatalogFolder[]>([]);
  const [folderStatus, setFolderStatus] = useState('');
  const [rows, setRows] = useState<XmpCatalogItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [lastQueried, setLastQueried] = useState<Criteria | null>(null);
  const [lastSync, setLastSync] = useState('');
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(0);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [importStatus, setImportStatus] = useState('');
  const [liveStatuses, setLiveStatuses] = useState<Record<string, string>>({});
  const [liveChecking, setLiveChecking] = useState(false);
  const [error, setError] = useState('');
  const [folderError, setFolderError] = useState('');

  const params = (c: Criteria = criteria, p = page) => ({
    start_date: c.start_date, end_date: c.end_date,
    folder_id: c.folder_id ? Number(c.folder_id) : undefined,
    folder_query: c.folder_id ? '' : c.folder_query.trim(),
    designer: c.designer.trim(), tag: c.tag.trim(), query: c.query.trim(),
    page: p, page_size: 50,
  });

  async function load(c: Criteria = criteria, p = 1) {
    setLoading(true); setError(''); setLiveStatuses({});
    try {
      const result = await xmpCreativeApi.catalogItems(params(c, p));
      setRows(result.items); setTotal(result.total); setPage(p); setPages(result.pages);
      setLastQueried({ ...c });
    } catch (e) {
      setError(e instanceof Error ? e.message : '中央素材查询失败');
      setRows([]); setTotal(null); setLastQueried(null);
    } finally { setLoading(false); }
  }

  async function checkCurrentPageLive() {
    const ids = Array.from(new Set(rows.map(r => r.local_id).filter(Boolean)));
    if (!ids.length) return;
    setLiveChecking(true); setError('');
    try {
      const result = await xmpCreativeApi.catalogCheckLive(ids);
      setLiveStatuses(Object.fromEntries(result.items.map(it => [it.local_id, it.status])));
    } catch (e) {
      setError('官方实时核对失败：' + (e instanceof Error ? e.message : '未知错误') +
        '。请切换至 Mac mini 中央 EVA；无法核实的素材不得按官方有效素材直接提交审核。');
      setLiveStatuses({});
    } finally { setLiveChecking(false); }
  }

  async function refreshFolders(keyword = '') {
    setFolderError('');
    try {
      const data = await xmpCreativeApi.catalogFolders(keyword);
      setFolders(data.items);
      if (keyword.trim()) {
        setFolderStatus(data.items.length
          ? '找到 ' + data.items.length + ' 个匹配目录；下方素材已按“' + keyword.trim() + '”筛选，也可从右侧选一个目录精确筛选。'
          : '没有匹配的文件夹。请检查关键词或选择全部文件夹。');
      } else { setFolderStatus(''); }
    } catch (e) {
      setFolderError(e instanceof Error ? e.message : '文件夹列表不可用');
      setFolderStatus('');
    }
  }

  useEffect(() => {
    void xmpCreativeApi.catalogStats().then(r => setLastSync(r.last_snapshot_at || '暂无同步记录')).catch(() => {});
    void refreshFolders();
  }, []);

  function update(field: keyof Criteria, value: string) {
    setCriteria(old => ({ ...old, [field]: value }));
  }

  function changeFolderKeyword(value: string) {
    // Typing a new keyword cancels any previous exact folder selection.
    setCriteria(old => ({ ...old, folder_query: value, folder_id: '' }));
    setFolderStatus('');
  }

  async function findAndQuery() {
    // The "查找" button applies the keyword to the actual catalog query.
    await Promise.all([refreshFolders(criteria.folder_query), load(criteria, 1)]);
  }

  function chooseFolder(value: string) {
    // Choosing a folder is an exact-ID filter; do not combine it with the keyword.
    setCriteria(old => ({ ...old, folder_id: value, folder_query: '' }));
    setFolderStatus(value ? '已选定具体文件夹；点击查询将按 folder_id 精确筛选。' : '');
  }

  function importCsvToPlugin(csv: string): Promise<{ added: number; duplicates: number; invalid: number; total: number }> {
    return new Promise((resolve, reject) => {
      if (csv.length > 3 * 1024 * 1024) return reject(new Error('CSV 超过插件单批3MB限制，文件已经下载，请缩小查询范围'));
      const requestId = crypto.randomUUID();
      const timer = window.setTimeout(() => {
        window.removeEventListener('message', onReply);
        reject(new Error('未收到新版审核插件确认。CSV 已下载，请检查 Chrome 插件是否安装、启用并刷新当前 EVA 页面'));
      }, 8000);
      function onReply(event: MessageEvent) {
        if (event.source !== window || event.origin !== window.location.origin ||
            event.data?.type !== 'EVR_CATALOG_IMPORT_RESULT' || event.data?.requestId !== requestId) return;
        window.clearTimeout(timer);
        window.removeEventListener('message', onReply);
        if (event.data.ok && event.data.result?.saved) resolve(event.data.result);
        else reject(new Error(String(event.data?.error || '插件导入失败')));
      }
      window.addEventListener('message', onReply);
      window.postMessage({ type: 'EVR_CATALOG_IMPORT', requestId, csv }, window.location.origin);
    });
  }

  const canExport = Boolean(lastQueried && total !== null && total > 0 &&
    JSON.stringify(params(criteria, 1)) === JSON.stringify(params(lastQueried, 1)));

  async function exportCsv(importPlugin = false) {
    if (!canExport || !lastQueried) {
      setError('筛选条件已变更，请先点击查询，确保导出和加入插件的是当前显示的同一批素材');
      return;
    }
    setExporting(true); setError(''); setImportStatus('');
    try {
      const csv = await xmpCreativeApi.catalogExport(params(lastQueried, 1));
      if (importPlugin) {
        try {
          const result = await importCsvToPlugin(csv);
          setImportStatus('CSV 已下载；插件新增 ' + result.added + ' 条，重复跳过 ' +
            result.duplicates + ' 条，无效或冲突 ' + result.invalid +
            ' 条。切换到 XMP 页面打开插件即可查看，不会自动开始审核。');
        } catch (e) {
          setImportStatus('CSV 已下载，但未能自动加入插件：' +
            (e instanceof Error ? e.message : '未知错误') + '。可继续手动导入文件。');
        }
      } else setImportStatus('CSV 已下载，不影响审核插件中的待审核列表。');
    } catch (e) { setError(e instanceof Error ? e.message : 'CSV 导出失败'); }
    finally { setExporting(false); }
  }

  return (
    <section className="xmp-central">
      <div className="xmp-central-intro">
        <h2>查询已同步的公司素材</h2>
        <p>直接读取公司中央 MySQL 索引，不会重新调用 XMP 官方 API。最新同步：{lastSync || '正在读取…'}</p>
      </div>
      <form className="xmp-central-form" onSubmit={e => { e.preventDefault(); void load(criteria, 1); }}>
        <label>创建开始日期<input type="date" value={criteria.start_date} onChange={e => update('start_date', e.target.value)} required /></label>
        <label>创建结束日期<input type="date" value={criteria.end_date} onChange={e => update('end_date', e.target.value)} required /></label>
        <label>文件夹关键词（参与素材查询）<div className="xmp-central-inline">
          <input value={criteria.folder_query} placeholder="例如：切片、原片或 folder_id" onChange={e => changeFolderKeyword(e.target.value)} />
          <button type="button" className="xmp-central-secondary xmp-folder-find" onClick={() => void findAndQuery()} disabled={loading}>查找</button>
        </div></label>
        <label>选择具体文件夹（可选）<select value={criteria.folder_id} onChange={e => chooseFolder(e.target.value)}>
          <option value="">全部已同步文件夹</option>
          {criteria.folder_id && !folders.some(f => String(f.folder_id) === criteria.folder_id)
            ? <option value={criteria.folder_id}>{criteria.folder_id}（当前选中）</option> : null}
          {folders.map(f => <option key={f.folder_id} value={String(f.folder_id)}>{f.folder_name || f.folder_id}（{f.material_count} 条）</option>)}
        </select></label>
        <label>设计师<input value={criteria.designer} placeholder="姓名关键词" onChange={e => update('designer', e.target.value)} /></label>
        <label>标签<input value={criteria.tag} placeholder="标签关键词" onChange={e => update('tag', e.target.value)} /></label>
        <label className="xmp-central-wide">素材名称 / Local ID<input value={criteria.query} placeholder="输入素材名称关键词或完整 Local ID" onChange={e => update('query', e.target.value)} /></label>
        <div className="xmp-central-toolbar">
          <div className="xmp-central-actions">
            <button type="submit" disabled={loading}>{loading ? '查询中…' : '查询已同步素材'}</button>
            <button type="button" className="xmp-central-secondary" onClick={() => { const next = initial(); setCriteria(next); setFolderStatus(''); void refreshFolders(); void load(next, 1); }}>重置条件</button>
            <button type="button" className="xmp-central-secondary" disabled={exporting || !canExport} onClick={() => void exportCsv()}>{exporting ? '导出中…' : '导出 CSV'}</button>
            <button type="button" className="xmp-central-secondary" disabled={liveChecking || loading || !rows.length} onClick={() => void checkCurrentPageLive()}>{liveChecking ? '官方核对中…' : '核对本页 XMP 实时状态'}</button>
            <button type="button" className="xmp-central-secondary" disabled={exporting || !canExport} onClick={() => void exportCsv(true)}>{exporting ? '正在导出…' : '导出并加入审核插件'}</button>
          </div>
          <ReportOutputFolderSetting />
        </div>
      </form>
      {folderStatus ? <p className="xmp-central-folder-hint" role="status">{folderStatus}</p> : null}
      {folderError ? <p className="xmp-central-message" role="alert">{folderError}</p> : null}
      {error ? <p className="xmp-central-message" role="alert">{error}</p> : null}
      {importStatus ? <p className="xmp-central-folder-hint" role="status">{importStatus}</p> : null}
      <div className="xmp-central-result-head">
        <strong>{total === null ? '选择条件后点击查询' : '共找到 ' + total.toLocaleString('zh-CN') + ' 条视频素材'}</strong>
        {total !== null ? <span>第 {page} / {Math.max(1, pages)} 页 · 每页 50 条</span> : null}
      </div>
      <div className="xmp-central-table-wrap">
        <table className="xmp-central-table">
          <thead><tr><th>Local ID</th><th>素材名称</th><th>文件夹</th><th>设计师</th><th>标签</th><th>创建日期</th><th>索引快照时间</th><th>官方当前状态</th><th>视频链接</th></tr></thead>
          <tbody>
            {rows.map(it => <tr key={it.material_key}>
              <td>{it.local_id}</td><td title={it.name}>{it.name}</td>
              <td title={it.folder_name}>{it.folder_name || it.folder_id || '—'}</td>
              <td>{it.designer || '—'}</td><td>{it.tags || '—'}</td>
              <td>{it.created_time || '—'}</td>
              <td title="这是数据库索引的上次快照时间，不是XMP当前存在性证明">{it.snapshot_at || '—'}</td>
              <td title="必须点击核对本页，才会调用 XMP 官方 API">{{
                active: '官方仍存在', missing_or_forbidden: '已删除/无权限/找不到',
                unavailable: 'XMP 接口不可核实', incomplete: '元数据不完整',
              }[liveStatuses[it.local_id]] || '未复核'}</td>
              <td>{/^https:\/\//i.test(it.video_url || '') ? <a href={it.video_url} target="_blank" rel="noopener noreferrer">查看视频</a> : <span>暂无有效直链</span>}</td>
            </tr>)}
            {!rows.length ? <tr><td colSpan={9} className="xmp-central-empty">{loading ? '正在查询中央素材索引…' : '暂无查询结果。刚上传的素材请先确认条件，再使用「手动补同步」。'}</td></tr> : null}
          </tbody>
        </table>
      </div>
      {pages > 1 ? <div className="xmp-central-paging">
        <button type="button" disabled={loading || page <= 1} onClick={() => void load(criteria, page - 1)}>上一页</button>
        <span>{page} / {pages}</span>
        <button type="button" disabled={loading || page >= pages} onClick={() => void load(criteria, page + 1)}>下一页</button>
      </div> : null}
      <p className="xmp-central-note">重要：这里是历史中央索引，显示的创建日期与文件名中的旧日期不是同一概念；XMP 删除的记录可能尚未从索引标记删除。索引时间不代表官方实时核验。导入插件的候选素材必须在中央授权 XMP 主机上通过官方 API 实时核对名称、链接和删除状态才可付费审核；审核前若显示无法复核或已删除，禁止跳过校验重试付费。普通直链可以直接在 EVA 视频审核网页提交，但不代表具备 XMP 官方素材身份。</p>
    </section>
  );
}
