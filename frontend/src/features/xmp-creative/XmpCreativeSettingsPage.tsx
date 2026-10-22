import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { xmpCreativeApi } from '../../api/xmpCreative';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function XmpCreativeSettingsPage() {
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [masked, setMasked] = useState('');
  const [apiBase, setApiBase] = useState('https://xmp-open.mobvista.com');
  const [folderType, setFolderType] = useState(2);
  const [useProxy, setUseProxy] = useState(false);
  const [scheduleEnabled, setScheduleEnabled] = useState(true);
  const [scheduleCron, setScheduleCron] = useState('0 7 * * *');
  const [lookbackDays, setLookbackDays] = useState(2);
  const [nextRun, setNextRun] = useState<string | null>(null);
  const [canEdit, setCanEdit] = useState(false);
  const [scheduleOnAdministrator, setScheduleOnAdministrator] = useState(false);
  const [missing, setMissing] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [testing, setTesting] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await xmpCreativeApi.getSettings();
    setCanEdit(s.can_edit_shared === true);
    setScheduleOnAdministrator(s.schedule_execution === 'administrator_instance');
    setMissing(s.missing_config || []);
    setClientId(s.client_id || '');
    setMasked(s.client_secret_masked || '');
    setClientSecret('');
    setApiBase(s.api_base || 'https://xmp-open.mobvista.com');
    setFolderType(Number(s.folder_type || 2));
    setUseProxy(Boolean(s.use_system_proxy));
    setScheduleEnabled(s.schedule_enabled !== false);
    setScheduleCron(s.schedule_cron || '0 7 * * *');
    setLookbackDays(Number(s.schedule_lookback_days || 2));
    setNextRun(s.schedule?.next_run_at || null);
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    if (!canEdit || !window.confirm("这是公司共享配置，保存会影响所有同事。确认修改？")) return;
    setLoading(true);
    setBanner(null);
    try {
      await xmpCreativeApi.updateSettings({
        client_id: clientId.trim(),
        client_secret: clientSecret.trim() || undefined,
        api_base: apiBase.trim(),
        folder_type: folderType,
        use_system_proxy: useProxy,
        ...(scheduleOnAdministrator ? {} : {
          schedule_enabled: scheduleEnabled,
          schedule_cron: scheduleCron.trim() || '0 7 * * *',
          schedule_lookback_days: lookbackDays,
        }),
      });
      await refresh();
      setBanner({ type: 'ok', text: '已保存' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  async function testConn() {
    if (!canEdit) return;
    setTesting(true);
    setBanner(null);
    try {
      const r = await xmpCreativeApi.testConnection();
      setBanner({ type: 'ok', text: r.message || '连接成功' });
      await refresh();
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '连接失败' });
    } finally {
      setTesting(false);
    }
  }

  return (
    <ModuleSettingsLayout
      banner={banner}
      roomy
      footerInCard
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/tools/xmp-creative">
            取消
          </Link>
          <button type="button" className="ms-btn ms-btn--ghost" onClick={testConn} disabled={testing || loading || !canEdit}>
            {testing ? '测试中…' : '测试连接'}
          </button>
          <button type="button" className="ms-btn" onClick={save} disabled={loading || !canEdit}>
            {loading ? '保存中…' : '保存配置'}
          </button>
        </>
      }
    >
      <p className="ms-hint">公司共享配置：{canEdit ? "XMP 模块已获批用户可使用配置功能；保存会影响使用相同共享配置的同事。" : "当前配置暂不可修改；请检查 XMP 模块授权及中央服务状态。"}</p>
      {scheduleOnAdministrator ? <p className="ms-hint">此电脑显示公司的集中同步计划；定时任务由 Mac mini 中央节点执行。当前客户端不会自行重新注册中央定时器。</p> : null}
      {missing.length > 0 ? <p role="alert" className="ms-banner ms-banner--err">缺少 {missing.join("、")}，请联系负责维护模块配置的同事。</p> : null}
      <fieldset className="ms-grid" disabled={!canEdit} style={{ border: 0, padding: 0, margin: 0 }}>
        <div className="ms-banner ms-banner--err" style={{ marginBottom: 12 }}>
          <strong>API Base 怎么填？</strong>
          <div style={{ marginTop: 6, lineHeight: 1.55 }}>
            只填根域名 <code>https://xmp-open.mobvista.com</code>，不要带
            <code>/v2/media/material/list</code> 等路径（否则会 404）。
            也不要填官网 <code>https://xmp.mobvista.com</code>。
            保存时会自动纠正。
          </div>
        </div>

        <div className="ms-row">
          <label className="ms-field">
            <span>client_id</span>
            <input
              className="ms-input"
              value={clientId}
              onChange={(e) => setClientId(e.target.value)}
              placeholder="XMP Open API client_id"
              autoComplete="off"
            />
          </label>
        </div>
        <div className="ms-row">
          <label className="ms-field">
            <span>client_secret{masked ? `（当前 ${masked}）` : ''}</span>
            <input
              className="ms-input"
              type="password"
              value={clientSecret}
              onChange={(e) => setClientSecret(e.target.value)}
              placeholder={masked ? '留空则不修改' : 'XMP Open API client_secret'}
              autoComplete="new-password"
            />
          </label>
        </div>
        <div className="ms-row">
          <label className="ms-field">
            <span>API Base</span>
            <input
              className="ms-input"
              value={apiBase}
              onChange={(e) => setApiBase(e.target.value)}
              placeholder="https://xmp-open.mobvista.com"
            />
          </label>
        </div>
        <div className="ms-row">
          <label className="ms-field">
            <span>默认素材库</span>
            <select value={folderType} onChange={(e) => setFolderType(Number(e.target.value))}>
              <option value={2}>企业素材库 (2)</option>
              <option value={1}>我的素材库 (1)</option>
            </select>
          </label>
        </div>
        <div className="ms-row">
          <label className="ms-field" style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
            <input
              type="checkbox"
              checked={useProxy}
              onChange={(e) => setUseProxy(e.target.checked)}
            />
            <span>使用系统代理（Clash / VPN 开启时勾选）</span>
          </label>
        </div>

        <div className="ms-row" style={{ marginTop: 8 }}>
          <label className="ms-field" style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
            <input
              type="checkbox"
              checked={scheduleEnabled}
              disabled={scheduleOnAdministrator}
              onChange={(e) => setScheduleEnabled(e.target.checked)}
            />
            <span>每天定时自动拉取并落盘</span>
          </label>
        </div>
        <div className="ms-row">
          <label className="ms-field">
            <span>Cron（默认每天 07:00）</span>
            <input
              className="ms-input"
              value={scheduleCron}
              onChange={(e) => setScheduleCron(e.target.value)}
              placeholder="0 7 * * *"
              disabled={!scheduleEnabled || scheduleOnAdministrator}
            />
          </label>
        </div>
        <div className="ms-row">
          <label className="ms-field">
            <span>每次回看天数（含今天）</span>
            <input
              className="ms-input"
              type="number"
              min={1}
              max={30}
              value={lookbackDays}
              onChange={(e) => setLookbackDays(Number(e.target.value) || 2)}
              disabled={!scheduleEnabled || scheduleOnAdministrator}
            />
          </label>
        </div>
        <p className="ms-hint">
          时区：Asia/Shanghai。默认 <code>0 7 * * *</code> = 每天早上 7 点。
          回看 2 天即拉「昨天～今天」创建的素材并落盘。
          {nextRun ? (
            <>
              {' '}
              下次执行：<strong>{nextRun}</strong>
            </>
          ) : null}
        </p>
      </fieldset>
    </ModuleSettingsLayout>
  );
}
