import { useEffect, useMemo, useState } from 'react';
import { nativeAllocationApi, type NativeAllocationMeta, type NativeDryRunResult } from '../../api/nativeAllocation';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import './native-allocation.css';

function iso(date: Date) {
  return date.toISOString().slice(0, 10);
}

function lastWeek() {
  const today = new Date();
  const day = (today.getDay() + 6) % 7;
  const end = new Date(today);
  end.setDate(today.getDate() - day - 1);
  const start = new Date(end);
  start.setDate(end.getDate() - 6);
  return { start: iso(start), end: iso(end) };
}

const defaults = lastWeek();

export default function NativeAllocationPage() {
  const [meta, setMeta] = useState<NativeAllocationMeta | null>(null);
  const [result, setResult] = useState<NativeDryRunResult | null>(null);
  const [revenueStart, setRevenueStart] = useState(defaults.start);
  const [revenueEnd, setRevenueEnd] = useState(defaults.end);
  const [cumulativeStart, setCumulativeStart] = useState('2026-04-01');
  const [cumulativeEnd, setCumulativeEnd] = useState(iso(new Date()));
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    nativeAllocationApi.meta().then(setMeta).catch((e: Error) => setError(e.message));
  }, []);

  const connectionsReady = useMemo(
    () => meta && Object.values(meta.connections).every(Boolean),
    [meta],
  );

  async function runDryRun() {
    setLoading(true);
    setError('');
    try {
      setResult(await nativeAllocationApi.dryRun({
        revenue_start: revenueStart,
        revenue_end: revenueEnd,
        cumulative_start: cumulativeStart,
        cumulative_end: cumulativeEnd,
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : '运行失败');
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="native-page">
      <header className="native-hero">
        <div>
          <h1>端原生剧目分配</h1>
        </div>
        <div className="native-hero-aside">
          <SettingsNavLink to="/automation/native-allocation/settings" />
          <div className="native-safe-badge"><span />不会写入飞书</div>
        </div>
      </header>

      <section className="native-panel native-controls">
        <div className="native-panel-head">
          <div><h2>运行范围</h2><p>收入使用上一个完整周期，累计消耗用于区分两个资源池。凭证请在「模块配置」维护。</p></div>
          <button type="button" onClick={runDryRun} disabled={loading || !connectionsReady}>
            {loading ? '正在读取两个系统…' : '生成 dry-run 预览'}
          </button>
        </div>
        <div className="native-date-grid">
          <label>收入开始<input type="date" value={revenueStart} onChange={(e) => setRevenueStart(e.target.value)} /></label>
          <label>收入结束<input type="date" value={revenueEnd} onChange={(e) => setRevenueEnd(e.target.value)} /></label>
          <label>累计开始<input type="date" value={cumulativeStart} onChange={(e) => setCumulativeStart(e.target.value)} /></label>
          <label>累计结束<input type="date" value={cumulativeEnd} onChange={(e) => setCumulativeEnd(e.target.value)} /></label>
        </div>
        {meta && <div className="native-connections">
          {Object.entries(meta.connections).map(([name, ready]) => <span key={name} className={ready ? 'ready' : 'missing'}>{ready ? '●' : '○'} {name}</span>)}
          <span>人员快照 {meta.snapshot_date}</span>
        </div>}
        {error && <div className="native-error">{error}</div>}
      </section>

      <section className="native-rule-grid">
        <article><span className="native-rule-number">01</span><h3>比例池</h3><p>{meta?.rules.proportional || '消耗低于 10,000'}</p></article>
        <article><span className="native-rule-number">02</span><h3>均分池</h3><p>{meta?.rules.equal || '消耗达到 10,000'}</p></article>
        <article><span className="native-rule-number">03</span><h3>输出边界</h3><p>{meta?.rules.optimizer || '只生成组级建议'}</p></article>
      </section>

      {result && <>
        <section className="native-stats">
          <article><span>可参与分配</span><strong>{result.summary.eligible}</strong></article>
          <article><span>比例池</span><strong>{result.summary.proportional}</strong></article>
          <article><span>均分池</span><strong>{result.summary.equal}</strong></article>
          <article><span>无历史投放</span><strong>{result.summary.missing_history}</strong></article>
        </section>

        <section className="native-panel">
          <div className="native-panel-head"><div><h2>三组配额</h2><p>金额采用精确十进制计算；本页不选择具体优化师。</p></div><span className="native-run-tag">DRY RUN</span></div>
          <div className="native-groups">
            {result.groups.map((group) => <article key={group.group}>
              <div className="native-group-title"><h3>{group.group}</h3><strong>{group.total_quota}<small> 部</small></strong></div>
              <div className="native-share"><i style={{ width: `${Number(group.share) * 100}%` }} /></div>
              <dl><div><dt>收入占比</dt><dd>{(Number(group.share) * 100).toFixed(2)}%</dd></div><div><dt>比例池</dt><dd>{group.proportional_quota}</dd></div><div><dt>均分池</dt><dd>{group.equal_quota}</dd></div></dl>
              <p className="native-members">{group.members.join(' · ')}</p>
            </article>)}
          </div>
        </section>

        <section className="native-panel">
          <div className="native-panel-head"><div><h2>记录预览</h2><p>已分配记录不会重新进入配额；无历史数据按消耗 0 处理。</p></div><span>{result.rows.length} 条</span></div>
          <div className="native-table-wrap"><table><thead><tr><th>资产 code</th><th>drama_id</th><th>历史消耗</th><th>资源池</th><th>建议组</th><th>状态</th></tr></thead><tbody>
            {result.rows.slice(0, 100).map((row) => <tr key={row.record_id}><td>{row.asset_code || '—'}</td><td>{row.drama_id}</td><td>{row.has_history ? Number(row.cumulative_spend).toLocaleString() : '无历史数据'}</td><td><span className={`native-pool ${row.pool}`}>{row.pool === 'equal' ? '均分池' : '比例池'}</span></td><td>{row.suggested_group || '—'}</td><td>{row.already_assigned ? '已分配，跳过' : '仅预览'}</td></tr>)}
          </tbody></table></div>
        </section>
      </>}
    </main>
  );
}
