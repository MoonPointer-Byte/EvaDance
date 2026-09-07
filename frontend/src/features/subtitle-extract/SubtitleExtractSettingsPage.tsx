import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { subtitleExtractApi } from '../../api/subtitleExtract';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

const LOCAL_MODELS = ['tiny', 'base', 'small', 'medium', 'large-v3'];

export default function SubtitleExtractSettingsPage() {
  const [provider, setProvider] = useState<'local' | 'cloud'>('local');
  const [apiBase, setApiBase] = useState('https://api.openai.com/v1');
  const [apiKey, setApiKey] = useState('');
  const [masked, setMasked] = useState('');
  const [model, setModel] = useState('base');
  const [language, setLanguage] = useState('zh');
  const [formats, setFormats] = useState('srt,vtt,json,txt');
  const [ffmpeg, setFfmpeg] = useState(false);
  const [localOk, setLocalOk] = useState(false);
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await subtitleExtractApi.getSettings();
    const p = (s.asr_provider === 'cloud' ? 'cloud' : 'local') as 'local' | 'cloud';
    setProvider(p);
    setApiBase(s.asr_api_base || 'https://api.openai.com/v1');
    setMasked(s.asr_api_key_masked || '');
    setApiKey('');
    setModel(s.asr_model || (p === 'local' ? 'base' : 'whisper-1'));
    setLanguage(s.default_language || 'zh');
    setFormats(s.output_formats || 'srt,vtt,json,txt');
    setFfmpeg(Boolean(s.ffmpeg_available));
    setLocalOk(Boolean(s.local_asr_available));
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await subtitleExtractApi.updateSettings({
        asr_provider: provider,
        asr_api_base: apiBase.trim(),
        asr_api_key: apiKey.trim() || undefined,
        asr_model: model.trim(),
        default_language: language.trim(),
        output_formats: formats.trim(),
      });
      await refresh();
      setBanner({
        type: 'ok',
        text: provider === 'local' ? '已保存：本机' : '已保存：云端',
      });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      banner={banner}
      roomy
      footerInCard
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/tools/subtitle-extract">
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
          <label htmlFor="se-provider">转写方式</label>
          <select
            id="se-provider"
            value={provider}
            onChange={(e) => {
              const next = e.target.value === 'cloud' ? 'cloud' : 'local';
              setProvider(next);
              setModel(next === 'local' ? 'base' : 'whisper-1');
            }}
          >
            <option value="local">本机</option>
            <option value="cloud">云端</option>
          </select>
          {provider === 'local' && !localOk ? (
            <p className="ms-hint">请先安装：pip install faster-whisper</p>
          ) : null}
          {provider === 'cloud' ? (
            <p className="ms-hint">会请求你配置的 API Base，消耗对方额度</p>
          ) : null}
        </div>
        {provider === 'cloud' && (
          <>
            <div className="ms-row">
              <label htmlFor="se-base">ASR API Base</label>
              <input
                id="se-base"
                value={apiBase}
                onChange={(e) => setApiBase(e.target.value)}
                placeholder="https://api.openai.com/v1"
              />
            </div>
            <div className="ms-row">
              <label htmlFor="se-key">ASR API Key</label>
              <input
                id="se-key"
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={masked ? masked : '尚未配置，请填写 API Key'}
                autoComplete="off"
              />
              <p className="ms-hint">留空表示不修改现有密钥</p>
            </div>
          </>
        )}

        <div className="ms-row">
          <label htmlFor="se-model">模型</label>
          {provider === 'local' ? (
            <select id="se-model" value={model} onChange={(e) => setModel(e.target.value)}>
              {LOCAL_MODELS.map((m) => (
                <option key={m} value={m}>
                  {m}
                  {m === 'base' ? '（推荐）' : ''}
                  {m === 'tiny' ? '（最快）' : ''}
                  {m === 'small' ? '（更准、更慢）' : ''}
                </option>
              ))}
            </select>
          ) : (
            <input
              id="se-model"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="whisper-1"
            />
          )}
        </div>
        <div className="ms-row">
          <label htmlFor="se-lang">默认语言</label>
          <select id="se-lang" value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="zh">zh</option>
            <option value="en">en</option>
            <option value="auto">auto</option>
            <option value="ja">ja</option>
            <option value="ko">ko</option>
          </select>
        </div>
        <div className="ms-row">
          <label htmlFor="se-fmt">输出格式</label>
          <input
            id="se-fmt"
            value={formats}
            onChange={(e) => setFormats(e.target.value)}
            placeholder="srt,vtt,json,txt"
          />
          <p className="ms-hint">
            逗号分隔：srt / vtt / json / txt
            {ffmpeg ? ' · 转码可用' : ' · 请 pip install imageio-ffmpeg'}
          </p>
        </div>
      </div>
    </ModuleSettingsLayout>
  );
}
