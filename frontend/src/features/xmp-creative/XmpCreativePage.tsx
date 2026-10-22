import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  xmpCreativeApi,
  type XmpCreativeItem,
  type XmpCreativeJob,
  type XmpFolder,
} from '../../api/xmpCreative';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import '../module-settings/module-settings.css';
import './xmp-creative.css';

type MediaTab = 'all' | 'video' | 'image';

function isVideo(it: XmpCreativeItem) {
  const t = String(it.material_type ?? '').toLowerCase();
  if (t === '2' || t.startsWith('video')) return true;
  const fmt = String(it.format ?? '').toLowerCase();
  return ['mp4', 'mov', 'avi', 'mpeg', 'mkv', 'webm'].includes(fmt);
}

function isImage(it: XmpCreativeItem) {
  const t = String(it.material_type ?? '').toLowerCase();
  if (t === '1' || t.startsWith('image')) return true;
  const fmt = String(it.format ?? '').toLowerCase();
  return ['jpg', 'jpeg', 'png', 'bmp', 'gif', 'webp'].includes(fmt);
}

function uniqueOptions(items: XmpCreativeItem[], key: 'designer' | 'tags' | 'folder_name' | 'department') {
  const set = new Set<string>();
  for (const it of items) {
    const raw = String(it[key] || '').trim();
    if (!raw) continue;
    for (const part of raw.split(/[、,，|/]/)) {
      const p = part.trim();
      if (p) set.add(p);
    }
  }
  return Array.from(set).sort((a, b) => a.localeCompare(b, 'zh'));
}

