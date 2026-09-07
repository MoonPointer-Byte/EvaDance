import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import PageHeader from './PageHeader';
import AssignmentFilesPanel from './AssignmentFilesPanel';
import OptimizerMappingPanel from './OptimizerMappingPanel';
import SettingsNavLink from '../module-settings/SettingsNavLink';

interface CriteriaSection {
  id: string;
  title: string;
  description: string;
  rules: { name: string; weight: string; source: string; detail: string }[];
}

interface GroupRevenue {
  group: string;
  cost?: number;
  roas_percent?: number;
  revenue: number;
  share_percent: number;
  members: string[];
  member_details?: Array<{
    optimizer: string;
    cost: number;
    roas_percent: number;
    revenue: number;
  }>;
}

interface GroupQuota {
  group: string;
  revenue: number;
  share_percent: number;
  target_quota: number;
  already_assigned: number;
  remaining_quota: number;
  members: string[];
}

interface OptimizerWeight {
  optimizer: string;
  cost?: number;
  roas_percent?: number;
  revenue: number;
  share_percent: number;
}

interface OptimizerQuota {
  optimizer: string;
  revenue: number;
  share_percent: number;
  target_quota: number;
  already_assigned: number;
  remaining_quota: number;
}

interface FeishuFilterStats {
  total: number;
  matched: number;
  skipped_assigned: number;
  skipped_date: number;
  skipped_language: number;
  summary?: string;
  language?: string;
  assignment_date?: string;
}

interface Proposal {
  record_id: string;
  drama?: string;
  group?: string;
  group_members?: string[];
  fields_snapshot: Record<string, unknown>;
  suggested_optimizer: string;
  feishu_optimizer_display?: string;
  feishu_optimizer_open_id?: string;
  feishu_optimizer_open_ids?: string[];
  bi_optimizer_code?: string;
  reason: string;
  editable: boolean;
}

interface SkippedItem {
  record_id: string;
  drama?: string;
  group?: string;
  optimizer?: string;
  reason: string;
}

interface FieldBase {
  field_name: string;
  field_type: number;
  type_label: string;
  has_basis: boolean;
  modifiable: boolean;
  enabled: boolean;
  basis_type: string;
  basis_label: string;
  basis_source: string;
  basis_summary: string;
  basis_query: Record<string, unknown>;
  lock_record?: boolean;
}

interface FieldDetail {
  field: string;
  action: string;
  reason?: string;
  value?: string;
  basis?: {
    basis_type?: string;
    basis_label?: string;
    summary?: string;
    query?: Record<string, unknown>;
  } | null;
}

interface WritePreview {
  record_id: string;
  skip: boolean;
  fields_to_write: Record<string, unknown>;
  field_details: FieldDetail[];
  proposal?: { drama?: string; optimizer?: string; group?: string };
}

function formatLocalDate(d: Date) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function todayStr() {
  return formatLocalDate(new Date());
}

/** 与 app.py「上周」预设一致：最近一个完整自然周（周一至周日） */
function lastWeekRange() {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const weekdayMon0 = (today.getDay() + 6) % 7;
  const start = new Date(today);
  start.setDate(today.getDate() - weekdayMon0 - 7);
  const end = new Date(start);
  end.setDate(start.getDate() + 6);
  return { start: formatLocalDate(start), end: formatLocalDate(end) };
}

const DEFAULT_LAST_WEEK = lastWeekRange();

