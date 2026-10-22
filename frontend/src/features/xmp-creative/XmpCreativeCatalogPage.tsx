import { useEffect, useState } from 'react';
import { useAuth } from '../../auth/AuthContext';
import { xmpCreativeApi, type XmpCreativeItem } from '../../api/xmpCreative';
import './xmp-creative.css';

function dateOffset(days: number) {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const PAGE_SIZE = 100;

export default function XmpCreativeCatalogPage() {
  const { user } = useAuth();
  const isManager = Boolean(user?.is_admin);
  const [start, setStart] = useState(() => dateOffset(6));
  const [end, setEnd] = useState(() => dateOffset(0));
  const [folderId, setFolderId] = useState('');
  const [folderKeyword, setFolderKeyword] = useState('');
  const [foldersTruncated, setFoldersTruncated] = useState(false);
  const [folders, setFolders] = useState<Array<{ folder_id: number | string; folder_name: string; material_count?: number }>>([]);
  const [name, setName] = useState('');
  const [items, setItems] = useState<XmpCreativeItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [lastSnapshot, setLastSnapshot] = useState('');
  const [requested, setRequested] = useState<{ start: string; end: string; folder_id?: number; query: string } | null>(null);

  async function reloadFolders(keyword = '') {
    try {
      const r = await xmpCreativeApi.catalogFolders(keyword);
      setFolders(r.items || []);
      setFoldersTruncated(Boolean(r.truncated));
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取文件夹列表失败');
    }
  }

  useEffect(() => {
    void reloadFolders();
    void xmpCreativeApi.catalogStats()
      .then((r) => setLastSnapshot(String(r.last_snapshot_at || '')))
      .catch(() => undefined);
  }, []);

  async function search(nextPage = 1, retained?: typeof requested) {
    const filter = retained || {
      start,
      end,
      folder_id: folderId ? Number(folderId) : undefined,
      query: name.trim(),
    };
    if (filter.start > filter.end) {
      setError('开始日期不能晚于结束日期');
      return;
    }
    setSearching(true);
    setError('');
    setNotice('');
    try {
      const result = await xmpCreativeApi.catalogItems({
        start_date: filter.start,
        end_date: filter.end,
        folder_id: filter.folder_id,
        query: filter.query,
        page: nextPage,
        page_size: PAGE_SIZE,
      });
      setRequested(filter);
      setItems(result.items || []);
      setTotal(result.total);
      setPage(nextPage);
      setNotice(`已从中央同步库查询到 ${result.total} 条视频记录，没有重新调用 XMP 官方 API。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '查询失败');
      setItems([]);
      setTotal(null);
    } finally {
      setSearching(false);
    }
  }

  function exportUrl() {
    if (!requested) return '';
    const params = new URLSearchParams({
      start_date: requested.start,
      end_date: requested.end,
      query: requested.query,
    });
    if (requested.folder_id != null) params.set('folder_id', String(requested.folder_id));
    return `/api/tools/xmp-creative/catalog/export.csv?${params.toString()}`;
  }

  return (
    <div className="ms-page xc-page">
      <div className="ms-head">
        <h1 className="ms-title">XMP 创意视频</h1>
        {isManager && <a href="/tools/xmp-creative/sync" className="ap-settings-link">管理员同步管理</a>}
      </div>
      <p className="ms-hint">
        从公司中央已同步素材库查询。普通同事可按日期和文件夹查询公司所有已同步视频，
        不需要 XMP API 密钥，也不会发起新的全库同步。
        {lastSnapshot && <> 最近入库快照时间：<strong>{lastSnapshot}</strong>。</>}
      </p>
      {error && <div className="ms-banner ms-banner--err">{error}</div>}
      {notice && <div className="ms-banner ms-banner--ok">{notice}</div>}
      <section className="ms-card">
        <div className="xc-sync-grid">
          <label className="xc-field">
            <span>创建开始日期</span>
            <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="xc-field">
            <span>创建结束日期</span>
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label className="xc-field">
            <span>查找文件夹</span>
            <input value={folderKeyword} onChange={(e) => setFolderKeyword(e.target.value)}
              placeholder="输入文件夹名或 folder_id" />
          </label>
          <div className="xc-field xc-field--actions">
            <span>&nbsp;</span>
            <button className="ms-btn ms-btn--ghost" type="button"
              onClick={() => void reloadFolders(folderKeyword)}>刷新文件夹</button>
          </div>
          <label className="xc-field" style={{ gridColumn: '1 / -1' }}>
            <span>指定文件夹{foldersTruncated ? '（仅显示前300个匹配目录，请输入名称或完整 ID 搜索其余目录）' : ''}</span>
            <select value={folderId} onChange={(e) => setFolderId(e.target.value)}>
              <option value="">全部文件夹（不限目录）</option>
              {folders.map((f) => (
                <option key={String(f.folder_id)} value={String(f.folder_id)}>
                  {f.folder_name || '未命名目录'} · id={f.folder_id}
                  {f.material_count != null ? ` · ${f.material_count} 条` : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="xc-field">
            <span>素材名称 / Local ID（可选）</span>
            <input value={name} onChange={(e) => setName(e.target.value)}
              placeholder="输入名称关键词或素材 Local ID" />
          </label>
        </div>
        <div className="xc-sync-actions" style={{ marginTop: 12, flexWrap: 'wrap', gap: 8 }}>
          {[7, 14, 30].map((days) => (
            <button key={days} type="button" className="ms-btn ms-btn--ghost"
              onClick={() => { setStart(dateOffset(days - 1)); setEnd(dateOffset(0)); }}>
              近{days}天
            </button>
          ))}
          <button type="button" className="ms-btn" disabled={searching}
            onClick={() => void search(1)}>
            {searching ? '查询中…' : '查询已同步素材'}
          </button>
          {requested && total !== null && total > 0 && (
            <a className="ms-btn ms-btn--ghost" href={exportUrl()}>
              导出本次查询 CSV（最多10万条）
            </a>
          )}
        </div>
      </section>
      <section className="ms-card xc-table-wrap">
        <p className="ms-hint">{total === null ? '请选择日期和目录，点击查询。'
          : `当前显示第 ${page} 页 / 共 ${total} 条视频。链接来自历史快照，可能过期；未验证有效性，不能作为审核证据。`}</p>
        <table className="ms-table">
          <thead>
            <tr>
              <th>Local ID</th><th>名称</th><th>文件夹</th>
              <th>创建时间</th><th>链接类型</th><th>视频地址</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr><td colSpan={6} className="xc-empty">暂无匹配视频。可扩大日期范围，或确认中央同步是否已完成。</td></tr>
            ) : items.map((it, index) => (
              <tr key={String(it.id || it.local_id || index)}>
                <td>{it.local_id || '未提供 Local ID'}</td>
                <td>{it.name || '-'}</td>
                <td>{it.folder_name || '-'}（{it.folder_id || '-'}）</td>
                <td>{it.created_time || '-'}</td>
                <td>{it.media_ref_kind || '-'}</td>
                <td className="xc-url">
                  {it.media_ref_kind === 'remote_url' && /^https?:\/\//i.test(it.video_url || '') ? (
                    <a href={it.video_url} target="_blank" rel="noopener noreferrer">打开视频链接</a>
                  ) : <span>无在线链接</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {requested && total !== null && total > PAGE_SIZE && (
          <div className="xc-sync-actions" style={{ marginTop: 12, gap: 8 }}>
            <button type="button" className="ms-btn ms-btn--ghost"
              disabled={searching || page <= 1} onClick={() => void search(page - 1, requested)}>上一页</button>
            <span>第 {page} / {Math.ceil(total / PAGE_SIZE)} 页</span>
            <button type="button" className="ms-btn ms-btn--ghost"
              disabled={searching || page * PAGE_SIZE >= total}
              onClick={() => void search(page + 1, requested)}>下一页</button>
          </div>
        )}
      </section>
    </div>
  );
}
