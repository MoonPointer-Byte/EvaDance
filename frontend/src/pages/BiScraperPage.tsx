import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { api, type FileItem, type ScrapeResult } from '../api/client';
import SettingsNavLink from '../features/module-settings/SettingsNavLink';

/** 本地当天 YYYY-MM-DD（不用 toISOString，避免时区跑到昨天） */
function todayLocal() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

type SavedSource = { label: string; url: string };
type WidgetInfo = { index: number; name: string; viz_type?: string };

type LocationState = { dashboardUrl?: string; dashboardLabel?: string } | null;

export default function BiScraperPage() {
  const location = useLocation();
  const dropdownRef = useRef<HTMLDivElement>(null);
  const [startDate, setStartDate] = useState(todayLocal);
  const [endDate, setEndDate] = useState(todayLocal);
  const [cycle, setCycle] = useState('累计');
  const [appcodes, setAppcodes] = useState<string[]>(['A1177', 'A1181', 'A1182']);
  const [cycleOptions, setCycleOptions] = useState<string[]>(['天', '周', '月', '季', '累计']);
  const [appcodeOptions, setAppcodeOptions] = useState<string[]>(['A1177', 'A1181', 'A1182']);
  const [persist, setPersist] = useState(true);

  const [savedSources, setSavedSources] = useState<SavedSource[]>([]);
  const [dashboardUrl, setDashboardUrl] = useState('');
  const [dashboardName, setDashboardName] = useState('');
  const [dashboardId, setDashboardId] = useState<number | null>(null);
  const [widgets, setWidgets] = useState<WidgetInfo[]>([]);
  const [widgetIndex, setWidgetIndex] = useState(0);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [sourceOpen, setSourceOpen] = useState(false);

  const [loading, setLoading] = useState(false);
  const [inspecting, setInspecting] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<ScrapeResult | null>(null);
  const [files, setFiles] = useState<FileItem[]>([]);

  async function applyDashboardUrl(url: string, labelHint?: string) {
    const target = url.trim();
    if (!target) return;
    setDashboardUrl(target);
    if (labelHint) setDashboardName(labelHint);
    setInspecting(true);
    setError('');
    try {
      const info = await api.tools.biInspect({ dashboard_url: target });
      setDashboardId(info.dashboard_id);
      setDashboardName(info.name || labelHint || '');
      setWidgets(
        (info.widgets || []).map((w) => ({
          index: w.index,
          name: w.name,
          viz_type: w.viz_type,
        }))
      );
      setWidgetIndex(0);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setInspecting(false);
    }
  }

  useEffect(() => {
    const t = todayLocal();
    setStartDate(t);
    setEndDate(t);

    const state = (location.state as LocationState) || null;

    api.tools
      .biMeta()
      .then(async (meta) => {
        if (meta.cycle_options?.length) setCycleOptions(meta.cycle_options);
        if (meta.appcode_options?.length) setAppcodeOptions(meta.appcode_options);
        if (meta.filters?.cycle) setCycle(meta.filters.cycle);
        if (meta.filters?.appcodes?.length) setAppcodes(meta.filters.appcodes);
        if (meta.saved_sources?.length) setSavedSources(meta.saved_sources);
        const today = meta.today || todayLocal();
        setStartDate(today);
        setEndDate(today);

        const fromState = state?.dashboardUrl?.trim();
        const initialUrl = fromState || meta.dashboard?.url || '';
        if (initialUrl) {
          await applyDashboardUrl(initialUrl, state?.dashboardLabel);
        } else if (meta.dashboard?.dashboard_id) {
          setDashboardId(meta.dashboard.dashboard_id);
        }
      })
      .catch(() => undefined);

    api.tools.biFiles().then((res) => setFiles(res.items)).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!sourceOpen) return;
    function onDocClick(e: MouseEvent) {
      if (!dropdownRef.current?.contains(e.target as Node)) setSourceOpen(false);
    }
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [sourceOpen]);

  const previewCols = useMemo(() => result?.columns?.slice(0, 10) ?? [], [result]);
  const currentSourceLabel = useMemo(() => {
    const found = savedSources.find((s) => s.url === dashboardUrl);
    return found?.label || dashboardName || '';
  }, [savedSources, dashboardUrl, dashboardName]);

  function toggleApp(code: string) {
    setAppcodes((prev) =>
      prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]
    );
  }

  async function handleScrape() {
    if (!dashboardUrl.trim() && dashboardId == null) {
      setError('请先选择常用地址，或到「管理常用地址」添加');
      return;
    }
    setLoading(true);
    setError('');
    setResult(null);
    try {
      const res = await api.tools.biScrape({
        start_date: startDate,
        end_date: endDate,
        cycle,
        appcodes,
        persist,
        dashboard_url: dashboardUrl.trim() || undefined,
        dashboard_id: dashboardId ?? undefined,
        widget_index: widgetIndex,
        all_columns: false,
      });
      setResult(res);
      const fileRes = await api.tools.biFiles();
      setFiles(fileRes.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <div className="section-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <h2 className="section-header__title">BI 数据抓取</h2>
        <SettingsNavLink to="/tools/settings" label="工具配置" />
      </div>

      <div className="panel">
        <div className="field" style={{ marginBottom: 14 }}>
          <label>数据来源</label>
          <div className="btn-row" style={{ marginBottom: 8, alignItems: 'stretch' }}>
            <div className="dropdown" ref={dropdownRef} style={{ flex: 1, minWidth: 0 }}>
              <button
                type="button"
                className="dropdown__trigger"
                disabled={inspecting}
                aria-expanded={sourceOpen}
                onClick={() => setSourceOpen((v) => !v)}
              >
                <span className="dropdown__value">
                  {inspecting
                    ? '正在识别…'
                    : currentSourceLabel || (dashboardUrl ? '已选地址' : '选择常用地址…')}
                </span>
                <span className="dropdown__caret" aria-hidden>
                  ▾
                </span>
              </button>
              {sourceOpen && (
                <ul className="dropdown__menu" role="listbox">
                  {savedSources.length === 0 ? (
                    <li className="dropdown__empty">暂无常用地址，请先去管理页添加</li>
                  ) : (
                    savedSources.map((s) => (
                      <li key={s.url}>
                        <button
                          type="button"
                          className={`dropdown__option${s.url === dashboardUrl ? ' is-active' : ''}`}
                          onClick={() => {
                            setSourceOpen(false);
                            void applyDashboardUrl(s.url, s.label);
                          }}
                        >
                          {s.label}
                        </button>
                      </li>
                    ))
                  )}
                </ul>
              )}
            </div>
            <Link
              className="btn btn-ghost"
              to="/tools/bi-scraper/sources"
              style={{ textDecoration: 'none', alignSelf: 'center' }}
            >
              管理常用地址
            </Link>
          </div>
          {(dashboardName || dashboardId != null) && !inspecting && (
            <p className="meta" style={{ marginTop: 0 }}>
              {dashboardName || '未命名'}
              {dashboardId != null ? ` · ID ${dashboardId}` : ''}
              {widgets.length ? ` · ${widgets.length} 个表格` : ''}
            </p>
          )}
        </div>

        <div className="form-grid">
          <div className="field">
            <label>开始日期</label>
            <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
          </div>
          <div className="field">
            <label>结束日期</label>
            <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
          </div>
          <div className="field">
            <label>周期</label>
            <select value={cycle} onChange={(e) => setCycle(e.target.value)}>
              {cycleOptions.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>落盘保存</label>
            <select value={persist ? '1' : '0'} onChange={(e) => setPersist(e.target.value === '1')}>
              <option value="1">是</option>
              <option value="0">否（仅预览）</option>
            </select>
          </div>
        </div>

        <div className="field" style={{ marginBottom: 14 }}>
          <label>产品线筛选</label>
          <p className="meta" style={{ marginTop: 0, marginBottom: 8 }}>
            对应 BI 里的 AppCode（如 A1177）。勾选后只抓这些产品的投放数据；至少一个。
          </p>
          <div className="chip-group">
            {appcodeOptions.map((code) => (
              <button
                key={code}
                type="button"
                className={`chip${appcodes.includes(code) ? ' active' : ''}`}
                onClick={() => toggleApp(code)}
              >
                {code}
              </button>
            ))}
          </div>
        </div>

        <button
          type="button"
          className="btn btn-ghost"
          style={{ marginBottom: 12 }}
          onClick={() => setShowAdvanced((v) => !v)}
        >
          {showAdvanced ? '收起高级选项' : '高级：选择 Widget'}
        </button>
        {showAdvanced && (
          <div className="field" style={{ marginBottom: 14 }}>
            <label>表格组件（Widget）</label>
            {widgets.length === 0 ? (
              <p className="meta">先选择常用地址，系统会自动识别组件</p>
            ) : (
              <select value={widgetIndex} onChange={(e) => setWidgetIndex(Number(e.target.value))}>
                {widgets.map((w) => (
                  <option key={w.index} value={w.index}>
                    [{w.index}] {w.name}
                    {w.viz_type ? ` · ${w.viz_type}` : ''}
                  </option>
                ))}
              </select>
            )}
          </div>
        )}

        <div className="btn-row">
          <button
            className="btn btn-primary"
            type="button"
            disabled={loading || !appcodes.length || (!dashboardUrl && dashboardId == null)}
            onClick={handleScrape}
          >
            {loading ? '抓取中…' : '开始抓取'}
          </button>
          <button
            className="btn btn-ghost"
            type="button"
            onClick={() => {
              const t = todayLocal();
              setStartDate(t);
              setEndDate(t);
            }}
          >
            重置为当天
          </button>
        </div>

        {error && <div className="alert alert-error">{error}</div>}
        {result && (
          <div className="alert alert-ok">
            {result.empty
              ? result.message || '无数据'
              : `抓取成功：共 ${result.row_count} 行，预览 ${result.preview_count} 行`}
            {result.path ? ` · 已保存 ${result.path}` : ''}
          </div>
        )}

        {result && result.rows.length > 0 && (
          <div className="table-wrap" style={{ marginTop: 12 }}>
            <table>
              <thead>
                <tr>
                  {previewCols.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.rows.slice(0, 40).map((row, i) => (
                  <tr key={i}>
                    {previewCols.map((c) => (
                      <td key={c}>{String(row[c] ?? '')}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {files.length > 0 && (
          <div className="meta" style={{ marginTop: 16 }}>
            最近输出文件：
            <ul>
              {files.slice(0, 6).map((f) => (
                <li key={f.path}>
                  {f.name}
                  {f.mtime ? ` · ${f.mtime}` : ''}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </>
  );
}
