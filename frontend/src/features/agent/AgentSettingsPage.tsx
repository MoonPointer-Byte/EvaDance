import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function AgentSettingsPage() {
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [maxSteps, setMaxSteps] = useState(12);
  const [timeoutSec, setTimeoutSec] = useState(300);
  const [hasApiKey, setHasApiKey] = useState(false);
  const [apiKeyNote, setApiKeyNote] = useState('');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await api.agent.getSettings();
    setBaseUrl(s.llm_base_url || '');
    setModel(s.llm_model || '');
    setMaxSteps(Number(s.react_max_steps || 12));
    setTimeoutSec(Number(s.react_timeout_sec || 300));
    setHasApiKey(Boolean(s.has_api_key));
    setApiKeyNote(s.api_key_note || '');
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await api.agent.updateSettings({
        llm_base_url: baseUrl.trim(),
        llm_model: model.trim(),
        react_max_steps: maxSteps,
        react_timeout_sec: timeoutSec,
      });
      await refresh();
      setBanner({ type: 'ok', text: 'Agent 配置已保存（API Key 仍仅在 .env）' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Agent · Settings"
      title="平台 Agent · 配置"
      description="配置 LLM 地址、模型与步进上限。API Key 永不落库，只读 .env 的 AGENT_LLM_API_KEY。"
      backTo="/agent"
      backLabel="返回 Agent"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/agent">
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
          <label>LLM Base URL</label>
          <input
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://api.openai.com/v1"
          />
        </div>
        <div className="ms-row">
          <label>Model</label>
          <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="gpt-4o-mini" />
        </div>
        <div className="ms-row">
          <label>API Key</label>
          <input
            value={hasApiKey ? '已在 .env 配置' : '未配置 AGENT_LLM_API_KEY'}
            disabled
          />
        </div>
        <div className="ms-row">
          <label>最大步进</label>
          <input
            type="number"
            min={1}
            max={64}
            value={maxSteps}
            onChange={(e) => setMaxSteps(Number(e.target.value) || 12)}
          />
        </div>
        <div className="ms-row">
          <label>超时（秒）</label>
          <input
            type="number"
            min={30}
            max={3600}
            value={timeoutSec}
            onChange={(e) => setTimeoutSec(Number(e.target.value) || 300)}
          />
        </div>
      </div>
      {apiKeyNote ? <p className="ms-hint">{apiKeyNote}</p> : null}
    </ModuleSettingsLayout>
  );
}
