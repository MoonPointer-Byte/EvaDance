import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { schedulerApi } from '../../api/scheduler';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function SchedulerSettingsPage() {
  const [timezone, setTimezone] = useState('Asia/Shanghai');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await schedulerApi.getSettings();
    setTimezone(s.timezone || 'Asia/Shanghai');
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await schedulerApi.updateSettings({ timezone: timezone.trim() });
      await refresh();
      setBanner({ type: 'ok', text: '模块配置已保存（说明用；实际调度时区以平台调度器为准）' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Automation · Settings"
      title="定时任务调度 · 配置"
      description="记录本模块默认时区说明。任务 Cron 与启停在操作页管理。"
      backTo="/automation/scheduler"
      backLabel="返回定时调度"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/automation/scheduler">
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
          <label htmlFor="sch-tz">时区</label>
          <input
            id="sch-tz"
            value={timezone}
            onChange={(e) => setTimezone(e.target.value)}
            placeholder="Asia/Shanghai"
          />
        </div>
      </div>
    </ModuleSettingsLayout>
  );
}
