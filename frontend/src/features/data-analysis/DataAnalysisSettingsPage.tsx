import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { dataAnalysisApi } from '../../api/dataAnalysis';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function DataAnalysisSettingsPage() {
  const [baseUrl, setBaseUrl] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('********');
  const [cookie, setCookie] = useState('********');
  const [hasPassword, setHasPassword] = useState(false);
  const [hasCookie, setHasCookie] = useState(false);
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await dataAnalysisApi.getSettings();
    setBaseUrl(s.satori_base_url || '');
    setEmail(s.satori_email || '');
    setPassword(s.satori_password_masked || '********');
    setCookie(s.satori_session_cookie_masked || '********');
    setHasPassword(Boolean(s.has_satori_password));
    setHasCookie(Boolean(s.has_satori_session_cookie));
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await dataAnalysisApi.updateSettings({
        satori_base_url: baseUrl.trim(),
        satori_email: email.trim(),
        satori_password: password,
        satori_session_cookie: cookie,
      });
      await refresh();
      setBanner({ type: 'ok', text: '数据分析 BI 登录配置已保存' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Tools · Settings"
      title="数据分析 · 配置"
      description="配置本工具抓取 BI 时使用的 Satori 登录信息（与看板 URL / Cron 分开）。"
      backTo="/tools/data-analysis"
      backLabel="返回数据分析"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/tools/data-analysis">
            取消
          </Link>
          <button type="button" className="ms-btn" onClick={save} disabled={loading}>
            {loading ? '保存中…' : '保存配置'}
          </button>
        </>
      }
    >
      <div className="ms-grid">
        <div className="ms-row ms-row--full">
          <label htmlFor="da-set-base">Satori Base URL</label>
          <input
            id="da-set-base"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://satori-bi.example.com"
          />
        </div>
        <div className="ms-row">
          <label htmlFor="da-set-email">Satori Email</label>
          <input id="da-set-email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="ms-row">
          <label htmlFor="da-set-password">
            Satori Password{hasPassword ? '（已配置）' : ''}
          </label>
          <input
            id="da-set-password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label htmlFor="da-set-cookie">
            Session Cookie（可选）{hasCookie ? '（已配置）' : ''}
          </label>
          <textarea
            id="da-set-cookie"
            rows={3}
            value={cookie}
            onChange={(e) => setCookie(e.target.value)}
          />
        </div>
      </div>
      <p className="ms-hint">存 `da_settings`。看板 URL / Cron 仍在「数据源」页编辑。</p>
    </ModuleSettingsLayout>
  );
}
