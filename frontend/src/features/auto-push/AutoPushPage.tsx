import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  autoPushApi,
  type AutoPushMeta,
  type AutoPushRun,
  type AutoPushSource,
  type PushOpts,
} from '../../api/autoPush';
import { dataAnalysisApi } from '../../api/dataAnalysis';
import SchedulePicker, { describeCron } from '../../components/SchedulePicker';
import './auto-push.css';

type Tab = 'rule' | 'preview' | 'runs';

function statusTone(status?: string | null) {
  if (status === 'success' || status === 'dry_run') return 'ok';
  if (status === 'failed' || status === 'partial') return 'bad';
  return 'mute';
}

function parseRecipients(text: string) {
  return text
    .split(/[\n,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);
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
  const [pushAll, setPushAll] = useState(false);
  const [receiveIdType, setReceiveIdType] = useState('email');
  const [configRecipients, setConfigRecipients] = useState<string[]>([]);
  const [editSourceOpen, setEditSourceOpen] = useState(false);
  const [editName, setEditName] = useState('');
  const [editUrl, setEditUrl] = useState('');
  const [message, setMessage] = useState('');
  const [previewRows, setPreviewRows] = useState<number | null>(null);
  const [previewFilterTip, setPreviewFilterTip] = useState('');
  const [summary, setSummary] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const recipientList = useMemo(() => parseRecipients(recipientsText), [recipientsText]);

  const activeSource = useMemo(
    () => sources.find((s) => s.code === sourceCode) || null,
    [sources, sourceCode],
  );

  const displayRuleName = `${activeSource?.name || sourceCode} · 日推`;

  function fillSourceEditor(src: AutoPushSource | null) {
    if (!src) return;
    setEditName(src.name || src.code);
    setEditUrl(String(src.dashboard_url || ''));
  }

  function selectSource(code: string) {
    setSourceCode(code);
    const src = sources.find((s) => s.code === code) || null;
    fillSourceEditor(src);
  }

  function currentOpts(): PushOpts {
    return {
      source_code: sourceCode,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      top_n: pushAll ? 0 : Math.max(1, Math.min(500, Number(topN) || 20)),
      recipients: recipientList,
      receive_id_type: receiveIdType,
    };
  }

  async function refresh() {
    const [m, r, s] = await Promise.all([
      autoPushApi.meta(),
      autoPushApi.runs(15),
      autoPushApi.getSettings(),
    ]);
    setMeta(m);
    const list = m.sources || [];
    setSources(list);
    setRuns(r.items || []);
    setRecipientsText((m.recipients || []).join('\n'));
    setCron(m.push_cron || '30 8 * * *');
    setEnabled(m.enabled !== false);
    const storedTop = Number(m.top_n ?? 20);
    if (storedTop === 0) {
      setPushAll(true);
      setTopN(20);
    } else {
      setPushAll(false);
      setTopN(storedTop || 20);
    }
    setReceiveIdType(m.receive_id_type || 'email');
    const nextCode = m.source_code || list[0]?.code || 'satori_dash_135';
    setSourceCode(nextCode);
    setStartDate(m.filter_start_date || '');
    setEndDate(m.filter_end_date || '');
    setConfigRecipients(s.default_recipients || []);
    fillSourceEditor(list.find((x) => x.code === nextCode) || list[0] || null);
  }

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
  }, []);

  async function save() {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const clearDates = !startDate && !endDate;
      await autoPushApi.updateRule(meta?.default_rule || 'daily_drama_summary', {
        recipients: recipientList,
        push_cron: cron.trim(),
        enabled,
        top_n: pushAll ? 0 : Math.max(1, Math.min(500, Number(topN) || 20)),
        source_code: sourceCode,
        receive_id_type: receiveIdType,
        filter_start_date: clearDates ? undefined : startDate || '',
        filter_end_date: clearDates ? undefined : endDate || '',
        clear_date_filter: clearDates,
      });
      setSummary('规则已保存');
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败');
    } finally {
      setLoading(false);
    }
  }

  async function saveSource() {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      await dataAnalysisApi.updateSource(sourceCode, {
        name: editName.trim(),
        dashboard_url: editUrl.trim(),
      });
      // 若当前规则已绑此源，顺带刷新规则显示名
      if (meta?.source_code === sourceCode) {
        await autoPushApi.updateRule(meta?.default_rule || 'daily_drama_summary', {
          source_code: sourceCode,
        });
      }
      await refresh();
      setSummary(`数据源 ${sourceCode} 已更新`);
      setEditSourceOpen(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存数据源失败');
    } finally {
      setLoading(false);
    }
  }

  async function importFromConfig() {
    setError('');
    setSummary('');
    try {
      const s = await autoPushApi.getSettings();
      const list = s.default_recipients || [];
      setConfigRecipients(list);
      if (!list.length) {
        setError('模块配置里还没有默认接收人');
        return;
      }
      setRecipientsText(list.join('\n'));
      if (s.default_receive_id_type) setReceiveIdType(s.default_receive_id_type);
      setSummary(`已导入 ${list.length} 人（记得保存规则）`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '导入失败');
    }
  }

  async function saveRecipientsToConfig() {
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const s = await autoPushApi.updateSettings({
        default_receive_id_type: receiveIdType,
        default_recipients: recipientList,
      });
      setConfigRecipients(s.default_recipients || recipientList);
      setSummary(`已写入模块配置 · ${recipientList.length} 人`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '写入配置失败');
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
        f?.push_all || (f?.top_n === 0) || pushAll ? '全部推送' : `Top ${f?.top_n ?? topN}`,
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
      setError('请先填写接收人，或从配置导入');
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

  const nextRunLabel = useMemo(() => {
    const raw = meta?.schedule?.next_run_at;
    if (!raw || !enabled) return null;
    try {
      const d = new Date(raw);
      if (Number.isNaN(d.getTime())) return raw;
      return d.toLocaleString('zh-CN', { hour12: false });
    } catch {
      return raw;
    }
  }, [meta?.schedule?.next_run_at, enabled]);

  return (
    <main className="ap-page">
      <header className="ap-hero">
        <div>
          <h1>自动推送</h1>
          {(meta?.last_status === 'failed' || meta?.last_status === 'partial') && (
            <p className="ap-meta-line">
              <span className="ap-dot ap-dot--bad" />
              <span className="ap-tone ap-tone--bad">{meta.last_status}</span>
              {meta.last_push_at ? (
                <>
                  <span className="ap-sep">·</span>
                  {meta.last_push_at}
                </>
              ) : null}
            </p>
          )}
        </div>
        <Link className="ap-cfg-btn" to="/automation/auto-push/settings">
          模块配置
        </Link>
      </header>

      <div className="ap-toolbar">
        <nav className="ap-tabs" aria-label="分区">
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
              className={tab === id ? 'is-on' : ''}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </nav>
        {(tab === 'rule' || tab === 'preview') && (
          <div className="ap-toolbar-actions">
            {tab === 'rule' && (
              <>
                <button type="button" className="ap-act ap-act--soft" onClick={save} disabled={loading}>
                  保存规则
                </button>
                <button type="button" className="ap-act ap-act--soft" onClick={preview} disabled={loading}>
                  预览
                </button>
                <button type="button" className="ap-act ap-act--soft" onClick={() => run(true)} disabled={loading}>
                  试跑
                </button>
              </>
            )}
            {tab === 'preview' && (
              <button type="button" className="ap-act ap-act--soft" onClick={preview} disabled={loading}>
                {loading ? '生成中…' : '重新预览'}
              </button>
            )}
            <button
              type="button"
              className="ap-act ap-act--main"
              onClick={() => run(false)}
              disabled={loading || (tab === 'preview' && !message)}
            >
              {tab === 'preview' ? '按此推送' : loading ? '处理中…' : '立即推送'}
            </button>
          </div>
        )}
      </div>

      {(error || summary) && (
        <div className={`ap-flash ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      {tab === 'rule' && (
        <section className="ap-block">
          <div className="ap-block-top">
            <div>
              <h2>{displayRuleName}</h2>
              <p>
                编码 {meta?.default_rule || 'daily_drama_summary'}
                <span className="ap-sep">·</span>
                事实表 {activeSource?.fact_table || '—'}
                <span className="ap-sep">·</span>
                库内 {activeSource?.last_row_count ?? '—'} 行
                {activeSource?.last_status ? `（${activeSource.last_status}）` : ''}
              </p>
            </div>
          </div>

          <div className="ap-section">
            <h3>数据源</h3>
            <div className="ap-source-list" role="listbox" aria-label="数据源">
              {sources.map((s) => {
                const on = s.code === sourceCode;
                return (
                  <button
                    key={s.code}
                    type="button"
                    role="option"
                    aria-selected={on}
                    className={`ap-source-card${on ? ' is-on' : ''}`}
                    onClick={() => selectSource(s.code)}
                  >
                    <strong>{s.name || s.code}</strong>
                    <span>
                      {s.fact_table || s.code}
                      {s.last_row_count != null ? ` · ${s.last_row_count} 行` : ''}
                    </span>
                  </button>
                );
              })}
            </div>
            <div className="ap-source-foot">
              <button
                type="button"
                className="ap-act ap-act--soft"
                onClick={() => {
                  fillSourceEditor(activeSource);
                  setEditSourceOpen((v) => !v);
                }}
              >
                {editSourceOpen ? '收起' : '自定义此源'}
              </button>
              <Link className="ap-act ap-act--soft" to="/tools/data-analysis">
                数据分析
              </Link>
            </div>

            {editSourceOpen && (
              <div className="ap-source-edit">
                <p className="ap-footnote">
                  可改显示名称与看板 URL（编码 / 事实表固定）。保存后立即生效。
                </p>
                <div className="ap-grid ap-grid--2">
                  <label className="ap-field">
                    <span>显示名称</span>
                    <input value={editName} onChange={(e) => setEditName(e.target.value)} />
                  </label>
                  <label className="ap-field ap-field--code">
                    <span>编码（只读）</span>
                    <input value={sourceCode} disabled />
                  </label>
                </div>
                <label className="ap-field">
                  <span>看板 URL</span>
                  <textarea
                    rows={3}
                    value={editUrl}
                    onChange={(e) => setEditUrl(e.target.value)}
                    placeholder="https://satori-bi.../dashboard_group/.../..."
                  />
                </label>
                <div className="ap-source-edit-actions">
                  <button type="button" className="ap-act ap-act--soft" onClick={saveSource} disabled={loading}>
                    保存数据源
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="ap-section">
            <div className="ap-section-label">
              <div>
                <h3>定时推送</h3>
                <p className="ap-footnote" style={{ marginTop: 4 }}>
                  {enabled
                    ? meta?.schedule?.registered
                      ? `已注册调度（Asia/Shanghai）${nextRunLabel ? ` · 下次 ${nextRunLabel}` : ''}`
                      : '已开启，保存规则后才会写入调度器'
                    : '关闭后只保留手动预览 / 试跑 / 立即推送'}
                </p>
              </div>
              <label className="ap-toggle">
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                />
                启用定时
              </label>
            </div>
            <div className="ap-grid ap-grid--sched">
              <div className="ap-field ap-field--span">
                <SchedulePicker value={cron} onChange={setCron} disabled={!enabled} />
              </div>
              <div className="ap-field ap-field--push-mode">
                <span>推送条数</span>
                <div className="ap-mode-row">
                  <div className="ap-mode-seg" role="group" aria-label="推送条数模式">
                    <button
                      type="button"
                      className={`ap-mode-btn${!pushAll ? ' is-on' : ''}`}
                      onClick={() => setPushAll(false)}
                    >
                      Top N
                    </button>
                    <button
                      type="button"
                      className={`ap-mode-btn${pushAll ? ' is-on' : ''}`}
                      onClick={() => setPushAll(true)}
                    >
                      全部推送
                    </button>
                  </div>
                  <input
                    type="number"
                    min={1}
                    max={500}
                    value={topN}
                    disabled={pushAll}
                    aria-label="Top N"
                    onChange={(e) => setTopN(Number(e.target.value))}
                  />
                </div>
                <p className="ap-footnote" style={{ marginTop: 6 }}>
                  {pushAll
                    ? '按当前日期筛选推送全部行（上限 2000）'
                    : '只推送排序后的前 N 行（1–500）'}
                </p>
              </div>
              <label className="ap-field">
                <span>接收人标识</span>
                <select value={receiveIdType} onChange={(e) => setReceiveIdType(e.target.value)}>
                  <option value="email">企业邮箱 email</option>
                  <option value="open_id">open_id</option>
                  <option value="user_id">user_id</option>
                  <option value="chat_id">chat_id（群）</option>
                </select>
              </label>
            </div>
            <p className="ap-footnote">
              改频率 / 时间 / 开关后请点「保存规则」生效
              {enabled ? ` · 当前 ${describeCron(cron)}` : ''}。
            </p>
            <div className="ap-field" style={{ marginTop: 12 }}>
              <span>数据区间（可选，留空=不限）</span>
              <div className="ap-range">
                <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
                <span>至</span>
                <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
                <button
                  type="button"
                  className="ap-act ap-act--text"
                  onClick={() => {
                    setStartDate('');
                    setEndDate('');
                  }}
                >
                  清空
                </button>
              </div>
            </div>
          </div>

          <div className="ap-section">
            <div className="ap-section-label">
              <div>
                <h3>接收人</h3>
                <p className="ap-footnote" style={{ marginTop: 4 }}>
                  {receiveIdType === 'email'
                    ? '每行一个企业邮箱'
                    : `每行一个 ${receiveIdType}`}
                  {configRecipients.length ? ` · 配置中 ${configRecipients.length} 人` : ''}
                </p>
              </div>
              <div className="ap-section-tools">
                <button type="button" className="ap-act ap-act--soft" onClick={importFromConfig} disabled={loading}>
                  从配置导入
                </button>
                <button
                  type="button"
                  className="ap-act ap-act--soft"
                  onClick={saveRecipientsToConfig}
                  disabled={loading || !recipientList.length}
                >
                  写入配置
                </button>
              </div>
            </div>
            <textarea
              className="ap-textarea"
              rows={5}
              value={recipientsText}
              onChange={(e) => setRecipientsText(e.target.value)}
              placeholder="name@company.com"
            />
            <p className="ap-footnote">
              预览 / 试跑 / 推送用当前填写；「保存规则」后定时任务才按库内规则跑。
            </p>
          </div>
        </section>
      )}

      {tab === 'preview' && (
        <section className="ap-block">
          <div className="ap-block-top">
            <div>
              <h2>消息预览</h2>
              <p>
                {previewRows != null
                  ? `${previewFilterTip || '当前筛选'} · ${previewRows} 行`
                  : '生成后确认再推送'}
              </p>
            </div>
          </div>
          {message ? <pre className="ap-pre">{message}</pre> : <p className="ap-empty">还没有预览内容</p>}
        </section>
      )}

      {tab === 'runs' && (
        <section className="ap-block">
          <div className="ap-block-top">
            <div>
              <h2>推送记录</h2>
              <p>最近手动 / 定时 / 试跑</p>
            </div>
          </div>
          <div className="ap-table-wrap">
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
                      <span className={`ap-chip ap-chip--${statusTone(r.status)}`}>
                        {r.status || '—'}
                      </span>
                    </td>
                    <td>{r.recipient_count ?? '—'}</td>
                    <td className="ap-msg">
                      {r.error_summary ? `失败：${r.error_summary}` : r.message_preview || '—'}
                    </td>
                  </tr>
                ))}
                {!runs.length && (
                  <tr>
                    <td colSpan={4} className="ap-empty">
                      暂无记录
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
