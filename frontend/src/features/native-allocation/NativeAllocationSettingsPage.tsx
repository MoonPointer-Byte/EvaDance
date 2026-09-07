import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { nativeAllocationApi } from '../../api/nativeAllocation';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function NativeAllocationSettingsPage() {
  const [feishuAppId, setFeishuAppId] = useState('');
  const [feishuAppSecret, setFeishuAppSecret] = useState('********');
  const [dashboardUrl, setDashboardUrl] = useState('');
  const [bitableUrl, setBitableUrl] = useState('');
  const [satoriBase, setSatoriBase] = useState('');
  const [satoriEmail, setSatoriEmail] = useState('');
  const [satoriPassword, setSatoriPassword] = useState('********');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await nativeAllocationApi.getSettings();
    setFeishuAppId(String(s.feishu_app_id || ''));
    setFeishuAppSecret(String(s.feishu_app_secret_masked || '********'));
    setDashboardUrl(String(s.satori_dashboard_url || ''));
    setBitableUrl(String(s.feishu_bitable_url || ''));
    setSatoriBase(String(s.satori_base_url || ''));
    setSatoriEmail(String(s.satori_email || ''));
    setSatoriPassword(String(s.satori_password_masked || '********'));
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await nativeAllocationApi.updateSettings({
        feishu_app_id: feishuAppId,
        feishu_app_secret: feishuAppSecret,
        satori_dashboard_url: dashboardUrl,
        feishu_bitable_url: bitableUrl,
        satori_base_url: satoriBase,
        satori_email: satoriEmail,
        satori_password: satoriPassword,
      });
      await refresh();
      setBanner({ type: 'ok', text: '端原生配置已保存' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Automation · Settings"
      title="端原生剧目分配 · 配置"
      description="独立配置本自动化的 Satori / 飞书凭证与目标看板、多维表。"
      backTo="/automation/native-allocation"
      backLabel="返回端原生分配"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/automation/native-allocation">
            取消
          </Link>
          <button type="button" className="ms-btn" onClick={save} disabled={loading}>
            {loading ? '保存中…' : '保存配置'}
          </button>
        </>
      }
    >
      <div className="ms-grid">
        <div className="ms-row">
          <label>Satori Base URL</label>
          <input value={satoriBase} onChange={(e) => setSatoriBase(e.target.value)} />
        </div>
        <div className="ms-row">
          <label>Satori Email</label>
          <input value={satoriEmail} onChange={(e) => setSatoriEmail(e.target.value)} />
        </div>
        <div className="ms-row">
          <label>Satori Password</label>
          <input
            type="password"
            value={satoriPassword}
            onChange={(e) => setSatoriPassword(e.target.value)}
            autoComplete="new-password"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label>仪表盘 URL</label>
          <input value={dashboardUrl} onChange={(e) => setDashboardUrl(e.target.value)} />
        </div>
        <div className="ms-row">
          <label>飞书 APP_ID</label>
          <input value={feishuAppId} onChange={(e) => setFeishuAppId(e.target.value)} />
        </div>
        <div className="ms-row">
          <label>飞书 APP_SECRET</label>
          <input
            type="password"
            value={feishuAppSecret}
            onChange={(e) => setFeishuAppSecret(e.target.value)}
            autoComplete="new-password"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label>多维表 URL</label>
          <input value={bitableUrl} onChange={(e) => setBitableUrl(e.target.value)} />
        </div>
      </div>
    </ModuleSettingsLayout>
  );
}
