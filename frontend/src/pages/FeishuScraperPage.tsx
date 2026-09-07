import { useEffect, useMemo, useState } from 'react';
import { api, type ScrapeResult } from '../api/client';
import SettingsNavLink from '../features/module-settings/SettingsNavLink';

export default function FeishuScraperPage() {
  const [meta, setMeta] = useState<any>(null);
  const [fields, setFields] = useState<Array<{ name: string; type?: string }>>([]);
  const [persist, setPersist] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<ScrapeResult | null>(null);

  useEffect(() => {
    api.tools.feishuMeta().then(setMeta).catch((e) => setError(String(e.message || e)));
    api.tools
      .feishuFields()
      .then((res) => setFields(res.items || []))
      .catch(() => undefined);
  }, []);

  const previewCols = useMemo(() => result?.columns?.slice(0, 12) ?? [], [result]);

  async function handleScrape() {
    setLoading(true);
    setError('');
    setResult(null);
    try {
      const res = await api.tools.feishuScrape({ persist });
      setResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <div className="section-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <h2 className="section-header__title">飞书数据抓取</h2>
        <SettingsNavLink to="/tools/settings" label="工具配置" />
      </div>

      <div className="panel">
        {meta?.config && !meta.config.error && (
          <div className="meta" style={{ marginBottom: 14 }}>
            当前文档：{meta.config.label || '未命名'} · table={meta.config.table_id || '-'} ·
            凭证={meta.config.has_credentials ? '已配置' : '缺失'}
          </div>
        )}
        {meta?.config?.error && (
          <div className="alert alert-error">飞书配置异常：{meta.config.error}</div>
        )}

        <div className="form-grid">
          <div className="field">
            <label>落盘保存</label>
            <select value={persist ? '1' : '0'} onChange={(e) => setPersist(e.target.value === '1')}>
              <option value="1">是</option>
              <option value="0">否（仅预览）</option>
            </select>
          </div>
        </div>

        <div className="btn-row">
          <button className="btn btn-primary" type="button" disabled={loading} onClick={handleScrape}>
            {loading ? '抓取中…' : '开始抓取'}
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

        {fields.length > 0 && (
          <div className="meta" style={{ marginBottom: 12 }}>
            字段数：{fields.length}（{fields.slice(0, 8).map((f) => f.name).join('、')}
            {fields.length > 8 ? '…' : ''}）
          </div>
        )}

        {result && result.rows.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {previewCols.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.rows.slice(0, 50).map((row, i) => (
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
      </div>
    </>
  );
}
