import { useEffect, useMemo, useState } from 'react';
import {
  dataAnalysisApi,
  type AnalysisSummary,
  type DataAnalysisMeta,
  type DataSourceItem,
  type PreviewItem,
} from '../../api/dataAnalysis';
import SchedulePicker, { describeCron } from '../../components/SchedulePicker';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import '../module-settings/module-settings.css';
import './data-analysis.css';

type Tab = 'sync' | 'sources' | 'analysis' | 'query';

type QueryCol = {
  key: string;
  label: string;
  from?: 'payload';
  fmt?: 'money' | 'ratio' | 'pct' | 'roi';
  bar?: 'spend' | 'roi';
};

function fmtMoney(n?: number | null) {
  if (n == null || Number.isNaN(n)) return '—';
  return n.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
}

function fmtRatio(n?: number | null) {
  if (n == null || Number.isNaN(n)) return '—';
  return `${(n * 100).toFixed(2)}%`;
}

function fmtRoi(n?: number | null) {
  if (n == null || Number.isNaN(n)) return '—';
  return n.toFixed(4);
}

function statusTone(status?: string | null) {
  if (status === 'success' || status === 'skipped_fresh') return 'ok';
  if (status === 'failed') return 'bad';
  return 'muted';
}

export default function DataAnalysisPage() {
  const [tab, setTab] = useState<Tab>('query');
  const [sourceCode, setSourceCode] = useState('satori_dash_135');
  const [sources, setSources] = useState<DataSourceItem[]>([]);
  const [meta, setMeta] = useState<DataAnalysisMeta | null>(null);
  const [items, setItems] = useState<PreviewItem[]>([]);
  const [totalRow, setTotalRow] = useState<PreviewItem | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisSummary | null>(null);
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [summary, setSummary] = useState('');
  const [loading, setLoading] = useState(false);
  const [querying, setQuerying] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const [editName, setEditName] = useState('');
  const [editUrl, setEditUrl] = useState('');
  const [editCron, setEditCron] = useState('0 8 * * *');
  const [editEnabled, setEditEnabled] = useState(true);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState('');
  const [newUrl, setNewUrl] = useState('');
  const [newCron, setNewCron] = useState('0 8 * * *');
  const [newKind, setNewKind] = useState<'spend' | 'optimizer'>('spend');

  const activeSource = useMemo(
    () => sources.find((s) => s.code === sourceCode) || null,
    [sources, sourceCode],
  );

  function fillEditor(src: DataSourceItem | null | undefined) {
    if (!src) return;
    setEditName(src.name || '');
    setEditUrl(src.dashboard_url || '');
    setEditCron(src.sync_cron || '0 8 * * *');
    setEditEnabled(src.enabled !== false);
  }

  async function loadMeta(code = sourceCode) {
    const m = await dataAnalysisApi.meta(code);
    setMeta(m);
    const list = m.sources || [];
    setSources(list);
    if (list.length && !list.some((s) => s.code === code)) {
      const next = list.find((s) => s.enabled !== false)?.code || list[0].code;
      setSourceCode(next);
      fillEditor(list.find((s) => s.code === next) || list[0]);
      return m;
    }
    const current = list.find((s) => s.code === code);
    // 禁用源（如 117 无 API 权限）时自动切到可用源，避免卡在同步失败态
    if (current && current.enabled === false) {
      const prefer =
        list.find((s) => s.code === 'satori_dash_135' && s.enabled !== false) ||
        list.find((s) => s.enabled !== false);
      if (prefer && prefer.code !== code) {
        setSourceCode(prefer.code);
        fillEditor(prefer);
        const m2 = await dataAnalysisApi.meta(prefer.code);
        setMeta(m2);
        setSources(m2.sources || list);
        setError('');
        setSummary(`「${current.name || code}」已禁用（无看板 API 权限），已切换到 ${prefer.name}`);
        return m2;
      }
    }
    fillEditor(current || list[0]);
    return m;
  }

  async function loadQuery(opts?: { start?: string; end?: string; code?: string }) {
    setQuerying(true);
    try {
      const code = opts?.code || sourceCode;
      const p = await dataAnalysisApi.preview({
        source_code: code,
        limit: 200,
        start_date: opts?.start || undefined,
        end_date: opts?.end || undefined,
      });
      setItems(p.items || []);
      setTotalRow(p.total_row || null);
      setAnalysis(p.analysis || null);
    } finally {
      setQuerying(false);
    }
  }

  useEffect(() => {
    (async () => {
      try {
        await loadMeta();
        await loadQuery();
      } catch (e) {
        setError(e instanceof Error ? e.message : '加载失败');
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function selectSource(code: string) {
    setSourceCode(code);
    setError('');
    setSummary('');
    try {
      await loadMeta(code);
      await loadQuery({ code, start: startDate, end: endDate });
    } catch (e) {
      setError(e instanceof Error ? e.message : '切换数据源失败');
    }
  }

  async function runSync(force: boolean) {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await dataAnalysisApi.sync({ source_code: sourceCode, force });
      setSummary(r.summary || '');
      await loadMeta(sourceCode);
      await loadQuery({ start: startDate, end: endDate });
      setTab('query');
    } catch (e) {
      setError(e instanceof Error ? e.message : '同步失败');
    } finally {
      setLoading(false);
    }
  }

  async function runQuery() {
    setError('');
    try {
      await loadQuery({ start: startDate, end: endDate });
      setTab('query');
    } catch (e) {
      setError(e instanceof Error ? e.message : '查询失败');
    }
  }

  async function saveSchedule() {
    setSaving(true);
    setError('');
    setSummary('');
    try {
      const r = await dataAnalysisApi.updateSource(sourceCode, {
        sync_cron: editCron.trim(),
        enabled: editEnabled,
      });
      setSummary(r.summary || (editEnabled ? `定时已保存 · ${describeCron(editCron)}` : '已关闭定时同步'));
      await loadMeta(sourceCode);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存定时失败');
    } finally {
      setSaving(false);
    }
  }

  async function saveSource() {
    setSaving(true);
    setError('');
    setSummary('');
    try {
      const r = await dataAnalysisApi.updateSource(sourceCode, {
        name: editName.trim(),
        dashboard_url: editUrl.trim(),
        sync_cron: editCron.trim(),
        enabled: editEnabled,
      });
      setSummary(r.summary || '数据源已保存');
      await loadMeta(sourceCode);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败');
    } finally {
      setSaving(false);
    }
  }

  async function createSource() {
    setSaving(true);
    setError('');
    setSummary('');
    try {
      const r = await dataAnalysisApi.createSource({
        name: newName.trim(),
        dashboard_url: newUrl.trim(),
        sync_cron: newCron.trim(),
        schema_kind: newKind,
        enabled: true,
      });
      const code = r.item?.code;
      setSummary(r.summary || '已创建数据源');
      setCreating(false);
      setNewName('');
      setNewUrl('');
      setNewCron('0 8 * * *');
      setNewKind('spend');
      if (code) {
        setSourceCode(code);
        await loadMeta(code);
        await loadQuery({ code });
      } else {
        await loadMeta(sourceCode);
      }
      setTab('sources');
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建失败');
    } finally {
      setSaving(false);
    }
  }

  const trend = useMemo(() => {
    const byDate = new Map<string, { spend: number; bonus: number }>();
    for (const x of items) {
      if (!x.business_date || x.is_total) continue;
      const spend = Number(x.metrics?.spend);
      if (!Number.isFinite(spend)) continue;
      const bonus = Number(x.metrics?.bonus_spend) || 0;
      const prev = byDate.get(x.business_date) || { spend: 0, bonus: 0 };
      byDate.set(x.business_date, {
        spend: prev.spend + spend,
        bonus: prev.bonus + bonus,
      });
    }
    const ordered = [...byDate.entries()].sort((a, b) => a[0].localeCompare(b[0]));
    const max = Math.max(...ordered.map(([, v]) => v.spend), 1);
    return ordered.map(([date, v]) => ({
      date,
      spend: v.spend,
      bonus: v.bonus,
      h: Math.max(10, Math.round((v.spend / max) * 132)),
    }));
  }, [items]);

  const isOptimizer = useMemo(() => {
    const kind =
      analysis?.schema_kind ||
      activeSource?.schema_kind ||
      (sourceCode.includes('116') ? 'optimizer' : 'spend');
    return kind === 'optimizer';
  }, [analysis?.schema_kind, activeSource?.schema_kind, sourceCode]);

  const queryColumns = useMemo((): QueryCol[] => {
    const kind =
      activeSource?.schema_kind ||
      (sourceCode.includes('116') ? 'optimizer' : 'spend');
    if (kind === 'optimizer') {
      return [
        { key: 'optimizer', label: '优化师', from: 'payload' },
        { key: 'spend', label: '消耗', fmt: 'money', bar: 'spend' },
        { key: 'revenue_d0', label: '首日收入', fmt: 'money' },
        { key: 'roi0', label: 'ROI0', fmt: 'pct', bar: 'roi' },
        { key: 'gp1', label: 'GP1', fmt: 'money' },
      ];
    }
    return [
      { key: 'spend', label: '消耗', fmt: 'money', bar: 'spend' },
      { key: 'revenue_d0', label: '首日收入', fmt: 'money' },
      { key: 'cash_spend', label: '现金消耗', fmt: 'money' },
      { key: 'bonus_spend', label: '赠金消耗', fmt: 'money' },
      { key: 'bonus_spend_ratio', label: '赠金比例', fmt: 'ratio' },
      { key: 'roi0', label: 'ROI0', fmt: 'pct', bar: 'roi' },
      { key: 'cash_spend_roi0', label: '现金ROI0', fmt: 'pct' },
      { key: 'subsidy_amount', label: '应补贴', fmt: 'money' },
      { key: 'diff_amount', label: '差异', fmt: 'money' },
    ];
  }, [sourceCode, activeSource?.schema_kind]);

  const summaryRow = useMemo((): PreviewItem | null => {
    if (!items.length) return totalRow;
    const sumKeys = [
      'spend',
      'revenue_d0',
      'conversions',
      'cash_spend',
      'bonus_spend',
      'subsidy_amount',
      'diff_amount',
      'gp1',
    ] as const;
    const metrics: Record<string, number | null> = {};
    for (const k of sumKeys) {
      let s = 0;
      let any = false;
      for (const row of items) {
        const v = row.metrics?.[k];
        if (v != null && !Number.isNaN(v)) {
          s += v;
          any = true;
        }
      }
      metrics[k] = any ? s : null;
    }
    const spend = metrics.spend;
    const revenue = metrics.revenue_d0;
    const cash = metrics.cash_spend;
    const bonus = metrics.bonus_spend;
    metrics.roi0 = spend ? (revenue || 0) / spend : null;
    metrics.cash_spend_roi0 = cash ? (revenue || 0) / cash : null;
    metrics.bonus_spend_ratio = spend ? (bonus || 0) / spend : null;
    return {
      business_date: null,
      is_total: true,
      created_at: '',
      payload: { 优化师: null, 总览: 'Total' },
      metrics,
    };
  }, [items, totalRow]);

  const displayRows = useMemo(() => {
    if (!items.length && !summaryRow) return [] as PreviewItem[];
    if (!items.length && summaryRow) return [summaryRow];
    return summaryRow ? [summaryRow, ...items] : items;
  }, [items, summaryRow]);

  const barMax = useMemo(() => {
    const spendVals = displayRows
      .map((r) => r.metrics?.spend)
      .filter((v): v is number => v != null && !Number.isNaN(v));
    const roiVals = displayRows
      .map((r) => r.metrics?.roi0)
      .filter((v): v is number => v != null && !Number.isNaN(v));
    return {
      spend: Math.max(...spendVals, 0) || 1,
      roi: Math.max(...roiVals.map(Math.abs), 0) || 1,
    };
  }, [displayRows]);

  function cellValue(row: PreviewItem, col: QueryCol) {
    if (col.from === 'payload') {
      if (row.is_total) return '—';
      const v = row.payload?.[col.key === 'optimizer' ? '优化师' : col.key];
      return v == null || v === '' ? '—' : String(v);
    }
    const n = row.metrics?.[col.key];
    if (col.fmt === 'ratio' || col.fmt === 'pct') return fmtRatio(n);
    if (col.fmt === 'roi') return fmtRoi(n);
    return fmtMoney(n);
  }

  function metricCell(row: PreviewItem, col: QueryCol) {
    const text = cellValue(row, col);
    if (!col.bar) return text;
    const raw = row.metrics?.[col.key === 'roi0' || col.bar === 'roi' ? 'roi0' : 'spend'];
    const max = col.bar === 'roi' ? barMax.roi : barMax.spend;
    const pct = raw != null && max ? Math.min(100, Math.round((Math.abs(raw) / max) * 100)) : 0;
    return (
      <span className={`da-metric da-metric--${col.bar}`}>
        <i style={{ width: `${pct}%` }} aria-hidden />
        <em>{text}</em>
      </span>
    );
  }

  const nextRunLabel = useMemo(() => {
    const raw = meta?.schedule?.next_run_at;
    if (!raw || meta?.enabled === false) return null;
    try {
      const d = new Date(raw);
      if (Number.isNaN(d.getTime())) return raw;
      return d.toLocaleString('zh-CN', { hour12: false });
    } catch {
      return raw;
    }
  }, [meta?.schedule?.next_run_at, meta?.enabled]);

  return (
    <main className="da-shell">
      <header className="da-head">
        <div>
          <div className="ap-title-row">
            <h1>数据分析</h1>
            <SettingsNavLink to="/tools/data-analysis/settings" />
          </div>
          <p className="da-meta-line">
            {meta?.last_status === 'failed' ? (
              <>
                <span className="da-dot da-dot--bad" />
                同步异常
                {meta.last_sync_at ? (
                  <>
                    <span className="da-sep">·</span>
                    {meta.last_sync_at}
                  </>
                ) : null}
              </>
            ) : (
              <>
                {activeSource?.name || sourceCode}
                {meta?.last_row_count != null ? (
                  <>
                    <span className="da-sep">·</span>
                    {meta.last_row_count} 行
                  </>
                ) : null}
              </>
            )}
          </p>
        </div>
      </header>

      <div className="da-source-bar">
        <div className="da-source-chips" role="listbox" aria-label="数据源">
          {sources.map((s) => (
            <button
              key={s.code}
              type="button"
              role="option"
              aria-selected={s.code === sourceCode}
              className={`da-source-chip${s.code === sourceCode ? ' is-on' : ''}`}
              onClick={() => selectSource(s.code)}
            >
              {s.name || s.code}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="da-btn da-btn--ghost"
          onClick={() => {
            setCreating(true);
            setTab('sources');
          }}
        >
          + 新建数据源
        </button>
      </div>

      <nav className="da-tabs" aria-label="数据分析分区">
        {(
          [
            ['sync', '数据同步'],
            ['sources', '数据源'],
            ['analysis', '数据分析'],
            ['query', '查询展示'],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={tab === id ? 'is-active' : ''}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {(error || summary) && (
        <div className={`da-banner ${error ? 'is-err' : 'is-ok'}`}>
          {error || summary}
        </div>
      )}

      {tab === 'sync' && (
        <section className="da-section da-enter">
          <div className="da-section-title">
            <h2>数据同步</h2>
            <p>从当前数据源对应 BI 看板拉取并写入专用表；内容未变则跳过写入。</p>
          </div>

          <div className="da-sync-grid">
            <div className="da-stat">
              <span>上次同步</span>
              <strong>{meta?.last_sync_at || '—'}</strong>
            </div>
            <div className="da-stat">
              <span>定时</span>
              <strong>
                {meta?.enabled === false
                  ? '已关闭'
                  : describeCron(meta?.sync_cron || editCron)}
              </strong>
            </div>
            <div className="da-stat">
              <span>下次执行</span>
              <strong>{nextRunLabel || (meta?.enabled === false ? '—' : '保存后刷新')}</strong>
            </div>
            <div className="da-stat">
              <span>目标表</span>
              <strong>{meta?.fact_table || activeSource?.fact_table || '—'}</strong>
            </div>
          </div>

          <div className="da-schedule-box">
            <div className="da-schedule-head">
              <div>
                <h3>定时同步</h3>
                <p>
                  {editEnabled
                    ? meta?.schedule?.registered
                      ? `已注册调度${nextRunLabel ? ` · 下次 ${nextRunLabel}` : ''}`
                      : '开启后点「保存定时」写入调度器'
                    : '关闭后只保留手动同步'}
                </p>
              </div>
              <label className="da-check">
                <input
                  type="checkbox"
                  checked={editEnabled}
                  onChange={(e) => setEditEnabled(e.target.checked)}
                />
                启用定时
              </label>
            </div>
            <SchedulePicker value={editCron} onChange={setEditCron} disabled={!editEnabled} />
            <div className="da-toolbar" style={{ marginTop: 12 }}>
              <button type="button" className="da-btn" onClick={saveSchedule} disabled={saving}>
                {saving ? '保存中…' : '保存定时'}
              </button>
            </div>
          </div>

          <div className="da-toolbar">
            <button type="button" className="da-btn" onClick={() => runSync(false)} disabled={loading}>
              {loading ? '同步中…' : '校验并同步'}
            </button>
            <button type="button" className="da-btn da-btn--ghost" onClick={() => runSync(true)} disabled={loading}>
              强制重写
            </button>
            <button type="button" className="da-btn da-btn--ghost" onClick={() => setTab('sources')}>
              修改数据源
            </button>
          </div>

          <details className="da-details">
            <summary>仪表盘 URL</summary>
            <code>{meta?.dashboard_url || '—'}</code>
          </details>
        </section>
      )}

      {tab === 'sources' && (
        <section className="da-section da-enter">
          <div className="da-section-title row">
            <div>
              <h2>数据源</h2>
              <p>维护看板 URL 与定时；新建时按看板 ID 自动建专用事实表。</p>
            </div>
            <button
              type="button"
              className="da-btn"
              onClick={() => setCreating((v) => !v)}
            >
              {creating ? '取消新建' : '+ 新建数据源'}
            </button>
          </div>

          {creating && (
            <div className="da-create-box">
              <h3>新建数据源</h3>
              <div className="da-form-row">
                <label htmlFor="da-new-name">名称</label>
                <input
                  id="da-new-name"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="例如：某看板日报"
                />
              </div>
              <div className="da-form-row">
                <label htmlFor="da-new-url">看板 URL</label>
                <textarea
                  id="da-new-url"
                  rows={3}
                  value={newUrl}
                  onChange={(e) => setNewUrl(e.target.value)}
                  placeholder="https://satori-bi.../dashboard_group/11/135?..."
                />
              </div>
              <div className="da-create-grid">
                <div className="da-form-row">
                  <label>默认定时同步</label>
                  <SchedulePicker value={newCron} onChange={setNewCron} />
                </div>
                <div className="da-form-row">
                  <label htmlFor="da-new-kind">表结构模板</label>
                  <select
                    id="da-new-kind"
                    value={newKind}
                    onChange={(e) => setNewKind(e.target.value as 'spend' | 'optimizer')}
                  >
                    <option value="spend">赠金/消耗（135 结构）</option>
                    <option value="optimizer">优化师投放（116 结构）</option>
                  </select>
                </div>
              </div>
              <p className="da-form-hint">
                编码与事实表由 URL 中的看板 ID 生成，例如 200 → satori_dash_200 / bi_satori_dash_200。
              </p>
              <div className="da-toolbar">
                <button
                  type="button"
                  className="da-btn"
                  onClick={createSource}
                  disabled={saving || !newName.trim() || !newUrl.trim()}
                >
                  {saving ? '创建中…' : '创建并选用'}
                </button>
              </div>
            </div>
          )}

          <div className="da-source-layout">
            <ul className="da-source-list">
              {sources.map((s) => (
                <li key={s.code}>
                  <button
                    type="button"
                    className={s.code === sourceCode ? 'is-active' : ''}
                    onClick={() => selectSource(s.code)}
                  >
                    <strong>{s.name || s.code}</strong>
                    <span>
                      {s.code} · {s.fact_table}
                      {s.enabled === false ? ' · 已禁用' : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ul>

            <div className="da-source-form">
              <div className="da-form-row readonly">
                <label>编码</label>
                <code>{activeSource?.code || sourceCode}</code>
              </div>
              <div className="da-form-row readonly">
                <label>事实表</label>
                <code>{activeSource?.fact_table || '—'}</code>
              </div>
              <div className="da-form-row">
                <label htmlFor="da-src-name">名称</label>
                <input
                  id="da-src-name"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  placeholder="显示名称"
                />
              </div>
              <div className="da-form-row">
                <label htmlFor="da-src-url">看板 URL</label>
                <textarea
                  id="da-src-url"
                  rows={4}
                  value={editUrl}
                  onChange={(e) => setEditUrl(e.target.value)}
                  placeholder="https://satori-bi.../dashboard_group/11/135?..."
                />
              </div>
              <div className="da-form-row">
                <label>定时同步</label>
                <SchedulePicker value={editCron} onChange={setEditCron} disabled={!editEnabled} />
              </div>
              <label className="da-check">
                <input
                  type="checkbox"
                  checked={editEnabled}
                  onChange={(e) => setEditEnabled(e.target.checked)}
                />
                启用该数据源（关闭后定时同步跳过）
              </label>
              <div className="da-toolbar">
                <button type="button" className="da-btn" onClick={saveSource} disabled={saving}>
                  {saving ? '保存中…' : '保存修改'}
                </button>
                <button
                  type="button"
                  className="da-btn da-btn--ghost"
                  onClick={() => fillEditor(activeSource)}
                  disabled={saving}
                >
                  还原
                </button>
              </div>
              <p className="da-form-hint">
                URL 须指向同一看板 ID（如 {activeSource?.dashboard_id ?? '—'}），筛选参数可改。
              </p>
            </div>
          </div>
        </section>
      )}

      {tab === 'analysis' && (
        <section className="da-section da-enter">
          <div className="da-section-title">
            <h2>数据分析</h2>
            <p>
              {analysis?.basis === 'filtered_daily'
                ? `基于当前查询区间共 ${analysis.days ?? 0} 天` +
                  (analysis.rows != null ? ` · ${analysis.rows} 行明细` : '') +
                  '汇总'
                : analysis?.basis === 'total_row'
                  ? '基于 BI Total 汇总行'
                  : '暂无分析样本，请先同步或调整查询区间'}
            </p>
          </div>

          <div className="da-kpi-strip">
            <div>
              <span>消耗</span>
              <strong>{fmtMoney(analysis?.spend)}</strong>
            </div>
            <div>
              <span>首日收入</span>
              <strong>{fmtMoney(analysis?.revenue_d0)}</strong>
            </div>
            {isOptimizer ? (
              <>
                <div>
                  <span>ROI0</span>
                  <strong>{fmtRoi(analysis?.roi0)}</strong>
                </div>
                <div>
                  <span>数据源类型</span>
                  <strong>优化师投放</strong>
                </div>
              </>
            ) : (
              <>
                <div>
                  <span>现金消耗</span>
                  <strong>{fmtMoney(analysis?.cash_spend)}</strong>
                </div>
                <div>
                  <span>赠金消耗</span>
                  <strong>{fmtMoney(analysis?.bonus_spend)}</strong>
                </div>
                <div>
                  <span>赠金占比</span>
                  <strong>{fmtRatio(analysis?.bonus_spend_ratio)}</strong>
                </div>
                <div>
                  <span>ROI0</span>
                  <strong>{fmtRoi(analysis?.roi0)}</strong>
                </div>
                <div>
                  <span>现金 ROI0</span>
                  <strong>{fmtRoi(analysis?.cash_spend_roi0)}</strong>
                </div>
                <div>
                  <span>应补贴</span>
                  <strong>{fmtMoney(analysis?.subsidy_amount)}</strong>
                </div>
              </>
            )}
          </div>

          <div className="da-chart">
            <div className="da-chart-label">
              日消耗走势{isOptimizer ? '（按日汇总各优化师）' : ''}
              {trend.length ? ` · ${trend.length} 天` : ''}
            </div>
            {trend.length ? (
              <div className="da-bars" role="img" aria-label="日消耗柱状示意">
                {trend.map((t) => (
                  <div key={t.date} className="da-bar" title={`${t.date}: ${fmtMoney(t.spend)}`}>
                    <i style={{ height: `${t.h}px` }} />
                    <span>{t.date.slice(5)}</span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="da-empty">暂无日明细，先到「查询展示」拉取数据或执行同步。</p>
            )}
          </div>
        </section>
      )}

      {tab === 'query' && (
        <section className="da-section da-enter">
          <div className="da-section-title row">
            <div>
              <h2>查询展示</h2>
              <p>按统计周期筛选当前数据源专用表中的明细。</p>
            </div>
            <div className="da-filters">
              <label>
                开始
                <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              </label>
              <label>
                结束
                <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
              </label>
              <button type="button" className="da-btn" onClick={runQuery} disabled={querying}>
                {querying ? '查询中…' : '查询'}
              </button>
              <button
                type="button"
                className="da-btn da-btn--ghost"
                onClick={() => {
                  setStartDate('');
                  setEndDate('');
                  loadQuery({ code: sourceCode }).catch((e: Error) => setError(e.message));
                }}
                disabled={querying}
              >
                重置
              </button>
            </div>
          </div>

          <div className="da-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>日期</th>
                  {queryColumns.map((c) => (
                    <th key={c.key}>{c.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {displayRows.map((row, idx) => (
                  <tr
                    key={
                      row.is_total
                        ? 'total'
                        : `${row.business_date}-${row.payload?.优化师 || row.payload?.rn || idx}`
                    }
                    className={row.is_total ? 'da-row-total' : undefined}
                  >
                    <td>{row.is_total ? 'Total' : row.business_date || '—'}</td>
                    {queryColumns.map((c) => (
                      <td key={c.key} className={c.bar ? 'da-td-metric' : undefined}>
                        {metricCell(row, c)}
                      </td>
                    ))}
                  </tr>
                ))}
                {!displayRows.length && (
                  <tr>
                    <td colSpan={queryColumns.length + 1} className="da-empty-cell">
                      暂无数据。请先同步，或放宽日期条件后查询。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <p className="da-foot">
            {items.length
              ? `明细 ${items.length} 条 · 首行为当前筛选汇总`
              : '暂无明细'}
            {' · '}
            {sourceCode} → {meta?.fact_table || '—'}
          </p>
        </section>
      )}
    </main>
  );
}
