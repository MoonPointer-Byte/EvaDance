import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function AgentSettingsPage() {
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('********');
  const [model, setModel] = useState('');
  const [modelFilter, setModelFilter] = useState('');
  const [models, setModels] = useState<string[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [maxSteps, setMaxSteps] = useState(12);
  const [timeoutSec, setTimeoutSec] = useState(300);
  const [hasApiKey, setHasApiKey] = useState(false);
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const filteredModels = useMemo(() => {
    const q = modelFilter.trim().toLowerCase();
    if (!q) return models;
    return models.filter((m) => m.toLowerCase().includes(q));
  }, [models, modelFilter]);

  async function refresh() {
    const s = await api.agent.getSettings();
    setBaseUrl(s.llm_base_url || '');
    setApiKey(s.llm_api_key_masked || '********');
    setModel(s.llm_model || '');
    setMaxSteps(Number(s.react_max_steps || 12));
    setTimeoutSec(Number(s.react_timeout_sec || 300));
    setHasApiKey(Boolean(s.has_api_key));
    return s;
  }

  async function refreshModels(opts?: { baseUrl?: string; apiKey?: string; silent?: boolean }) {
    setModelsLoading(true);
    if (!opts?.silent) setBanner(null);
    try {
      const r = await api.agent.listModels({
        llm_base_url: (opts?.baseUrl ?? baseUrl).trim() || undefined,
        llm_api_key: opts?.apiKey ?? apiKey,
      });
      setModels(r.items || []);
      if (!opts?.silent) {
        setBanner({
          type: 'ok',
          text: `已从中转站拉取 ${r.count ?? r.items?.length ?? 0} 个模型`,
        });
      }
      return r.items || [];
    } catch (e) {
      if (!opts?.silent) {
        setBanner({ type: 'err', text: e instanceof Error ? e.message : '拉取模型失败' });
      }
      return [] as string[];
    } finally {
      setModelsLoading(false);
    }
  }

  useEffect(() => {
    (async () => {
      try {
        await refresh();
        await refreshModels({ silent: true });
      } catch (e) {
        setBanner({ type: 'err', text: e instanceof Error ? e.message : '加载失败' });
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await api.agent.updateSettings({
        llm_base_url: baseUrl.trim(),
        llm_model: model.trim(),
        llm_api_key: apiKey,
        react_max_steps: maxSteps,
        react_timeout_sec: timeoutSec,
      });
      await refresh();
      setBanner({ type: 'ok', text: `已保存；当前模型 ${model.trim() || '（空）'}` });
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
      description="与视频审核相同：中转站 Base URL + API Key，拉取模型列表后自选。配置存 ag_settings；Key 也可回退 .env。"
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
          <label htmlFor="ag-base">LLM Base URL</label>
          <input
            id="ag-base"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://api.exchangetoken.ai/v1"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label htmlFor="ag-key">API Key{hasApiKey ? '（已配置）' : ''}</label>
          <input
            id="ag-key"
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            autoComplete="new-password"
          />
        </div>

        <div className="ms-row ms-row--full">
          <label htmlFor="ag-model-select">模型（中转站列表自选）</label>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
            <button
              type="button"
              className="ms-btn ms-btn--ghost"
              disabled={modelsLoading}
              onClick={() => void refreshModels()}
            >
              {modelsLoading ? '拉取中…' : '刷新模型列表'}
            </button>
            <span className="ms-hint" style={{ alignSelf: 'center', margin: 0 }}>
              {models.length ? `共 ${models.length} 个` : '尚未拉取到模型'}
            </span>
          </div>
          <input
            style={{ marginTop: 8 }}
            value={modelFilter}
            onChange={(e) => setModelFilter(e.target.value)}
            placeholder="筛选模型名，如 flash / gpt / deepseek"
          />
          <select
            id="ag-model-select"
            style={{ marginTop: 8 }}
            value={models.includes(model) ? model : ''}
            onChange={(e) => {
              if (e.target.value) setModel(e.target.value);
            }}
            disabled={!filteredModels.length && !models.length}
          >
            <option value="">{models.length ? '— 从列表选择 —' : '— 请先刷新模型列表 —'}</option>
            {(filteredModels.length ? filteredModels : models).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
          <label htmlFor="ag-model" style={{ marginTop: 10 }}>
            当前模型（可手改）
          </label>
          <input
            id="ag-model"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="gemini-3.5-flash-lite"
            list="ag-model-datalist"
          />
          <datalist id="ag-model-datalist">
            {models.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </div>

        <div className="ms-row">
          <label htmlFor="ag-steps">最大步进</label>
          <input
            id="ag-steps"
            type="number"
            min={1}
            max={64}
            value={maxSteps}
            onChange={(e) => setMaxSteps(Number(e.target.value) || 12)}
          />
        </div>
        <div className="ms-row">
          <label htmlFor="ag-timeout">超时（秒）</label>
          <input
            id="ag-timeout"
            type="number"
            min={30}
            max={3600}
            value={timeoutSec}
            onChange={(e) => setTimeoutSec(Number(e.target.value) || 300)}
          />
        </div>
      </div>
      <p className="ms-hint">默认中转站与视频审核一致（api.exchangetoken.ai）。宣传片 Agent 排片共用此配置。</p>
    </ModuleSettingsLayout>
  );
}
