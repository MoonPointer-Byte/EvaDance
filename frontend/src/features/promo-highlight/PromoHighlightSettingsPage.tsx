import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { promoHighlightApi } from '../../api/promoHighlight';
import { videoReviewApi } from '../../api/videoReview';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function PromoHighlightSettingsPage() {
  const [target, setTarget] = useState(30);
  const [ffmpegOk, setFfmpegOk] = useState(false);
  const [asrOk, setAsrOk] = useState(false);
  const [asrProvider, setAsrProvider] = useState('');
  const [visionOk, setVisionOk] = useState(false);

  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('********');
  const [model, setModel] = useState('');
  const [modelFilter, setModelFilter] = useState('');
  const [models, setModels] = useState<string[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [hasKey, setHasKey] = useState(false);

  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const filteredModels = useMemo(() => {
    const q = modelFilter.trim().toLowerCase();
    if (!q) return models;
    return models.filter((m) => m.toLowerCase().includes(q));
  }, [models, modelFilter]);

  async function refreshMeta() {
    const m = await promoHighlightApi.meta();
    setFfmpegOk(Boolean(m.ffmpeg_available));
    setAsrOk(Boolean(m.asr_available));
    setAsrProvider(String(m.asr_provider || ''));
    setVisionOk(Boolean(m.vision_available));
    const saved = Number(localStorage.getItem('evadance.ph.target_duration') || m.defaults?.target_duration || 30);
    setTarget(saved || 30);
    return m;
  }

  async function refreshVision() {
    const s = await videoReviewApi.getSettings();
    setBaseUrl(s.api_base_url || '');
    setApiKey(s.api_key_masked || '********');
    setModel(s.model_name || '');
    setHasKey(Boolean(s.has_api_key));
    return s;
  }

  async function refreshModels(opts?: { baseUrl?: string; apiKey?: string; silent?: boolean }) {
    setModelsLoading(true);
    if (!opts?.silent) setBanner(null);
    try {
      const r = await videoReviewApi.listModels({
        api_base_url: (opts?.baseUrl ?? baseUrl).trim() || undefined,
        api_key: opts?.apiKey ?? apiKey,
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
        await refreshMeta();
        await refreshVision();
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
      try {
        localStorage.setItem('evadance.ph.target_duration', String(target));
      } catch {
        /* ignore */
      }
      await videoReviewApi.updateSettings({
        api_base_url: baseUrl.trim(),
        api_key: apiKey,
        model_name: model.trim(),
      });
      await refreshMeta();
      await refreshVision();
      setBanner({
        type: 'ok',
        text: `已保存。精品视觉打分模型：${model.trim() || '（空）'}（与视频审核共用中转站）`,
      });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Automation · Settings"
      title="宣传片精彩集锦 · 配置"
      description="规则轨主配置在此。标准档用 ASR；精品档对候选帧视觉复核；通读档沿时间轴采样视觉打分后排片再导出。视觉中转站与视频审核共用。"
      backTo="/automation/promo-highlight"
      backLabel="返回宣传片精彩集锦"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/automation/promo-highlight">
            返回
          </Link>
          <button type="button" className="ms-btn" onClick={() => void save()} disabled={loading}>
            {loading ? '保存中…' : '保存配置'}
          </button>
        </>
      }
    >
      <div className="ms-grid">
        <div className="ms-row">
          <label htmlFor="ph-target">默认目标成片时长（秒）</label>
          <input
            id="ph-target"
            type="number"
            min={8}
            max={180}
            value={target}
            onChange={(e) => setTarget(Number(e.target.value) || 30)}
          />
        </div>
        <p className="ms-help">
          运行环境：ffmpeg {ffmpegOk ? '可用' : '缺失'}；ASR{' '}
          {asrOk ? `可用（${asrProvider || 'configured'}）` : '不可用'}；视觉{' '}
          {visionOk ? `可用（${model || '已配置'}）` : '不可用'}。ASR 依赖「字幕提取」模块配置。
        </p>

        <div className="ms-row ms-row--full">
          <label htmlFor="ph-vr-base">视觉中转站 Base URL</label>
          <input
            id="ph-vr-base"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://api.exchangetoken.ai/v1"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label htmlFor="ph-vr-key">API Key{hasKey ? '（已配置）' : ''}</label>
          <input
            id="ph-vr-key"
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            autoComplete="new-password"
          />
        </div>

        <div className="ms-row ms-row--full">
          <label htmlFor="ph-vr-model-select">精品视觉模型（中转站列表）</label>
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
            placeholder="筛选模型名，如 flash / lite / gemini"
          />
          <select
            id="ph-vr-model-select"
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
          <label htmlFor="ph-vr-model" style={{ marginTop: 10 }}>
            当前模型（可手改）
          </label>
          <input
            id="ph-vr-model"
            list="ph-vr-model-datalist"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="gemini-3.5-flash-lite"
          />
          <datalist id="ph-vr-model-datalist">
            {models.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
          <p className="ms-hint" style={{ marginTop: 6 }}>
            选「精品」质量时用此模型给候选镜头打视觉分。配置与「视频审核」共用，改一处两边生效。
          </p>
        </div>
      </div>
    </ModuleSettingsLayout>
  );
}
