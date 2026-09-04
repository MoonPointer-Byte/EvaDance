import { useEffect, useMemo, useState } from 'react';
import {
  autoPushApi,
  type AutoPushMeta,
  type AutoPushRun,
  type AutoPushSource,
  type PushOpts,
} from '../../api/autoPush';
import '../data-analysis/data-analysis.css';
import './auto-push.css';

type Tab = 'rule' | 'preview' | 'runs';

function statusTone(status?: string | null) {
  if (status === 'success' || status === 'dry_run') return 'ok';
  if (status === 'failed' || status === 'partial') return 'bad';
  return 'muted';
}

export default function AutoPushPage() {
  const [tab, setTab] = useState<Tab>('rule');
  const [meta, setMeta] = useState<AutoPushMeta | null>(null);
  const [sources, setSources] = useState<AutoPushSource[]>([]);
  const [runs, setRuns] = useState<AutoPushRun[]>([]);
  const [sourceCode, setSourceCode] = useState('satori_dash_135');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [recipientsText, setRecipientsText] = useState('');
  const [cron, setCron] = useState('30 8 * * *');
  const [enabled, setEnabled] = useState(true);
  const [topN, setTopN] = useState(20);
  const [receiveIdType, setReceiveIdType] = useState('email');
  const [message, setMessage] = useState('');
  const [previewRows, setPreviewRows] = useState<number | null>(null);
  const [previewFilterTip, setPreviewFilterTip] = useState('');
  const [summary, setSummary] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const recipientList = useMemo(
    () =>
      recipientsText
        .split(/[\n,;]+/)
        .map((s) => s.trim())
        .filter(Boolean),
    [recipientsText],
  );

  const recipientCount = useMemo(() => recipientList.length, [recipientList]);

  const activeSource = useMemo(
    () => sources.find((s) => s.code === sourceCode) || null,
    [sources, sourceCode],
  );

  function currentOpts(): PushOpts {
    return {
      source_code: sourceCode,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      top_n: Math.max(1, Math.min(500, Number(topN) || 20)),
      recipients: recipientList,
      receive_id_type: receiveIdType,
    };
  }

  async function refresh() {
    const [m, r] = await Promise.all([autoPushApi.meta(), autoPushApi.runs(15)]);
    setMeta(m);
    setSources(m.sources || []);
    setRuns(r.items || []);
    setRecipientsText((m.recipients || []).join('\n'));
    setCron(m.push_cron || '30 8 * * *');
    setEnabled(m.enabled !== false);
    setTopN(Number(m.top_n || 20));
    setReceiveIdType(m.receive_id_type || 'email');
    setSourceCode(m.source_code || 'satori_dash_135');
    setStartDate(m.filter_start_date || '');
    setEndDate(m.filter_end_date || '');
  }

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
  }, []);

  async function save() {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const recipients = recipientsText
        .split(/[\n,;]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const clearDates = !startDate && !endDate;
      await autoPushApi.updateRule(meta?.default_rule || 'daily_drama_summary', {
        recipients,
        push_cron: cron.trim(),
        enabled,
        top_n: Math.max(1, Math.min(500, Number(topN) || 20)),
        source_code: sourceCode,
        receive_id_type: receiveIdType,
        filter_start_date: clearDates ? undefined : startDate || '',
        filter_end_date: clearDates ? undefined : endDate || '',
        clear_date_filter: clearDates,
      });
      setSummary('规则已保存（含数据源与筛选）');
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败');
    } finally {
      setLoading(false);
    }
  }

  async function preview() {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await autoPushApi.preview(currentOpts());
      setMessage(r.message || '');
      setPreviewRows(r.row_count ?? null);
      const f = r.filters;
      const tip = [
        r.source_code || sourceCode,
        f?.start || f?.end ? `${f?.start || '…'} ~ ${f?.end || '…'}` : '不限日期',
        `Top ${f?.top_n ?? topN}`,
      ].join(' · ');
      setPreviewFilterTip(tip);
      setSummary(`预览完成 · ${r.row_count ?? 0} 行`);
      setTab('preview');
    } catch (e) {
      setError(e instanceof Error ? e.message : '预览失败');
    } finally {
      setLoading(false);
    }
  }

  async function run(dry: boolean) {
    if (!recipientList.length) {
      setError('请先填写接收人邮箱（每行一个），再推送');
      setTab('rule');
      return;
    }
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await autoPushApi.run(dry, currentOpts());
      setSummary(r.summary || (dry ? '试跑完成' : '推送完成'));
      if (!r.ok && r.summary) setError(r.summary);
      if (r.message) {
        setMessage(r.message);
        setPreviewRows(r.row_count ?? null);
        if (dry) setTab('preview');
      }
      await refresh();
      if (!dry) setTab('runs');
    } catch (e) {
      setError(e instanceof Error ? e.message : '推送失败');
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="da-shell ap-shell">
      <header className="da-head">
        <div>
          <p className="da-kicker">Automation · Feishu</p>
          <h1>自动推送</h1>
          <p className="da-sub">
            自选数据分析源与日期区间，按 Top N 生成摘要后推送到飞书。
          </p>
        </div>
        <div className="da-head-meta">
          <span className={`da-pill da-pill--${enabled ? 'ok' : 'muted'}`}>
            {enabled ? '已启用' : '已停用'}
          </span>
          <span className={`da-pill da-pill--${statusTone(meta?.last_status)}`}>
            {meta?.last_status || '未推送'}
          </span>
          <span className="da-pill muted">{sourceCode}</span>
          <span className="da-pill muted">Top {topN}</span>
          <span className="da-pill muted">{recipientCount} 人</span>
        </div>
      </header>

      <nav className="da-tabs" aria-label="自动推送分区">
        {(
          [
            ['rule', '推送规则'],
            ['preview', '消息预览'],
            ['runs', '推送记录'],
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
        <div className={`da-banner ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      {tab === 'rule' && (
        <section className="da-section da-enter">
          <div className="da-section-title row">
            <div>
              <h2>{meta?.name || '推送规则'}</h2>
              <p>
                规则 {meta?.default_rule || '—'} · 当前表 {activeSource?.fact_table || '—'}
              </p>
            </div>
            <div className="da-toolbar">
              <button type="button" className="da-btn" onClick={save} disabled={loading}>
                {loading ? '处理中…' : '保存规则'}
              </button>
              <button type="button" className="da-btn da-btn--ghost" onClick={preview} disabled={loading}>
                预览消息
              </button>
              <button
                type="button"
                className="da-btn da-btn--ghost"
                onClick={() => run(true)}
                disabled={loading}
              >
                试跑
              </button>
              <button type="button" className="da-btn" onClick={() => run(false)} disabled={loading}>
                立即推送
              </button>
            </div>
          </div>

          <div className="da-sync-grid ap-stat-grid">
            <div className="da-stat">
              <span>数据源</span>
              <strong>{activeSource?.name || sourceCode}</strong>
            </div>
            <div className="da-stat">
              <span>筛选区间</span>
              <strong>
                {startDate || endDate ? `${startDate || '…'} ~ ${endDate || '…'}` : '不限'}
              </strong>
            </div>
            <div className="da-stat">
              <span>上次推送</span>
              <strong>{meta?.last_push_at || '—'}</strong>
            </div>
            <div className="da-stat">
              <span>库内行数</span>
              <strong>{activeSource?.last_row_count ?? '—'}</strong>
            </div>
          </div>

          <div className="ap-form">
            <label className="da-check ap-enable">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
              />
              启用定时推送（关闭后只保留手动推送）
            </label>

            <div className="ap-form-grid ap-form-grid--3">
              <div className="da-form-row">
                <label htmlFor="ap-source">数据源</label>
                <select
                  id="ap-source"
                  value={sourceCode}
                  onChange={(e) => setSourceCode(e.target.value)}
                >
                  {sources.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.name || s.code}
                    </option>
                  ))}
                </select>
              </div>
              <div className="da-form-row">
                <label htmlFor="ap-cron">Cron（分 时 日 月 周）</label>
                <input
                  id="ap-cron"
                  value={cron}
                  onChange={(e) => setCron(e.target.value)}
                  placeholder="30 8 * * *"
                />
              </div>
              <div className="da-form-row">
                <label htmlFor="ap-topn">推送条数 Top N</label>
                <input
                  id="ap-topn"
                  type="number"
                  min={1}
                  max={500}
                  value={topN}
                  onChange={(e) => setTopN(Number(e.target.value))}
                />
              </div>
            </div>

            <div className="ap-form-grid">
              <div className="da-form-row">
                <label htmlFor="ap-id-type">接收人标识类型</label>
                <select
                  id="ap-id-type"
                  value={receiveIdType}
                  onChange={(e) => setReceiveIdType(e.target.value)}
                >
                  <option value="email">企业邮箱 email（推荐，无 open_id 时用这个）</option>
                  <option value="open_id">open_id（ou_ 开头）</option>
                  <option value="user_id">user_id</option>
                  <option value="chat_id">chat_id（群）</option>
                </select>
              </div>
              <div className="da-form-row">
                <label>当前类型说明</label>
                <p className="da-form-hint" style={{ marginTop: 10 }}>
                  {receiveIdType === 'email'
                    ? '每行填飞书绑定的企业邮箱，需与租户内账号一致。'
                    : receiveIdType === 'open_id'
                      ? '每行填 ou_ 开头的 open_id。'
                      : receiveIdType === 'chat_id'
                        ? '每行填群 chat_id，消息发到群。'
                        : '每行填飞书 user_id。'}
                </p>
              </div>
            </div>

            <div className="ap-form-grid">
              <div className="da-form-row">
                <label htmlFor="ap-start">数据开始日期（可选）</label>
                <input
                  id="ap-start"
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                />
              </div>
              <div className="da-form-row">
                <label htmlFor="ap-end">数据结束日期（可选）</label>
                <div className="ap-date-end">
                  <input
                    id="ap-end"
                    type="date"
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                  />
                  <button
                    type="button"
                    className="da-btn da-btn--ghost"
                    onClick={() => {
                      setStartDate('');
                      setEndDate('');
                    }}
                  >
                    清空日期
                  </button>
                </div>
              </div>
            </div>

            <div className="da-form-row">
              <label htmlFor="ap-recipients">
                接收人（每行一个
                {receiveIdType === 'email'
                  ? '邮箱'
                  : receiveIdType === 'open_id'
                    ? 'open_id'
                    : receiveIdType}
                ，需飞书应用开通发消息权限）
              </label>
              <textarea
                id="ap-recipients"
                rows={6}
                value={recipientsText}
                onChange={(e) => setRecipientsText(e.target.value)}
                placeholder={
                  receiveIdType === 'email'
                    ? 'name@company.com\nother@company.com'
                    : receiveIdType === 'open_id'
                      ? 'ou_xxxxxxxx\nou_yyyyyyyy'
                      : receiveIdType === 'chat_id'
                        ? 'oc_xxxxxxxx'
                        : 'user_id_xxx'
                }
              />
            </div>
            <p className="da-form-hint">
              预览 / 试跑 / 推送会使用上方当前填写的内容（含接收人与标识类型，不必先保存）；保存后定时任务才会按库里的规则执行。
            </p>
          </div>
        </section>
      )}

      {tab === 'preview' && (
        <section className="da-section da-enter">
          <div className="da-section-title row">
            <div>
              <h2>消息预览</h2>
              <p>
                {previewRows != null
                  ? `${previewFilterTip || '当前筛选'} · ${previewRows} 行`
                  : '生成后可检查文案，再决定是否推送'}
              </p>
            </div>
            <div className="da-toolbar">
              <button type="button" className="da-btn" onClick={preview} disabled={loading}>
                {loading ? '生成中…' : '重新预览'}
              </button>
              <button
                type="button"
                className="da-btn da-btn--ghost"
                onClick={() => run(false)}
                disabled={loading || !message}
              >
                按此内容推送
              </button>
            </div>
          </div>

          <div className="ap-preview">
            {message ? (
              <pre>{message}</pre>
            ) : (
              <p className="da-empty">还没有预览内容。到「推送规则」点预览，或点上方重新预览。</p>
            )}
          </div>
        </section>
      )}

      {tab === 'runs' && (
        <section className="da-section da-enter">
          <div className="da-section-title">
            <h2>推送记录</h2>
            <p>最近手动 / 定时推送与试跑留痕。</p>
          </div>

          <div className="da-table-wrap ap-runs">
            <table>
              <thead>
                <tr>
                  <th>时间</th>
                  <th>状态</th>
                  <th>人数</th>
                  <th>摘要</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={String(r.id)}>
                    <td>{String(r.started_at || '—')}</td>
                    <td>
                      <span className={`da-pill da-pill--${statusTone(r.status)}`}>
                        {r.status || '—'}
                      </span>
                    </td>
                    <td>{r.recipient_count ?? '—'}</td>
                    <td className="ap-run-msg">
                      {r.error_summary
                        ? `失败原因：${r.error_summary}`
                        : r.message_preview || '—'}
                    </td>
                  </tr>
                ))}
                {!runs.length && (
                  <tr>
                    <td colSpan={4} className="da-empty-cell">
                      暂无推送记录。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
