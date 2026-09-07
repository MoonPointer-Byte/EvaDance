import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

type AsSettings = {
  satori_base_url?: string;
  satori_email?: string;
  satori_password_masked?: string;
  satori_session_cookie_masked?: string;
  satori_dashboard_url?: string;
  feishu_app_id?: string;
  feishu_app_secret_masked?: string;
  feishu_bitable_url?: string;
  has_satori_password?: boolean;
  has_feishu_app_secret?: boolean;
};

export default function AssignmentSettingsPage() {
  const [s, setS] = useState<AsSettings>({});
  const [password, setPassword] = useState('********');
  const [cookie, setCookie] = useState('********');
  const [feishuSecret, setFeishuSecret] = useState('********');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const row = await api.assignment.getSettings();
    setS(row);
    setPassword(row.satori_password_masked || '********');
    setCookie(row.satori_session_cookie_masked || '********');
    setFeishuSecret(row.feishu_app_secret_masked || '********');
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await api.assignment.updateSettings({
        satori_base_url: s.satori_base_url || '',
        satori_email: s.satori_email || '',
        satori_password: password,
        satori_session_cookie: cookie,
        satori_dashboard_url: s.satori_dashboard_url || '',
        feishu_app_id: s.feishu_app_id || '',
        feishu_app_secret: feishuSecret,
        feishu_bitable_url: s.feishu_bitable_url || '',
      });
      await refresh();
      setBanner({ type: 'ok', text: '优化师分配配置已保存' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Automation · Settings"
      title="优化师分配 · 配置"
      description="配置本自动化专用的 Satori / 飞书凭证与目标看板、多维表。"
      backTo="/automation/assignment"
      backLabel="返回优化师分配"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/automation/assignment">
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
          <input
            value={s.satori_base_url || ''}
            onChange={(e) => setS({ ...s, satori_base_url: e.target.value })}
          />
        </div>
        <div className="ms-row">
          <label>Satori Email</label>
          <input
            value={s.satori_email || ''}
            onChange={(e) => setS({ ...s, satori_email: e.target.value })}
          />
        </div>
        <div className="ms-row">
          <label>Satori Password{s.has_satori_password ? '（已配置）' : ''}</label>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label>Session Cookie（可选）</label>
          <textarea rows={2} value={cookie} onChange={(e) => setCookie(e.target.value)} />
        </div>
        <div className="ms-row ms-row--full">
          <label>仪表盘 URL</label>
          <input
            value={s.satori_dashboard_url || ''}
            onChange={(e) => setS({ ...s, satori_dashboard_url: e.target.value })}
          />
        </div>
        <div className="ms-row">
          <label>飞书 APP_ID</label>
          <input
            value={s.feishu_app_id || ''}
            onChange={(e) => setS({ ...s, feishu_app_id: e.target.value })}
          />
        </div>
        <div className="ms-row">
          <label>飞书 APP_SECRET{s.has_feishu_app_secret ? '（已配置）' : ''}</label>
          <input
            type="password"
            value={feishuSecret}
            onChange={(e) => setFeishuSecret(e.target.value)}
            autoComplete="new-password"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label>多维表 URL</label>
          <input
            value={s.feishu_bitable_url || ''}
            onChange={(e) => setS({ ...s, feishu_bitable_url: e.target.value })}
          />
        </div>
      </div>
    </ModuleSettingsLayout>
  );
}
