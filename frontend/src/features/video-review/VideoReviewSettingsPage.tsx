import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { videoReviewApi } from '../../api/videoReview';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';
import ReviewStandardHelp from '../../components/ReviewStandardHelp';

export default function VideoReviewSettingsPage() {
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('********');
  const [model, setModel] = useState('');
  const [modelFilter, setModelFilter] = useState('');
  const [models, setModels] = useState<string[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [ffmpegDir, setFfmpegDir] = useState('');
  const [ffmpegResolved, setFfmpegResolved] = useState('');
  const [lang, setLang] = useState('');
  const [mode, setMode] = useState('balanced');
  const [blooper, setBlooper] = useState(true);
  const [cncheck, setCncheck] = useState(true);
  const [stylecheck, setStylecheck] = useState(true);
  const [contcheck, setContcheck] = useState(true);
  const [violcheck, setViolcheck] = useState(true);
  const [violRegion, setViolRegion] = useState('general');
  const [supportedViolRegions, setSupportedViolRegions] = useState<string[]>([]);
  const [hasKey, setHasKey] = useState(false);
  const [modelLocked, setModelLocked] = useState(true);
  const [artifactRoot, setArtifactRoot] = useState('');
  const [canEdit, setCanEdit] = useState(false);
  const [missing, setMissing] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const filteredModels = useMemo(() => {
    const q = modelFilter.trim().toLowerCase();
    if (!q) return models;
    return models.filter((m) => m.toLowerCase().includes(q));
  }, [models, modelFilter]);

  async function refresh() {
    const s = await videoReviewApi.getSettings();
    setCanEdit(s.can_edit_shared === true);
    setMissing(s.missing_config || []);
    setBaseUrl(s.api_base_url || '');
    setApiKey(s.api_key_masked || '********');
    setModel(s.model_name || '');
    setModelLocked(s.model_locked !== false);
    setFfmpegDir(s.ffmpeg_dir || '');
    setFfmpegResolved(s.ffmpeg_resolved || '');
    setLang(s.default_lang || '');
    setMode(s.default_mode || 'balanced');
    setBlooper(s.default_blooper !== false);
    setCncheck(s.default_cncheck !== false);
    setStylecheck(s.default_stylecheck !== false);
    setContcheck(s.default_contcheck !== false);
    setViolcheck(s.default_violcheck !== false);
    setViolRegion(s.default_viol_region || 'general');
    setSupportedViolRegions(s.supported_viol_regions || []);
    setHasKey(Boolean(s.has_api_key));
    setArtifactRoot(s.artifact_root || '');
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
        await refresh();
        // Model discovery is explicit and restricted to shared-config administrators.
      } catch (e) {
        setBanner({ type: 'err', text: e instanceof Error ? e.message : '加载失败' });
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function save() {
    if (violRegion === 'youtube_channel' && !supportedViolRegions.includes('youtube_channel')) {
      setBanner({type: 'err', text: '视频审核后端尚未升级 YouTube V1.0；已阻止保存，以免被改成通用规则'});
      return;
    }
    if (!canEdit || !window.confirm("这是公司共享配置，保存会影响所有同事。确认修改？")) return;
    setLoading(true);
    setBanner(null);
    try {
      await videoReviewApi.updateSettings({
        api_base_url: baseUrl.trim(),
        api_key: apiKey,
        ...(modelLocked ? {} : { model_name: model.trim() }),
        ffmpeg_dir: ffmpegDir.trim(),
        default_lang: lang.trim(),
        default_mode: mode,
        default_blooper: blooper,
        default_cncheck: cncheck,
        default_stylecheck: stylecheck,
        default_contcheck: contcheck,
        default_violcheck: violcheck,
        default_viol_region: violRegion,
      });
      await refresh();
      setBanner({
        type: 'ok',
        text: modelLocked
          ? `已保存（模型已锁定：${model.trim() || '—'}）`
          : `已保存；当前模型 ${model.trim() || '（空）'}`,
      });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Tools · Settings"
      title="视频审核 · 配置"
      description="API / 模型从中转站拉取可选列表；配置存 MySQL `vr_settings`；报告在 data/tools/video-review。"
      backTo="/tools/video-review"
      backLabel="返回视频审核"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/tools/video-review">
            取消
          </Link>
          <button type="button" className="ms-btn" onClick={save} disabled={loading || !canEdit}>
            {loading ? '保存中…' : '保存配置'}
          </button>
        </>
      }
    >
      <p className="ms-hint">公司共享配置：{canEdit ? "已获视频审核模块权限，可以修改配置；保存将影响使用共享配置的同事。" : "当前不可修改，请确认已获得视频审核模块权限并正常登录。"}</p>
      {missing.length > 0 ? <p role="alert" className="ms-banner ms-banner--err">缺少 {missing.join("、")}，请由视频审核模块的获授权用户补充配置。</p> : null}
      <fieldset className="ms-grid" disabled={!canEdit} style={{ border: 0, padding: 0, margin: 0 }}>
        <div className="ms-row ms-row--full">
          <label htmlFor="vr-base">API Base URL</label>
          <input
            id="vr-base"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://api.exchangetoken.ai/v1"
          />
        </div>
        <div className="ms-row ms-row--full">
          <label htmlFor="vr-key">API Key{hasKey ? '（已配置）' : ''}</label>
          <input
            id="vr-key"
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            autoComplete="new-password"
          />
        </div>

        <div className="ms-row ms-row--full">
          <label htmlFor="vr-model-select">模型（中转站列表自选）</label>
          {modelLocked ? (
            <p className="ms-hint" style={{ marginTop: 6, marginBottom: 0 }}>
              模型已锁定，任何人无法在此修改（含保存配置 / API）。
            </p>
          ) : (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
              <button
                type="button"
                className="ms-btn ms-btn--ghost"
                disabled={modelsLoading || !canEdit}
                onClick={() => void refreshModels()}
              >
                {modelsLoading ? '拉取中…' : '刷新模型列表'}
              </button>
              <span className="ms-hint" style={{ alignSelf: 'center', margin: 0 }}>
                {models.length ? `共 ${models.length} 个` : '尚未拉取到模型'}
              </span>
            </div>
          )}
          {!modelLocked && (
            <input
              style={{ marginTop: 8 }}
              value={modelFilter}
              onChange={(e) => setModelFilter(e.target.value)}
              placeholder="筛选模型名，如 flash / lite / gemini"
            />
          )}
          <select
            id="vr-model-select"
            style={{ marginTop: 8 }}
            value={models.includes(model) ? model : model || ''}
            onChange={(e) => {
              if (e.target.value) setModel(e.target.value);
            }}
            disabled={modelLocked || (!filteredModels.length && !models.length)}
          >
            {modelLocked ? (
              <option value={model}>{model || '（未配置）'}</option>
            ) : (
              <>
                <option value="">{models.length ? '— 从列表选择 —' : '— 请先刷新模型列表 —'}</option>
                {(filteredModels.length ? filteredModels : models).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </>
            )}
          </select>
          <label htmlFor="vr-model" style={{ marginTop: 10 }}>
            {modelLocked ? '当前模型（已锁定）' : '当前模型（可手改）'}
          </label>
          <input
            id="vr-model"
            list={modelLocked ? undefined : 'vr-model-datalist'}
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="gemini-3.5-flash-lite"
            readOnly={modelLocked}
            disabled={modelLocked}
          />
          {!modelLocked && (
            <datalist id="vr-model-datalist">
              {models.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          )}
          <p className="ms-hint" style={{ marginTop: 6 }}>
            {modelLocked
              ? '如需换模型，请管理员在服务器 .env 设置 VIDEO_REVIEW_LOCK_MODEL=0 后重启，再改回 1。'
              : '下拉选自中转站；也可直接输入模型 ID。保存后审核任务使用该模型。'}
          </p>
        </div>

        <div className="ms-row">
          <label htmlFor="vr-mode">默认运行模式</label>
          <select id="vr-mode" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="fast">快速</option>
            <option value="balanced">均衡</option>
            <option value="low">低配</option>
          </select>
        </div>
        <div className="ms-row">
          <label htmlFor="vr-lang">默认语种代码</label>
          <input
            id="vr-lang"
            value={lang}
            onChange={(e) => setLang(e.target.value)}
            placeholder="空=自动 / en / es / pt…"
          />
        </div>
        <div className="ms-row">
          <div className="review-rule-heading">
            <label htmlFor="vr-region">默认审核标准</label>
            <ReviewStandardHelp />
          </div>
          <select id="vr-region" value={violRegion} onChange={(e) => setViolRegion(e.target.value)}>
            <option value="general">通用</option>
            <option value="low">宽松</option>
            <option value="high">严格</option>
            <option value="metap">Meta 投放</option>
            <option value="youtube_channel" disabled={!supportedViolRegions.includes('youtube_channel')}>YouTube 频道</option>
          </select>
        </div>
        <div className="ms-row ms-row--full">
          <label htmlFor="vr-ff">ffmpeg 目录（项目内）</label>
          <input
            id="vr-ff"
            value={ffmpegDir}
            onChange={(e) => setFfmpegDir(e.target.value)}
            placeholder="vendor/ffmpeg/arm64"
          />
          {ffmpegResolved ? (
            <p className="ms-hint" style={{ marginTop: 6 }}>
              实际解析：{ffmpegResolved}
            </p>
          ) : null}
        </div>
        <div className="ms-row ms-row--full">
          <label>默认检测项</label>
          <div style={{ display: 'grid', gap: 8, marginTop: 6 }}>
            {(
              [
                [blooper, setBlooper, '穿帮镜头'],
                [cncheck, setCncheck, '中国元素'],
                [stylecheck, setStylecheck, '字幕版式'],
                [contcheck, setContcheck, '连续性'],
                [violcheck, setViolcheck, '违规素材'],
              ] as const
            ).map(([val, setVal, label]) => (
              <label key={label} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <input type="checkbox" checked={val} onChange={(e) => setVal(e.target.checked)} />
                {label}
              </label>
            ))}
          </div>
        </div>
      </fieldset>
      <p className="ms-hint">
        产物目录：{artifactRoot || 'data/tools/video-review'}。模型默认锁定；解锁需
        `VIDEO_REVIEW_LOCK_MODEL=0`。
      </p>
    </ModuleSettingsLayout>
  );
}
