import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { videoReviewApi } from '../../api/videoReview';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function VideoReviewSettingsPage() {
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('********');
  const [model, setModel] = useState('');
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
  const [hasKey, setHasKey] = useState(false);
  const [artifactRoot, setArtifactRoot] = useState('');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await videoReviewApi.getSettings();
    setBaseUrl(s.api_base_url || '');
    setApiKey(s.api_key_masked || '********');
    setModel(s.model_name || '');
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
    setHasKey(Boolean(s.has_api_key));
    setArtifactRoot(s.artifact_root || '');
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await videoReviewApi.updateSettings({
        api_base_url: baseUrl.trim(),
        api_key: apiKey,
        model_name: model.trim(),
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
      setBanner({ type: 'ok', text: '已保存到数据库 vr_settings' });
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
      description="全部配置存 MySQL `vr_settings`；ffmpeg 使用项目 vendor；报告落在 data/tools/video-review。"
      backTo="/tools/video-review"
      backLabel="返回视频审核"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/tools/video-review">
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
        <div className="ms-row">
          <label htmlFor="vr-model">模型</label>
          <input id="vr-model" value={model} onChange={(e) => setModel(e.target.value)} />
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
          <label htmlFor="vr-region">默认投放标准</label>
          <select id="vr-region" value={violRegion} onChange={(e) => setViolRegion(e.target.value)}>
            <option value="general">通用</option>
            <option value="low">宽松</option>
            <option value="high">严格</option>
            <option value="metap">Meta 投放</option>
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
      </div>
      <p className="ms-hint">
        产物目录：{artifactRoot || 'data/tools/video-review'}。可选种子：`.env` 的 VIDEO_REVIEW_*（首次写入
        DB 后以页面为准）。
      </p>
    </ModuleSettingsLayout>
  );
}
