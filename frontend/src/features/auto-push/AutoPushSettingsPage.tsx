import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { autoPushApi } from '../../api/autoPush';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

function parseRecipients(text: string) {
  return text
    .split(/[\n,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export default function AutoPushSettingsPage() {
  const [appId, setAppId] = useState('');
  const [appSecret, setAppSecret] = useState('********');
  const [hasSecret, setHasSecret] = useState(false);
  const [receiveIdType, setReceiveIdType] = useState('email');
  const [recipientsText, setRecipientsText] = useState('');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await autoPushApi.getSettings();
    setAppId(s.feishu_app_id || '');
    setAppSecret(s.feishu_app_secret_masked || '********');
    setHasSecret(Boolean(s.has_feishu_secret));
    setReceiveIdType(s.default_receive_id_type || 'email');
    setRecipientsText((s.default_recipients || []).join('\n'));
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await autoPushApi.updateSettings({
        feishu_app_id: appId.trim(),
        feishu_app_secret: appSecret,
        default_receive_id_type: receiveIdType,
        default_recipients: parseRecipients(recipientsText),
      });
      await refresh();
      setBanner({ type: 'ok', text: '模块配置已保存（凭证脱敏；接收人可供操作页导入）' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Automation · Settings"
      title="自动推送 · 配置"
      description="飞书凭证与默认接收人名单。操作页可一键导入；密钥留占位符保存不会覆盖旧值。"
      backTo="/automation/auto-push"
      backLabel="返回自动推送"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/automation/auto-push">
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
          <label htmlFor="ap-set-app-id">飞书 APP_ID</label>
          <input
            id="ap-set-app-id"
            value={appId}
            onChange={(e) => setAppId(e.target.value)}
            placeholder="cli_xxxxxxxx"
            autoComplete="off"
          />
        </div>
        <div className="ms-row">
          <label htmlFor="ap-set-app-secret">
            飞书 APP_SECRET{hasSecret ? '（已配置）' : '（未配置）'}
          </label>
          <input
            id="ap-set-app-secret"
            type="password"
            value={appSecret}
            onChange={(e) => setAppSecret(e.target.value)}
            placeholder="********"
            autoComplete="new-password"
          />
        </div>
        <div className="ms-row">
          <label htmlFor="ap-set-id-type">默认标识类型</label>
          <select
            id="ap-set-id-type"
            value={receiveIdType}
            onChange={(e) => setReceiveIdType(e.target.value)}
          >
            <option value="email">企业邮箱 email</option>
            <option value="open_id">open_id</option>
            <option value="user_id">user_id</option>
            <option value="chat_id">chat_id（群）</option>
          </select>
        </div>
        <div className="ms-row ms-row--full">
          <label htmlFor="ap-set-recipients">默认接收人（每行一个）</label>
          <textarea
            id="ap-set-recipients"
            rows={5}
            value={recipientsText}
            onChange={(e) => setRecipientsText(e.target.value)}
            placeholder="name@company.com"
          />
        </div>
      </div>
      <p className="ms-hint">
        存 `ap_settings`。推送规则里的接收人仍可单独保存；操作页用「从配置导入」拉取本名单。
      </p>
    </ModuleSettingsLayout>
  );
}
