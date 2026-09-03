import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api/client';

type SourceItem = { label: string; url: string };

export default function BiSourcesPage() {
  const navigate = useNavigate();
  const [items, setItems] = useState<SourceItem[]>([]);
  const [label, setLabel] = useState('');
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  function refresh() {
    return api.tools
      .biListSources()
      .then((res) => setItems(res.items || []))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function handleSave() {
    if (!url.trim()) {
      setError('请填写仪表盘 URL');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const res = await api.tools.biSaveSource({
        label: label.trim() || '未命名',
        url: url.trim(),
      });
      setItems(res.items || []);
      setLabel('');
      setUrl('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(target: string) {
    setError('');
    try {
      const res = await api.tools.biDeleteSource(target);
      setItems(res.items || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  function handleUse(item: SourceItem) {
    navigate('/tools/bi-scraper', { state: { dashboardUrl: item.url, dashboardLabel: item.label } });
  }

  return (
    <>
      <div className="section-header">
        <h2 className="section-header__title">常用仪表盘地址</h2>
      </div>

      <div className="panel" style={{ marginBottom: 16 }}>
        <div className="field" style={{ marginBottom: 12 }}>
          <label>名称</label>
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="例如：优化师投放数据"
          />
        </div>
        <div className="field" style={{ marginBottom: 12 }}>
          <label>仪表盘 URL</label>
          <input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="粘贴 Satori BI 完整链接"
          />
        </div>
        <div className="btn-row" style={{ marginBottom: 0 }}>
          <button className="btn btn-primary" type="button" disabled={saving} onClick={handleSave}>
            {saving ? '保存中…' : '保存到常用'}
          </button>
        </div>
        {error && <div className="alert alert-error" style={{ marginTop: 12 }}>{error}</div>}
      </div>

      <div className="panel">
        <label style={{ display: 'block', marginBottom: 12, fontSize: 13, color: 'var(--text-secondary)' }}>
          已保存列表（点「使用」回到抓取页；抓取页也可用下拉直接切换）
        </label>
        {items.length === 0 ? (
          <p className="meta">暂无常用地址，请在上方添加</p>
        ) : (
          <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 12 }}>
            {items.map((item) => (
              <li
                key={item.url}
                style={{
                  border: '1px solid var(--glass-border)',
                  borderRadius: 12,
                  padding: '12px 14px',
                  background: 'rgba(255,255,255,0.03)',
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: 6 }}>{item.label}</div>
                <div
                  className="meta"
                  style={{ marginTop: 0, wordBreak: 'break-all', marginBottom: 10 }}
                >
                  {item.url}
                </div>
                <div className="btn-row" style={{ marginBottom: 0 }}>
                  <button className="btn btn-primary" type="button" onClick={() => handleUse(item)}>
                    使用
                  </button>
                  <button
                    className="btn btn-ghost"
                    type="button"
                    onClick={() => handleDelete(item.url)}
                  >
                    删除
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