function todayISO() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function daysAgoISO(days: number) {
  const d = new Date();
  d.setDate(d.getDate() - days);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export default function XmpCreativePage() {
  const [ready, setReady] = useState(false);
  const [hint, setHint] = useState('');
  const [jobs, setJobs] = useState<XmpCreativeJob[]>([]);
  const [items, setItems] = useState<XmpCreativeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState('');

  // 同步：日期 + 可选 folder_id（API 侧过滤）
  const [folderType, setFolderType] = useState(2);
  const [startDate, setStartDate] = useState(() => daysAgoISO(6));
  const [endDate, setEndDate] = useState(() => todayISO());
  const [folderQuery, setFolderQuery] = useState('');
  const [folderHits, setFolderHits] = useState<XmpFolder[]>([]);
  const [folderHint, setFolderHint] = useState(
    '网页素材库通常不显示 folder_id。可点「加载已同步目录」从本地反查；或 F12→Network 点文件夹，在 JSON 里搜 folder_id。',
  );
  const [folderSearching, setFolderSearching] = useState(false);
  const [selectedFolderId, setSelectedFolderId] = useState('');
  const [selectedFolderName, setSelectedFolderName] = useState('');
  const [manualFolderId, setManualFolderId] = useState('');

  // 本地筛选
  const [nameQuery, setNameQuery] = useState('');
  const [designerFilter, setDesignerFilter] = useState('');
  const [tagFilter, setTagFilter] = useState('');
  const [folderLocal, setFolderLocal] = useState('');
  const [mediaTab, setMediaTab] = useState<MediaTab>('all');
  const [linkKind, setLinkKind] = useState<'all' | 'remote_url' | 'local_file' | 'empty'>('all');

  async function refresh() {
    const m = await xmpCreativeApi.meta();
    setReady(Boolean(m.api_ready));
    setHint(m.token_hint || '');
    setFolderType(Number(m.folder_type || 2));
    setJobs(m.jobs || []);
    return m;
  }

  useEffect(() => {
    void (async () => {
      try {
        const m = await refresh();
        // 打开页面就加载最近一次成功任务，方便直接点文件夹拿 folder_id
        const list = m.jobs || [];
        const done = list.find((j) => j.status === 'done' && Number(j.item_count || 0) > 0);
        if (done?.job_id) {
          const j = await xmpCreativeApi.job(done.job_id);
          setItems(j.items || []);
          setSummary(
            `已加载最近同步 ${done.job_id.slice(0, 8)} · ${j.items?.length ?? 0} 条。下方表格点「用此目录」即可填入 folder_id，无需去网页找。`,
          );
        }
        const fr = await xmpCreativeApi.searchFolders({ query: '', folder_type: Number(m.folder_type || 2) });
        setFolderHits(fr.items || []);
        setFolderHint(
          fr.hint ||
            '不用去网页找 id：打开本页会加载已同步结果，在表格「文件夹」列点「用此目录」即可。',
        );
      } catch (e) {
        setError(e instanceof Error ? e.message : '加载失败');
      }
    })();
  }, []);

  // 同步任务跑完后自动加载结果
  useEffect(() => {
    const running = jobs.some((j) => j.status === 'running');
    if (!running) return;
    const t = window.setInterval(() => {
      void (async () => {
        try {
          const m = await refresh();
          const list = m.jobs || [];
          const latest = list[0];
          if (latest?.status === 'done' && latest.job_id) {
            const j = await xmpCreativeApi.job(latest.job_id);
            setItems(j.items || []);
            setSummary(`同步完成 · ${j.item_count ?? j.items?.length ?? 0} 条。可在表格点「用此目录」填 folder_id 后再同步缩小范围。`);
            setLoading(false);
            const fr = await xmpCreativeApi.searchFolders({ query: '', folder_type: folderType });
            setFolderHits(fr.items || []);
          } else if (latest?.status === 'error') {
            setError(latest.error_summary || '同步失败');
            setLoading(false);
          } else if (latest?.status === 'running' && latest.error_summary) {
            setSummary(String(latest.error_summary));
          }
        } catch {
          /* ignore poll errors */
        }
      })();
    }, 2000);
    return () => window.clearInterval(t);
  }, [jobs, folderType]);

  const designerOptions = useMemo(() => uniqueOptions(items, 'designer'), [items]);
  const tagOptions = useMemo(() => uniqueOptions(items, 'tags'), [items]);
  const folderOptions = useMemo(() => uniqueOptions(items, 'folder_name'), [items]);
  const crawlRunning = loading || jobs.some((job) => job.status === 'running');

  /** 当前结果 + 本地缓存里的目录，输入框即时过滤 */
  const folderChoices = useMemo(() => {
    const map = new Map<string, XmpFolder>();
    for (const it of items) {
      if (it.folder_id == null || it.folder_id === '') continue;
      const key = String(it.folder_id);
      map.set(key, {
        folder_id: it.folder_id,
        folder_name: it.folder_name || `folder_${key}`,
        source: 'current_result',
      });
    }
    for (const f of folderHits) {
      const key = String(f.folder_id ?? '');
      if (!key) continue;
      if (!map.has(key)) map.set(key, f);
    }
    const q = folderQuery.trim().toLowerCase();
    return Array.from(map.values())
      .filter((f) => {
        if (!q) return true;
        const name = String(f.folder_name || '').toLowerCase();
        return name.includes(q) || String(f.folder_id).includes(q);
      })
      .sort((a, b) => String(a.folder_name || '').localeCompare(String(b.folder_name || ''), 'zh'));
  }, [items, folderHits, folderQuery]);

  const filtered = useMemo(() => {
    const q = nameQuery.trim().toLowerCase();
    const designerKey = designerFilter.trim().toLowerCase();
    const tagKey = tagFilter.trim().toLowerCase();
    const folderKey = folderLocal.trim().toLowerCase();

    return items.filter((it) => {
      if (mediaTab === 'video' && !isVideo(it)) return false;
      if (mediaTab === 'image' && !isImage(it)) return false;
      if (linkKind !== 'all') {
        const kind = String(it.media_ref_kind || 'empty');
        if (linkKind === 'empty' && kind !== 'empty') return false;
        if (linkKind !== 'empty' && kind !== linkKind) return false;
      }

      if (designerKey) {
        const d = String(it.designer || '').toLowerCase();
        if (!d.includes(designerKey)) return false;
      }
      if (tagKey) {
        const t = String(it.tags || '').toLowerCase();
        if (!t.includes(tagKey)) return false;
      }
      if (folderKey) {
        const f = `${it.folder_name || ''} ${it.department || ''}`.toLowerCase();
        if (!f.includes(folderKey)) return false;
      }
      if (q) {
        const blob = `${it.id ?? ''} ${it.local_id ?? ''} ${it.name ?? ''} ${it.designer ?? ''} ${it.md5 ?? ''}`.toLowerCase();
        if (!blob.includes(q)) return false;
      }
      return true;
    });
  }, [items, nameQuery, designerFilter, tagFilter, folderLocal, mediaTab, linkKind]);

  function resetFilters() {
    setNameQuery('');
    setDesignerFilter('');
    setTagFilter('');
    setFolderLocal('');
    setMediaTab('all');
    setLinkKind('all');
  }

  async function runCrawl() {
    setError('');
    setSummary('');
    try {
      const s = startDate.trim();
      const e = endDate.trim();
      const fidRaw = (manualFolderId.trim() || selectedFolderId.trim()).replace(/[^\d]/g, '');
      const folderIds = fidRaw ? [Number(fidRaw)] : undefined;
      if ((!s || !e) && !folderIds?.length) {
        throw new Error('请填写创建日期，或先查找并选择文件夹（folder_id）');
      }
      if (s && e && s > e) throw new Error('开始日期不能晚于结束日期');
      const r = await xmpCreativeApi.crawl({
        start_date: s || undefined,
        end_date: e || undefined,
        folder_type: folderType,
        folder_ids: folderIds,
      });
      const scope = [
        s && e ? `${s} ~ ${e}` : null,
        folderIds?.length
          ? `folder_id=${folderIds[0]}${selectedFolderName ? `（${selectedFolderName}）` : ''}`
          : null,
      ]
        .filter(Boolean)
        .join(' + ');
      setSummary(
        r.message ||
          `已提交后台同步 ${scope || '-'}（任务 ${r.job_id?.slice(0, 8) || '-'}），可继续使用其它功能`,
      );
      setLoading(Boolean(r.status === 'running'));
      await refresh();
      if (r.status !== 'running') {
        setItems(r.items || []);
        setLoading(false);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '拉取失败');
      setLoading(false);
    }
  }

  async function searchFolders(includeApi = false) {
    setFolderSearching(true);
    setError('');
    try {
      const r = await xmpCreativeApi.searchFolders({
        query: folderQuery.trim(),
        folder_type: folderType,
        include_api: includeApi,
      });
      setFolderHits(r.items || []);
      setFolderHint(
        r.hint ||
          '不用去网页找 id：在下方表格「文件夹」列点「用此目录」。同名目录会有多个不同 id。',
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : '查找文件夹失败');
    } finally {
      setFolderSearching(false);
    }
  }

  function pickFolder(f: XmpFolder) {
    const id = String(f.folder_id ?? '');
    setSelectedFolderId(id);
    setSelectedFolderName(String(f.folder_name || ''));
    setManualFolderId(id);
    setSummary(`已填入 folder_id=${id}${f.folder_name ? `（${f.folder_name}）` : ''}。选好日期后点「从 XMP 同步」即可按目录缩小拉取。`);
  }

  function clearFolderPick() {
    setSelectedFolderId('');
    setSelectedFolderName('');
    setManualFolderId('');
  }

  function applyPreset(days: number) {
    setEndDate(todayISO());
    setStartDate(daysAgoISO(Math.max(0, days - 1)));
  }

  function downloadCsv() {
    const rows = filtered;
    const header = [
      'id',
      'local_id',
      'name',
      'media_ref_label',
      'media_ref_kind',
      'designer',
      'folder_name',
      'tags',
      'video_url',
      'duration',
      'size',
      'created_time',
    ];
    const lines = [header.join(',')];
    for (const it of rows) {
      lines.push(
        header
          .map((k) => {
            const v = String((it as Record<string, unknown>)[k] ?? '');
            return `"${v.replace(/"/g, '""')}"`;
          })
          .join(','),
      );
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `xmp-videos-${Date.now()}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="ms-page xc-page">
      <div className="ms-head">
        <h1 className="ms-title">XMP 同步管理</h1>
        <a href="/tools/xmp-creative" className="ap-settings-link">中央素材查询</a>
        <SettingsNavLink to="/tools/xmp-creative/settings" />
      </div>

      {!ready && (
        <div className="ms-banner ms-banner--err">
          尚未配置 API。请先到{' '}
          <Link to="/tools/xmp-creative/settings">模块配置</Link> 填写 client_id / client_secret。
          {hint ? `（${hint}）` : null}
        </div>
      )}
      {error && <div className="ms-banner ms-banner--err">{error}</div>}
      {summary && <div className="ms-banner ms-banner--ok">{summary}</div>}

      <div className="xc-toolbar ms-card">
        <div className="xc-breadcrumb">
          本地已同步素材
          <span>/</span>
          <strong>{folderLocal.trim() || '全部（未筛目录）'}</strong>
          <span className="xc-count">
            当前显示 {filtered.length} / {items.length}
          </span>
        </div>

        <div className="xc-filters">
          <label className="xc-field">
            <span>素材名称/代码</span>
            <input
              value={nameQuery}
              onChange={(e) => setNameQuery(e.target.value)}
              placeholder="输入名称、ID，也可输入设计师…"
            />
          </label>
          <label className="xc-field">
            <span>设计师（可输入）</span>
            <input
              list="xc-designer-list"
              value={designerFilter}
              onChange={(e) => setDesignerFilter(e.target.value)}
              placeholder="输入设计师名字，例如：张三"
              autoComplete="off"
            />
            <datalist id="xc-designer-list">
              {designerOptions.map((d) => (
                <option key={d} value={d} />
              ))}
            </datalist>
          </label>
          <label className="xc-field">
            <span>标签（可输入）</span>
            <input
              list="xc-tag-list"
              value={tagFilter}
              onChange={(e) => setTagFilter(e.target.value)}
              placeholder="输入标签关键词"
              autoComplete="off"
            />
            <datalist id="xc-tag-list">
              {tagOptions.map((t) => (
                <option key={t} value={t} />
              ))}
            </datalist>
          </label>
          <label className="xc-field">
            <span>文件夹（可输入）</span>
            <input
              list="xc-folder-list"
              value={folderLocal}
              onChange={(e) => setFolderLocal(e.target.value)}
              placeholder="本地筛选，如：海外发行一部 / 0915"
              autoComplete="off"
            />
            <datalist id="xc-folder-list">
              {folderOptions.map((f) => (
                <option key={f} value={f} />
              ))}
            </datalist>
          </label>
          <div className="xc-field xc-field--actions">
            <span>&nbsp;</span>
            <button type="button" className="ms-btn ms-btn--ghost" onClick={resetFilters}>
              重置
            </button>
          </div>
        </div>

        <div className="xc-tabs">
          {(
            [
              ['all', '全部'],
              ['video', '视频'],
              ['image', '图片'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={`xc-tab${mediaTab === id ? ' is-active' : ''}`}
              onClick={() => setMediaTab(id)}
            >
              {label}
            </button>
          ))}
          {(
            [
              ['all', '全部地址'],
              ['remote_url', '仅链接地址'],
              ['local_file', '仅本地文件'],
              ['empty', '无地址'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={`link-${id}`}
              type="button"
              className={`xc-tab${linkKind === id ? ' is-active' : ''}`}
              onClick={() => setLinkKind(id)}
            >
              {label}
            </button>
          ))}
        </div>

        <details className="xc-sync" open>
          <summary>同步范围（Open API 拉取 → 落盘）</summary>
          <div className="xc-sync-grid">
            <label className="xc-field">
              <span>创建开始</span>
              <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
            </label>
            <label className="xc-field">
              <span>创建结束</span>
              <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
            </label>
          </div>

          <div className="xc-sync-grid" style={{ marginTop: 10 }}>
            <label className="xc-field" style={{ gridColumn: '1 / -1' }}>
              <span>选择目录（从已同步结果反查 id，不用去网页找）</span>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <input
                  value={folderQuery}
                  onChange={(e) => setFolderQuery(e.target.value)}
                  placeholder="过滤：输入 0912 / 一组 等叶子名（不是「海外发行一部」）"
                  style={{ flex: 1, minWidth: 180 }}
                />
                <button
                  type="button"
                  className="ms-btn ms-btn--ghost"
                  onClick={() => void searchFolders(false)}
                  disabled={!ready || folderSearching}
                >
                  {folderSearching ? '刷新中…' : '刷新目录列表'}
                </button>
              </div>
            </label>
            <label className="xc-field" style={{ gridColumn: '1 / -1' }}>
              <span>
                目标文件夹
                {folderChoices.length ? `（${folderChoices.length} 个可选项）` : ''}
              </span>
              <select
                value={selectedFolderId}
                onChange={(e) => {
                  const id = e.target.value;
                  const hit = folderChoices.find((x) => String(x.folder_id) === id);
                  if (hit) pickFolder(hit);
                  else clearFolderPick();
                }}
              >
                <option value="">不按文件夹过滤（只按日期，数据会很多）</option>
                {folderChoices.map((f) => (
                  <option key={`${f.folder_id}-${f.folder_name}`} value={String(f.folder_id)}>
                    {f.folder_name || '(未命名)'} · id={f.folder_id}
                    {f.source === 'current_result' ? ' · 当前结果' : ' · 本地缓存'}
                  </option>
                ))}
              </select>
            </label>
            <label className="xc-field">
              <span>folder_id（选目录后自动填）</span>
              <input
                value={manualFolderId}
                onChange={(e) => setManualFolderId(e.target.value.replace(/[^\d]/g, ''))}
                placeholder="也可手填数字"
                inputMode="numeric"
              />
            </label>
            <div className="xc-field xc-field--actions">
              <span>&nbsp;</span>
              <button type="button" className="ms-btn ms-btn--ghost" onClick={clearFolderPick}>
                清除文件夹
              </button>
            </div>
          </div>
          {(selectedFolderName || manualFolderId) && (
            <p className="ms-hint" style={{ marginTop: 6 }}>
              将按 API <code>folder_id={manualFolderId || selectedFolderId}</code>
              {selectedFolderName ? `（${selectedFolderName}）` : ''} 过滤后再拉。
            </p>
          )}
          {folderHint && (
            <p className="ms-hint" style={{ marginTop: 6 }}>
              {folderHint}
            </p>
          )}
          {!folderChoices.length && (
            <p className="ms-hint" style={{ marginTop: 6 }}>
              还没有目录缓存：先<strong>不选文件夹</strong>、只按近 1～2 天同步一次；同步完成后表格会出现文件夹名和
              id，点「用此目录」即可。
            </p>
          )}

          <div className="xc-sync-actions" style={{ flexWrap: 'wrap', gap: 8 }}>
            <button type="button" className="ms-btn ms-btn--ghost" onClick={() => applyPreset(7)}>
              近7天
            </button>
            <button type="button" className="ms-btn ms-btn--ghost" onClick={() => applyPreset(14)}>
              近14天
            </button>
            <button type="button" className="ms-btn ms-btn--ghost" onClick={() => applyPreset(30)}>
              近30天
            </button>
            <button type="button" className="ms-btn" onClick={runCrawl} disabled={!ready || crawlRunning}>
              {crawlRunning ? '后台同步中…（可离开本页）' : '从 XMP 同步'}
            </button>
            <button type="button" className="ms-btn ms-btn--ghost" onClick={downloadCsv} disabled={!filtered.length}>
              导出当前结果 CSV
            </button>
          </div>
          <p className="ms-hint" style={{ marginTop: 8 }}>
            <strong>找 id 最快的办法：</strong>先按日期同步 → 表格「文件夹」列点「用此目录」→ 再同步。
            网页素材库通常不显示 folder_id；父路径名（海外发行一部）也搜不到，请用叶子名如 0912。
          </p>
        </details>
      </div>

      <div className="ms-card xc-table-wrap">
        <table className="ms-table xc-table">
          <thead>
            <tr>
              <th align="left">ID</th>
              <th align="left">素材名称/代码</th>
              <th align="left">设计师</th>
              <th align="left">文件夹 / folder_id</th>
              <th align="left">标签</th>
              <th align="left">类型</th>
              <th align="left">地址类型</th>
              <th align="left">视频地址</th>
              <th align="left">时长</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={9} className="xc-empty">
                  {items.length === 0
                    ? '暂无数据。先按日期同步一次；完成后这里会出现文件夹名和 id。'
                    : '没有匹配的素材，可点「重置」清空本地筛选。'}
                </td>
              </tr>
            ) : (
              filtered.map((it) => (
                <tr key={`${it.id}-${it.local_id}-${it.md5 || it.name}`}>
                  <td>{it.id ?? '-'}</td>
                  <td>
                    <div className="xc-name">{it.name || '-'}</div>
                    <div className="xc-sub">Local {it.local_id ?? '-'}</div>
                  </td>
                  <td>{it.designer || '-'}</td>
                  <td>
                    <div>{it.folder_name || '-'}</div>
                    {it.folder_id != null && it.folder_id !== '' ? (
                      <button
                        type="button"
                        className="ms-btn ms-btn--ghost"
                        style={{ marginTop: 4, padding: '2px 8px', fontSize: 12 }}
                        onClick={() =>
                          pickFolder({
                            folder_id: it.folder_id,
                            folder_name: it.folder_name,
                          })
                        }
                      >
                        id={it.folder_id} · 用此目录
                      </button>
                    ) : (
                      <div className="xc-sub">无 folder_id</div>
                    )}
                  </td>
                  <td>{it.tags || '-'}</td>
                  <td>{isVideo(it) ? '视频' : isImage(it) ? '图片' : String(it.material_type || '-')}</td>
                  <td>{it.media_ref_label || '-'}</td>
                  <td className="xc-url">
                    {it.video_url ? (
                      it.media_ref_kind === 'remote_url' ? (
                        <a href={it.video_url} target="_blank" rel="noreferrer">
                          打开链接
                        </a>
                      ) : (
                        <span title={it.video_url}>
                          {it.video_url.length > 48 ? `${it.video_url.slice(0, 48)}…` : it.video_url}
                        </span>
                      )
                    ) : (
                      '-'
                    )}
                  </td>
                  <td>{it.duration ?? '-'}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