export default function AssignmentPage() {
  const [optimizerField, setOptimizerField] = useState('优化师');
  const [assignmentDateField, setAssignmentDateField] = useState('');
  const [assignmentDate, setAssignmentDate] = useState(todayStr());
  const [language, setLanguage] = useState('');
  const [languageField, setLanguageField] = useState('');
  const [strategy, setStrategy] = useState('optimizer_weight');
  const [assignmentDateOptions, setAssignmentDateOptions] = useState<string[]>([]);
  const [languageOptions, setLanguageOptions] = useState<string[]>([]);
  const [feishuFilter, setFeishuFilter] = useState<FeishuFilterStats | null>(null);
  const [optimizerWeights, setOptimizerWeights] = useState<{
    summary: string;
    rule?: string;
    formula?: string;
    optimizers: OptimizerWeight[];
    total_revenue: number;
  } | null>(null);
  const [optimizerQuotas, setOptimizerQuotas] = useState<OptimizerQuota[]>([]);
  const [dramaField, setDramaField] = useState('');
  const [prevStart, setPrevStart] = useState(DEFAULT_LAST_WEEK.start);
  const [prevEnd, setPrevEnd] = useState(DEFAULT_LAST_WEEK.end);
  const [feishuFields, setFeishuFields] = useState<{ field_name: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState<{ type: string; text: string } | null>(null);
  const [criteria, setCriteria] = useState<{ core_rule: string; sections: CriteriaSection[] } | null>(null);

  const [groupRevenue, setGroupRevenue] = useState<{
    summary: string;
    rule?: string;
    formula?: string;
    groups: GroupRevenue[];
    total_revenue: number;
    total_cost?: number;
  } | null>(null);
  const [auditPaths, setAuditPaths] = useState<{ audit_json?: string; audit_csv?: string } | null>(null);
  const [groupQuotas, setGroupQuotas] = useState<GroupQuota[]>([]);
  const [feishuSummary, setFeishuSummary] = useState('');
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [skipped, setSkipped] = useState<SkippedItem[]>([]);
  const [availableOptimizers, setAvailableOptimizers] = useState<string[]>([]);
  const [criteriaOpen, setCriteriaOpen] = useState(false);
  const [fieldBases, setFieldBases] = useState<FieldBase[]>([]);
  const [analysisContext, setAnalysisContext] = useState<Record<string, unknown> | null>(null);
  const [biPeriod, setBiPeriod] = useState<{ start: string; end: string } | null>(null);
  const [biFilters, setBiFilters] = useState<{ cycle: string; appcodes: string[] }>({
    cycle: '累计',
    appcodes: [],
  });
  const [rulesOpen, setRulesOpen] = useState(true);
  const [mappingOpen, setMappingOpen] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [filesRefreshKey, setFilesRefreshKey] = useState(0);
  const [writePreviews, setWritePreviews] = useState<WritePreview[] | null>(null);
  const [savingPrefs, setSavingPrefs] = useState(false);
  const [expandedBasis, setExpandedBasis] = useState<string | null>(null);
  const [mentionOptimizer, setMentionOptimizer] = useState(true);

  useEffect(() => {
    Promise.all([
      api.assignment.getConfig(),
      api.assignment.getCriteria(),
      api.assignment.getFilterOptions(),
    ]).then(([cfg, crit, filterOpts]) => {
      setOptimizerField(cfg.optimizer_field || '优化师');
      setAssignmentDateField(cfg.assignment_date_field || cfg.configured_assignment_date_field || '');
      setDramaField(cfg.drama_field || cfg.configured_drama_field || '');
      setLanguageField(filterOpts.language_field || cfg.language_field || '');
      setStrategy(cfg.strategy || 'optimizer_weight');
      setFeishuFields(cfg.feishu_fields || []);
      setBiFilters({
        cycle: cfg.bi_filters?.cycle || '累计',
        appcodes: cfg.bi_filters?.appcodes || [],
      });
      setCriteria(crit);
      setAssignmentDateOptions(filterOpts.assignment_dates || []);
      setLanguageOptions(filterOpts.languages || []);
      const mention = cfg.write_preferences?.mention_optimizer;
      setMentionOptimizer(mention !== false);
      if (filterOpts.assignment_dates?.length && !filterOpts.assignment_dates.includes(assignmentDate)) {
        setAssignmentDate(filterOpts.assignment_dates[0]);
      }
    }).catch(() => {});
  }, []);

  const handleAnalyze = async () => {
    setLoading(true);
    setMessage(null);
    try {
      const result = await api.assignment.analyze({
        optimizer_field: optimizerField,
        drama_field: dramaField || undefined,
        strategy,
        previous_start_date: prevStart,
        previous_end_date: prevEnd,
        cycle: biFilters.cycle,
        appcodes: biFilters.appcodes,
        assignment_date: assignmentDate,
        language: language || undefined,
        language_field: languageField || undefined,
      });
      setGroupRevenue(result.group_revenue || null);
      setOptimizerWeights(result.optimizer_weights || null);
      setOptimizerQuotas(result.optimizer_quotas || []);
      setFeishuFilter(result.feishu_filter || null);
      setAuditPaths(result.audit_paths || null);
      setGroupQuotas(result.group_quotas || []);
      setFeishuSummary(result.feishu_analysis?.summary || '');
      setProposals(result.proposals || []);
      setSkipped(result.skipped || []);
      setAvailableOptimizers(result.available_optimizers || []);
      setFieldBases(result.field_bases || []);
      setAnalysisContext(result.analysis_context || null);
      setBiPeriod(result.bi_period || null);
      if (result.drama_field) setDramaField(result.drama_field);
      setWritePreviews(null);
      setMessage({
        type: 'info',
        text: `${result.summary}${
          result.audit_paths?.archive_label
            ? ` 留痕：${result.audit_paths.archive_label}（${result.audit_paths.archive_dir || result.audit_paths.audit_json}）`
            : result.audit_paths?.audit_json
              ? ` 留痕：${result.audit_paths.audit_json}`
              : ''
        }${result.audit_paths?.input_fingerprint ? ` 指纹：${result.audit_paths.input_fingerprint}` : ''}`,
      });
      setFilesRefreshKey((k) => k + 1);
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '分析失败' });
    } finally {
      setLoading(false);
    }
  };

  const updateProposal = (recordId: string, optimizer: string) => {
    setProposals((prev) =>
      prev.map((p) =>
        p.record_id === recordId
          ? { ...p, suggested_optimizer: optimizer, reason: '人工调整' }
          : p
      )
    );
  };

  const buildAssignments = () =>
    proposals.map((p) => ({
      record_id: p.record_id,
      optimizer: p.suggested_optimizer,
      group: p.group,
      group_members: p.group_members,
      drama: p.drama,
      reason: p.reason,
    }));

  const toggleFieldEnabled = (fieldName: string, enabled: boolean) => {
    setFieldBases((prev) =>
      prev.map((b) => (b.field_name === fieldName ? { ...b, enabled } : b))
    );
    setWritePreviews(null);
  };

  const handleSavePreferences = async () => {
    setSavingPrefs(true);
    setMessage(null);
    try {
      const enabledFields = fieldBases.filter((b) => b.enabled && b.modifiable).map((b) => b.field_name);
      await api.assignment.saveWritePreferences({
        enabled_fields: enabledFields,
        empty_only: true,
        optimizer_field: optimizerField,
        assignment_date_field: assignmentDateField || undefined,
        mention_optimizer: mentionOptimizer,
      });
      setMessage({ type: 'success', text: '写入偏好已保存，下次分析将自动应用' });
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setSavingPrefs(false);
    }
  };

  const handleToggleMention = async () => {
    const next = !mentionOptimizer;
    setMentionOptimizer(next);
    setWritePreviews(null);
    setAnalysisContext((prev) => (prev ? { ...prev, mention_optimizer: next } : prev));
    setMessage(null);
    try {
      await api.assignment.saveWritePreferences({
        mention_optimizer: next,
        optimizer_field: optimizerField,
        assignment_date_field: assignmentDateField || undefined,
      });
      setMessage({
        type: 'success',
        text: next
          ? '已开启：回填优化师时将 @ 飞书人员（需人员字段 + open_id）'
          : '已关闭：回填优化师时写入姓名文本，不 @',
      });
    } catch (e: unknown) {
      setMentionOptimizer(!next);
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '保存失败' });
    }
  };

  const handlePreviewWrite = async () => {
    if (proposals.length === 0) {
      setMessage({ type: 'error', text: '请先执行分析生成分配结果' });
      return;
    }
    setLoading(true);
    setMessage(null);
    try {
      const result = await api.assignment.previewWrite({
        assignment_date: assignmentDate,
        field_bases: fieldBases as unknown as Array<Record<string, unknown>>,
        analysis_context: analysisContext || undefined,
        bi_period: biPeriod || undefined,
        assignments: buildAssignments(),
      });
      setWritePreviews(result.previews || []);
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '预览失败' });
    } finally {
      setLoading(false);
    }
  };

  const handleApply = async () => {
    if (proposals.length === 0) {
      setMessage({ type: 'error', text: '没有可写入的分配结果，请先执行分析' });
      return;
    }
    setLoading(true);
    setMessage(null);
    try {
      const result = await api.assignment.apply({
        optimizer_field: optimizerField,
        assignment_date_field: assignmentDateField || undefined,
        assignment_date: assignmentDate,
        field_bases: fieldBases as unknown as Array<Record<string, unknown>>,
        analysis_context: analysisContext || undefined,
        bi_period: biPeriod || undefined,
        assignments: buildAssignments(),
      });
      setMessage({
        type: 'success',
        text: `${result.message}${result.audit_path ? `，审计日志：${result.audit_path}` : ''}${result.errors?.length ? `，${result.errors.length} 条失败` : ''}`,
      });
      setFilesRefreshKey((k) => k + 1);
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '写入失败' });
    } finally {
      setLoading(false);
    }
  };

  const resolveDramaName = (p: { drama?: string; fields_snapshot?: Record<string, unknown> }) => {
    if (p.drama && p.drama !== '（未填写剧目）') return p.drama;
    const candidates = [dramaField, '剧目', '剧名', '短剧', '产品', '产品名称'].filter(Boolean);
    for (const field of candidates) {
      const val = p.fields_snapshot?.[field];
      if (val !== undefined && val !== null && String(val).trim() !== '') {
        return String(val);
      }
    }
    return '（未填写剧目）';
  };

  return (
    <div className="assignment-shell">
      <div className="assignment-page-head">
        <PageHeader title="优化师分配" />
        <SettingsNavLink to="/automation/assignment/settings" />
      </div>

      {message && <div className={`alert alert-${message.type}`}>{message.text}</div>}

      <div className={`card criteria-card${mappingOpen ? ' open' : ''}`} style={{ marginBottom: 16 }}>
        <h2
          className="card-title criteria-summary"
          onClick={() => setMappingOpen((v) => !v)}
        >
          优化师映射
        </h2>
        <div className="criteria-body">
          <p className="section-desc">
            BI 平台优化师为缩写，在此映射到飞书真实姓名与 open_id。
            {mentionOptimizer
              ? '开启 @ 时，写入飞书优化师栏将 @ 对应人员（需飞书字段为人员类型）。'
              : '当前关闭 @，写入时使用姓名文本。'}
          </p>
          <div className="btn-group" style={{ marginTop: 8, marginBottom: 12 }}>
            <button
              type="button"
              className={mentionOptimizer ? 'btn-primary' : 'btn-secondary'}
              onClick={handleToggleMention}
            >
              {mentionOptimizer ? '回填使用 @：开' : '回填使用 @：关'}
            </button>
          </div>
          <OptimizerMappingPanel />
        </div>
      </div>

      {criteria && (
        <div className={`card criteria-card${criteriaOpen ? ' open' : ''}`}>
          <h2
            className="card-title criteria-summary"
            onClick={() => setCriteriaOpen((v) => !v)}
          >
            分配准则
          </h2>
          <div className="criteria-body">
            <div className="core-rule">{criteria.core_rule}</div>
            {criteria.sections.map((section) => (
              <div key={section.id} className="criteria-block">
                <h3>{section.title}</h3>
                <p>{section.description}</p>
                <div className="table-wrap">
                  <table className="criteria-table">
                    <thead>
                      <tr>
                        <th>评估项</th>
                        <th>权重</th>
                        <th>数据来源</th>
                        <th>说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {section.rules.map((rule) => (
                        <tr key={rule.name}>
                          <td>{rule.name}</td>
                          <td>{rule.weight}</td>
                          <td className="meta">{rule.source}</td>
                          <td>{rule.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="card">
        <h2 className="card-title">参数设置</h2>
        <div className="form-row">
          <div className="form-group">
            <label>上一周期开始</label>
            <input type="date" value={prevStart} onChange={(e) => setPrevStart(e.target.value)} />
          </div>
          <div className="form-group">
            <label>上一周期结束</label>
            <input type="date" value={prevEnd} onChange={(e) => setPrevEnd(e.target.value)} />
          </div>
          <p className="meta" style={{ width: '100%', margin: '-4px 0 8px' }}>
            默认取当前日期最近的完整上周（周一至周日），用于 BI 权重计算
          </p>
          <div className="form-group">
            <label>分配策略</label>
            <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
              <option value="optimizer_weight">优化师权重（个人收入占比）</option>
              <option value="revenue_share">组收入占比（0824 规则）</option>
            </select>
          </div>
          <div className="form-group">
            <label>分配日期筛选{assignmentDateField ? `（${assignmentDateField}）` : ''}</label>
            {assignmentDateOptions.length > 0 ? (
              <select value={assignmentDate} onChange={(e) => setAssignmentDate(e.target.value)}>
                {assignmentDateOptions.map((d) => (
                  <option key={d} value={d}>{d}</option>
                ))}
              </select>
            ) : (
              <input
                type="date"
                value={assignmentDate}
                onChange={(e) => setAssignmentDate(e.target.value)}
              />
            )}
          </div>
          <div className="form-group">
            <label>语种筛选{languageField ? `（${languageField}）` : ''}</label>
            <select value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="">全部语种</option>
              {languageOptions.map((lang) => (
                <option key={lang} value={lang}>{lang}</option>
              ))}
            </select>
          </div>
        </div>
        <div className="form-row">
          <div className="form-group">
            <label>剧目字段{dramaField ? `（当前：${dramaField}）` : ''}</label>
            <select value={dramaField} onChange={(e) => setDramaField(e.target.value)}>
              <option value="">自动识别</option>
              {feishuFields.map((f) => (
                <option key={f.field_name} value={f.field_name}>{f.field_name}</option>
              ))}
            </select>
          </div>
        </div>
        {feishuFilter && (
          <p className="section-desc">{feishuFilter.summary}</p>
        )}
        <div className="btn-group">
          <button className="btn-primary" onClick={handleAnalyze} disabled={loading}>
            {loading ? '计算中...' : '开始分析'}
          </button>
          {proposals.length > 0 && (
            <>
              <button className="btn-secondary" onClick={handlePreviewWrite} disabled={loading}>
                预览写入
              </button>
              <button className="btn-secondary" onClick={handleApply} disabled={loading}>
                确认写入飞书
              </button>
            </>
          )}
        </div>
      </div>

      {fieldBases.length > 0 && (
        <div className={`card field-rules-card${rulesOpen ? ' open' : ''}`}>
          <h2
            className="card-title criteria-summary"
            onClick={() => setRulesOpen((v) => !v)}
          >
            字段填写依据
          </h2>
          <div className="criteria-body">
            <p className="section-desc">
              已读取飞书全部原始字段，并根据 BI / 分配分析结果判断填写依据。
              仅有依据的字段可勾选启用；写入时每条记录的值均附带可查询依据。
              {biPeriod && (
                <span> BI 分析周期：{biPeriod.start} ~ {biPeriod.end}。</span>
              )}
            </p>
            <div className="table-wrap">
              <table className="field-rules-table">
                <thead>
                  <tr>
                    <th>字段</th>
                    <th>类型</th>
                    <th>有依据</th>
                    <th>依据类型</th>
                    <th>依据来源</th>
                    <th>依据说明</th>
                    <th>启用写入</th>
                  </tr>
                </thead>
                <tbody>
                  {fieldBases.map((base) => (
                    <tr
                      key={base.field_name}
                      className={base.has_basis && base.enabled ? 'writable-row' : ''}
                    >
                      <td><strong>{base.field_name}</strong></td>
                      <td>{base.type_label}</td>
                      <td>{base.has_basis ? '是' : '否'}</td>
                      <td>{base.has_basis ? base.basis_label : '—'}</td>
                      <td className="meta">{base.basis_source || '—'}</td>
                      <td className="meta expected-cell">
                        <div>{base.basis_summary}</div>
                        {base.has_basis && (
                          <button
                            type="button"
                            className="link-btn"
                            onClick={() => setExpandedBasis(
                              expandedBasis === base.field_name ? null : base.field_name
                            )}
                          >
                            {expandedBasis === base.field_name ? '收起依据' : '查看依据'}
                          </button>
                        )}
                        {expandedBasis === base.field_name && (
                          <pre className="basis-query">{JSON.stringify(base.basis_query, null, 2)}</pre>
                        )}
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          checked={base.enabled}
                          disabled={!base.modifiable}
                          onChange={(e) => toggleFieldEnabled(base.field_name, e.target.checked)}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="btn-group" style={{ marginTop: 12 }}>
              <button
                type="button"
                className={mentionOptimizer ? 'btn-primary' : 'btn-secondary'}
                onClick={handleToggleMention}
              >
                {mentionOptimizer ? '回填使用 @：开' : '回填使用 @：关'}
              </button>
              <button className="btn-secondary" onClick={handleSavePreferences} disabled={savingPrefs}>
                {savingPrefs ? '保存中...' : '保存写入偏好'}
              </button>
            </div>
          </div>
        </div>
      )}

      {writePreviews && writePreviews.length > 0 && (
        <div className="card">
          <h2 className="card-title">写入预览</h2>
          <p className="section-desc">以下为每条记录的实际写入计划，含可查询的填写依据。</p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>剧目</th>
                  <th>状态</th>
                  <th>将写入字段</th>
                  <th>填写依据</th>
                </tr>
              </thead>
              <tbody>
                {writePreviews.map((item) => (
                  <tr key={item.record_id}>
                    <td>
                      <div>{item.proposal?.drama || '—'}</div>
                      <div className="meta">{item.record_id}</div>
                    </td>
                    <td>{item.skip ? <span className="tag tag-muted">跳过</span> : <span className="tag">写入</span>}</td>
                    <td>
                      {Object.keys(item.fields_to_write).length > 0
                        ? Object.entries(item.fields_to_write).map(([k, v]) => `${k}: ${String(v)}`).join('；')
                        : '—'}
                    </td>
                    <td className="meta">
                      {(item.field_details || []).map((d) => (
                        <div key={`${item.record_id}-${d.field}`} className="basis-detail-row">
                          <strong>{d.field}</strong>
                          {d.action === 'write' && d.value ? ` → ${d.value}` : `（${d.reason}）`}
                          {d.basis?.summary && <div>{d.basis.summary}</div>}
                          {d.basis?.query && (
                            <pre className="basis-query compact">{JSON.stringify(d.basis.query, null, 2)}</pre>
                          )}
                        </div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}


      {(optimizerWeights || optimizerQuotas.length > 0) && strategy === 'optimizer_weight' && (
        <div className="split-layout">
          {optimizerWeights && (
            <div className="card">
              <h2 className="card-title">上一周期各优化师权重</h2>
              <p className="section-desc">
                {optimizerWeights.rule || '优化师权重分配'} · {optimizerWeights.formula || '收入 = 消耗 × ROAS'}
                {optimizerWeights.summary && <> · {optimizerWeights.summary}</>}
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>优化师</th>
                      <th>消耗</th>
                      <th>ROAS</th>
                      <th>收入</th>
                      <th>权重占比</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(optimizerWeights.optimizers || []).map((o) => (
                      <tr key={o.optimizer}>
                        <td><span className="tag">{o.optimizer}</span></td>
                        <td>{o.cost != null ? o.cost.toLocaleString() : '—'}</td>
                        <td>{o.roas_percent != null ? `${o.roas_percent}%` : '—'}</td>
                        <td>{o.revenue.toLocaleString()}</td>
                        <td>{o.share_percent}%</td>
                      </tr>
                    ))}
                    <tr>
                      <td><strong>合计</strong></td>
                      <td>—</td>
                      <td>—</td>
                      <td>{optimizerWeights.total_revenue?.toLocaleString()}</td>
                      <td>100%</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {optimizerQuotas.length > 0 && (
            <div className="card">
              <h2 className="card-title">本周期优化师配额</h2>
              <p className="section-desc">{feishuSummary}</p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>优化师</th>
                      <th>权重占比</th>
                      <th>应分配</th>
                      <th>已分配</th>
                      <th>剩余配额</th>
                    </tr>
                  </thead>
                  <tbody>
                    {optimizerQuotas.map((q) => (
                      <tr key={q.optimizer}>
                        <td><span className="tag">{q.optimizer}</span></td>
                        <td>{q.share_percent}%</td>
                        <td>{q.target_quota}</td>
                        <td>{q.already_assigned}</td>
                        <td>{q.remaining_quota}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {(groupRevenue || groupQuotas.length > 0) && strategy === 'revenue_share' && (
        <div className="split-layout">
          {groupRevenue && (
            <div className="card">
              <h2 className="card-title">上一周期各组消耗及 ROAS</h2>
              <p className="section-desc">
                {groupRevenue.rule || '0824周: 收入占比分配'} · {groupRevenue.formula || '收入 = 消耗 × ROAS'}
                {groupRevenue.summary && <> · {groupRevenue.summary}</>}
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>组别</th>
                      <th>消耗</th>
                      <th>ROAS</th>
                      <th>收入</th>
                      <th>收入占比</th>
                      <th>组内成员</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(groupRevenue.groups || []).map((g) => (
                      <tr key={g.group}>
                        <td><span className="tag">{g.group}</span></td>
                        <td>{g.cost != null ? g.cost.toLocaleString() : '—'}</td>
                        <td>{g.roas_percent != null ? `${g.roas_percent}%` : '—'}</td>
                        <td>{g.revenue.toLocaleString()}</td>
                        <td>{g.share_percent}%</td>
                        <td>{g.members.join('、')}</td>
                      </tr>
                    ))}
                    {groupRevenue.total_cost != null && (
                      <tr>
                        <td><strong>合计</strong></td>
                        <td>{groupRevenue.total_cost.toLocaleString()}</td>
                        <td>—</td>
                        <td>{groupRevenue.total_revenue?.toLocaleString()}</td>
                        <td>100%</td>
                        <td>—</td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              {auditPaths?.audit_csv && (
                <p className="meta" style={{ marginTop: 8 }}>
                  汇总表已保存：{auditPaths.audit_csv}
                </p>
              )}
            </div>
          )}

          {groupQuotas.length > 0 && (
            <div className="card">
              <h2 className="card-title">本周期分配配额</h2>
              <p className="section-desc">{feishuSummary}</p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>组</th>
                      <th>收入占比</th>
                      <th>应分配</th>
                      <th>已分配</th>
                      <th>本次待分配</th>
                    </tr>
                  </thead>
                  <tbody>
                    {groupQuotas.map((q) => (
                      <tr key={q.group}>
                        <td><span className="tag">{q.group}</span></td>
                        <td>{q.share_percent}%</td>
                        <td>{q.target_quota}</td>
                        <td>{q.already_assigned}</td>
                        <td>{q.remaining_quota}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {proposals.length > 0 && (
        <div className="card">
          <h2 className="card-title">分配结果</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>剧目</th>
                  <th>组</th>
                  <th>优化师</th>
                  <th>依据</th>
                </tr>
              </thead>
              <tbody>
                {proposals.map((p) => (
                  <tr key={p.record_id}>
                    <td>
                      <div>{resolveDramaName(p)}</div>
                      <div className="meta">{p.record_id}</div>
                    </td>
                    <td>{p.group || '—'}</td>
                    <td>
                      {p.group_members && p.group_members.length > 0 ? (
                        <>
                          <div>{p.feishu_optimizer_display || p.group_members.join('、')}</div>
                          <div className="meta">
                            主负责人：{p.suggested_optimizer}
                            {p.feishu_optimizer_open_ids && p.feishu_optimizer_open_ids.length > 0
                              ? mentionOptimizer
                                ? ` · 回填 @ ${p.feishu_optimizer_open_ids.length} 人`
                                : ` · 回填姓名（不 @）`
                              : mentionOptimizer
                                ? ' · 请在映射页配置 open_id'
                                : ' · 回填姓名文本'}
                          </div>
                        </>
                      ) : (
                        <>
                          <select
                            value={p.suggested_optimizer}
                            onChange={(e) => updateProposal(p.record_id, e.target.value)}
                          >
                            {availableOptimizers.map((opt) => (
                              <option key={opt} value={opt}>{opt}</option>
                            ))}
                          </select>
                          {p.feishu_optimizer_display && (
                            <div className="meta">
                              飞书：{p.feishu_optimizer_display}
                              {mentionOptimizer
                                ? p.feishu_optimizer_open_id
                                  ? ' (@)'
                                  : '（未映射 open_id）'
                                : '（文本，不 @）'}
                            </div>
                          )}
                        </>
                      )}
                    </td>
                    <td className="meta">{p.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {skipped.length > 0 && (
        <div className="card">
          <h2 className="card-title">未处理记录</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>剧目</th>
                  <th>组</th>
                  <th>当前优化师</th>
                  <th>原因</th>
                </tr>
              </thead>
              <tbody>
                {skipped.map((s) => (
                  <tr key={s.record_id}>
                    <td>{resolveDramaName(s)}</td>
                    <td>{s.group || '—'}</td>
                    <td>{s.optimizer || '—'}</td>
                    <td className="meta">{s.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className={`card criteria-card${filesOpen ? ' open' : ''}`}>
        <h2
          className="card-title criteria-summary"
          onClick={() => setFilesOpen((v) => !v)}
        >
          分配留痕文件
        </h2>
        <div className="criteria-body">
          <p className="section-desc">
            data 目录下每次分配一个文件夹（日期+当日第几次），内含：分配规则.csv、记录信息.csv、bi数据.csv、feishu数据.csv。
          </p>
          <AssignmentFilesPanel refreshKey={filesRefreshKey} />
        </div>
      </div>
    </div>
  );
}
