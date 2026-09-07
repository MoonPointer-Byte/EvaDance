import { useEffect, useMemo, useState } from 'react';
import {
  schedulerApi,
  type PlatformJob,
  type SchedulerJob,
} from '../../api/scheduler';
import SchedulePicker, { describeCron } from '../../components/SchedulePicker';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import '../module-settings/module-settings.css';
import './scheduler.css';

export default function SchedulerPage() {
  const [jobs, setJobs] = useState<SchedulerJob[]>([]);
  const [platformJobs, setPlatformJobs] = useState<PlatformJob[]>([]);
  const [pipelines, setPipelines] = useState<{ kind: string; label: string }[]>([]);
  const [code, setCode] = useState('daily_da_sync');
  const [name, setName] = useState('每日数据分析同步');
  const [kind, setKind] = useState('data_analysis.sync');
  const [cron, setCron] = useState('0 8 * * *');
  const [enabled, setEnabled] = useState(true);
  const [sourceCode, setSourceCode] = useState('satori_dash_135');
  const [ruleCode, setRuleCode] = useState('daily_drama_summary');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState('');

  async function refresh() {
    const m = await schedulerApi.meta();
    setJobs(m.jobs || []);
    setPlatformJobs(m.platform_jobs || []);
    setPipelines(m.pipelines || []);
  }

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
  }, []);

  const args = useMemo(() => {
    if (kind === 'data_analysis.sync') return { source_code: sourceCode.trim() };
    if (kind === 'auto_push.run') return { rule_code: ruleCode.trim() };
    return {};
  }, [kind, sourceCode, ruleCode]);

  function fillEditor(job: SchedulerJob) {
    setCode(job.code);
    setName(job.name || job.code);
    setKind(job.pipeline_kind || 'heartbeat');
    setCron(job.cron_expr || '0 8 * * *');
    setEnabled(job.enabled !== false);
    const a = job.args || {};
    if (typeof a.source_code === 'string') setSourceCode(a.source_code);
    if (typeof a.rule_code === 'string') setRuleCode(a.rule_code);
  }

  async function save() {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await schedulerApi.upsertJob({
        code: code.trim(),
        name: name.trim(),
        pipeline_kind: kind,
        cron_expr: cron.trim(),
        enabled,
        args,
      });
      setSummary(r.summary || '已保存');
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败');
    } finally {
      setLoading(false);
    }
  }

  async function runNow(jobCode: string) {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await schedulerApi.runNow(jobCode);
      setSummary(r.summary || '已执行');
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : '执行失败');
    } finally {
      setLoading(false);
    }
  }

  async function remove(jobCode: string) {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await schedulerApi.deleteJob(jobCode);
      setSummary(r.summary || '已删除');
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : '删除失败');
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="sch-page">
      <header className="sch-hero">
        <div>
          <div className="ap-title-row">
            <h1>定时任务调度</h1>
            <SettingsNavLink to="/automation/scheduler/settings" />
          </div>
          <p className="sch-sub">用 Cron 调度数据分析同步、自动推送等流水线；也可查看平台已注册任务</p>
        </div>
      </header>

      {(error || summary) && (
        <div className={`sch-flash ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      <section className="sch-block">
        <div className="sch-block-top">
          <div>
            <h2>自定义任务</h2>
            <p>保存后写入调度器；关闭启用则移除对应 job</p>
          </div>
          <label className="sch-toggle">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            启用
          </label>
        </div>

        <div className="sch-grid">
          <label className="sch-field">
            <span>编码</span>
            <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="daily_da_sync" />
          </label>
          <label className="sch-field">
            <span>名称</span>
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="sch-field">
            <span>流水线</span>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {(pipelines.length
                ? pipelines
                : [
                    { kind: 'heartbeat', label: '心跳' },
                    { kind: 'data_analysis.sync', label: '数据分析同步' },
                    { kind: 'auto_push.run', label: '自动推送' },
                  ]
              ).map((p) => (
                <option key={p.kind} value={p.kind}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          {kind === 'data_analysis.sync' && (
            <label className="sch-field">
              <span>数据源编码</span>
              <input value={sourceCode} onChange={(e) => setSourceCode(e.target.value)} />
            </label>
          )}
          {kind === 'auto_push.run' && (
            <label className="sch-field">
              <span>推送规则编码</span>
              <input value={ruleCode} onChange={(e) => setRuleCode(e.target.value)} />
            </label>
          )}
        </div>

        <div className="sch-schedule">
          <SchedulePicker value={cron} onChange={setCron} disabled={!enabled} />
        </div>

        <div className="sch-toolbar">
          <button type="button" className="sch-btn" onClick={save} disabled={loading || !code.trim()}>
            {loading ? '处理中…' : '保存任务'}
          </button>
        </div>
      </section>

      <section className="sch-block">
        <div className="sch-block-top">
          <div>
            <h2>已保存任务</h2>
            <p>{jobs.length} 条</p>
          </div>
        </div>
        <div className="sch-table-wrap">
          <table>
            <thead>
              <tr>
                <th>名称</th>
                <th>流水线</th>
                <th>定时</th>
                <th>状态</th>
                <th>上次</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.code}>
                  <td>
                    <button type="button" className="sch-link" onClick={() => fillEditor(j)}>
                      {j.name || j.code}
                    </button>
                    <div className="sch-muted">{j.code}</div>
                  </td>
                  <td>{j.pipeline_kind}</td>
                  <td>{describeCron(j.cron_expr || '')}</td>
                  <td>{j.enabled === false ? '关闭' : j.last_status || '就绪'}</td>
                  <td>{j.last_run_at || '—'}</td>
                  <td className="sch-actions">
                    <button type="button" className="sch-btn sch-btn--ghost" onClick={() => runNow(j.code)} disabled={loading}>
                      立即执行
                    </button>
                    <button type="button" className="sch-btn sch-btn--ghost" onClick={() => remove(j.code)} disabled={loading}>
                      删除
                    </button>
                  </td>
                </tr>
              ))}
              {!jobs.length && (
                <tr>
                  <td colSpan={6} className="sch-empty">
                    暂无自定义任务
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="sch-block">
        <div className="sch-block-top">
          <div>
            <h2>平台已注册 Job</h2>
            <p>含数据分析同步、自动推送等模块注册的调度</p>
          </div>
        </div>
        <div className="sch-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Job ID</th>
                <th>触发器</th>
                <th>下次执行</th>
              </tr>
            </thead>
            <tbody>
              {platformJobs.map((j) => (
                <tr key={j.job_id}>
                  <td>{j.job_id}</td>
                  <td className="sch-muted">{j.trigger || '—'}</td>
                  <td>
                    {j.next_run_at
                      ? new Date(j.next_run_at).toLocaleString('zh-CN', { hour12: false })
                      : '—'}
                  </td>
                </tr>
              ))}
              {!platformJobs.length && (
                <tr>
                  <td colSpan={3} className="sch-empty">
                    暂无已注册 job（后端启动后会加载）
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}
