import { useEffect, useState } from 'react';
import {
  subtitleExtractApi,
  type JobDetail,
  type SubtitleJob,
  type TranscribeResult,
} from '../../api/subtitleExtract';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import '../module-settings/module-settings.css';
import './subtitle-extract.css';

type ResultTab = 'text' | 'srt' | 'segments';

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

function statusLabel(status?: string | null) {
  if (status === 'success') return '成功';
  if (status === 'failed') return '失败';
  if (status === 'running') return '进行中';
  return status || '未知';
}

export default function SubtitleExtractPage() {
  const [jobs, setJobs] = useState<SubtitleJob[]>([]);
  const [result, setResult] = useState<TranscribeResult | JobDetail | null>(null);
  const [activeJobId, setActiveJobId] = useState('');
  const [language, setLanguage] = useState('zh');
  const [asrReady, setAsrReady] = useState(true);
  const [provider, setProvider] = useState('local');
  const [ffmpeg, setFfmpeg] = useState(false);
  const [model, setModel] = useState('base');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState('');
  const [tab, setTab] = useState<ResultTab>('text');
  const [dragOver, setDragOver] = useState(false);

  async function refresh() {
    const m = await subtitleExtractApi.meta();
    setJobs(m.jobs || []);
    setProvider(m.asr_provider || 'local');
    setFfmpeg(Boolean(m.ffmpeg_available));
    setModel(m.asr_model || 'base');
    if (m.default_language) setLanguage(m.default_language);
    const prov = m.asr_provider || 'local';
    if (prov === 'local') {
      setAsrReady(m.local_asr_available !== false && m.asr_ready !== false);
    } else {
      setAsrReady(Boolean(m.asr_ready ?? m.has_asr_api_key));
    }
  }

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
  }, []);

  async function pollJob(jobId: string): Promise<JobDetail> {
    for (let i = 0; i < 240; i++) {
      await sleep(i < 3 ? 800 : 2000);
      const j = await subtitleExtractApi.getJob(jobId);
      setResult(j);
      setActiveJobId(jobId);
      await refresh().catch(() => undefined);
      if (j.status === 'success' || j.status === 'failed') return j;
      setSummary(`${j.source_name || jobId} · 转写中…`);
    }
    throw new Error('转写超时，请稍后在任务列表查看状态');
  }

  async function onUpload(file: File | null) {
    if (!file) return;
    if (!asrReady) {
      setError(
        provider === 'cloud'
          ? '请先在「模块配置」填写 ASR API Key，或改用本机模式'
          : '本机 ASR 未就绪，请 pip install faster-whisper 后重启后端',
      );
      return;
    }
    setLoading(true);
    setError('');
    setSummary('已提交，排队转写中…');
    setResult(null);
    setActiveJobId('');
    setTab('text');
    try {
      const r = await subtitleExtractApi.transcribe(file, language || undefined);
      setResult(r);
      if (r.job_id) setActiveJobId(r.job_id);
      await refresh();
      if (r.status === 'running' && r.job_id) {
        setSummary(r.message || '已提交转写，请稍候（本机首次会下载模型）');
        const done = await pollJob(r.job_id);
        if (done.status === 'failed') {
          setError(done.error_summary || '转写失败');
          setSummary('');
        } else {
          setError('');
          setSummary(
            `${done.source_name || file.name} · ${done.segment_count ?? 0} 段` +
              (done.duration_sec != null ? ` · ${Number(done.duration_sec).toFixed(1)}s` : ''),
          );
        }
      } else if (r.status === 'failed') {
        setError('转写失败');
        setSummary('');
      } else {
        setSummary(
          `${r.source_name || file.name} · ${r.segment_count ?? 0} 段` +
            (r.duration_sec != null ? ` · ${Number(r.duration_sec).toFixed(1)}s` : ''),
        );
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '转写失败');
      setSummary('');
    } finally {
      setLoading(false);
      await refresh().catch(() => undefined);
    }
  }

  async function openJob(jobId: string) {
    setLoading(true);
    setError('');
    setSummary('');
    setActiveJobId(jobId);
    setTab('text');
    try {
      let r = await subtitleExtractApi.getJob(jobId);
      setResult(r);
      if (r.status === 'running') {
        setSummary(`${r.source_name || jobId} · 转写中…`);
        r = await pollJob(jobId);
      }
      if (r.status === 'failed') {
        setError(r.error_summary || '转写失败');
        setSummary('');
      } else if (r.status === 'success') {
        setError('');
        setSummary(`${r.source_name || jobId} · ${r.segment_count ?? 0} 段`);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取失败');
    } finally {
      setLoading(false);
      await refresh().catch(() => undefined);
    }
  }

  const segments = result?.segments || [];
  const srt = (result as TranscribeResult)?.srt || (result as JobDetail)?.srt_preview || '';
  const textBody =
    result?.text || (result?.status === 'running' ? '转写中…' : '');
  const srtBody = srt || (result?.status === 'running' ? '转写中…' : '');

  return (
    <main className="se-page">
      <header className="se-hero">
        <div className="se-hero-top">
          <h1>字幕提取</h1>
          <SettingsNavLink to="/tools/subtitle-extract/settings" />
        </div>
        <div className="se-meta">
          <span className={`se-chip${provider === 'local' ? ' is-ok' : ''}`}>
            {provider === 'local' ? '本机' : '云端'}
          </span>
          <span className="se-chip">模型 {model}</span>
          <span className={`se-chip${ffmpeg ? ' is-ok' : ' is-warn'}`}>
            {ffmpeg ? '转码就绪' : '无转码'}
          </span>
          {!asrReady && <span className="se-chip is-warn">引擎未就绪</span>}
        </div>
      </header>

      {(error || summary) && (
        <div className={`se-flash ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      <section
        className={`se-drop${dragOver ? ' is-over' : ''}${loading ? ' is-busy' : ''}${!asrReady ? ' is-warn' : ''}`}
        onDragEnter={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragOver={(e) => e.preventDefault()}
        onDragLeave={(e) => {
          if (e.currentTarget === e.target) setDragOver(false);
        }}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          if (loading) return;
          void onUpload(e.dataTransfer.files?.[0] || null);
        }}
      >
        <div className="se-drop-copy">
          <strong>{loading ? '转写进行中' : '拖入音视频，或点击上传'}</strong>
          <p>支持 mp3 / wav / m4a / mp4 / webm；mov、mkv 会自动转码。本机首次会下载模型。</p>
        </div>
        <div className="se-drop-actions">
          <label className="se-field">
            <span>语言</span>
            <select value={language} onChange={(e) => setLanguage(e.target.value)} disabled={loading}>
              <option value="zh">中文</option>
              <option value="en">英文</option>
              <option value="auto">自动检测</option>
              <option value="ja">日语</option>
              <option value="ko">韩语</option>
            </select>
          </label>
          <label className={`se-upload${loading ? ' is-busy' : ''}${!asrReady ? ' is-warn' : ''}`}>
            <input
              type="file"
              accept="audio/*,video/*,.mp3,.wav,.m4a,.mp4,.mov,.mkv,.webm"
              disabled={loading || !asrReady}
              onChange={(e) => {
                const f = e.target.files?.[0] || null;
                e.target.value = '';
                void onUpload(f);
              }}
            />
            {loading ? '转写中…' : asrReady ? '选择文件' : '引擎未就绪'}
          </label>
        </div>
      </section>

      <div className="se-workspace">
        <aside className="se-panel">
          <div className="se-panel-head">
            <h2>近期任务</h2>
            <span>{jobs.length}</span>
          </div>
          {!jobs.length ? (
            <p className="se-empty">还没有任务，上传后会出现在这里</p>
          ) : (
            <ul className="se-job-list">
              {jobs.map((j) => (
                <li key={j.job_id}>
                  <button
                    type="button"
                    className={`se-job${activeJobId === j.job_id ? ' is-on' : ''}`}
                    onClick={() => j.job_id && openJob(j.job_id)}
                    disabled={loading}
                  >
                    <div className="se-job-top">
                      <span className="se-job-name">{j.source_name || j.job_id}</span>
                      <span className={`se-badge is-${j.status || 'mute'}`}>{statusLabel(j.status)}</span>
                    </div>
                    <span className="se-job-meta">
                      {j.segment_count ?? 0} 段
                      {j.created_at ? ` · ${j.created_at}` : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section className="se-panel se-panel--result">
          <div className="se-panel-head">
            <h2>字幕预览</h2>
            {result ? (
              <div className="se-tabs" role="tablist">
                {(
                  [
                    ['text', '纯文本'],
                    ['srt', 'SRT'],
                    ['segments', `分段${segments.length ? ` ${segments.length}` : ''}`],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    role="tab"
                    className={tab === id ? 'is-on' : undefined}
                    aria-selected={tab === id}
                    onClick={() => setTab(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          {!result ? (
            <div className="se-placeholder">
              <p>选择左侧任务，或上传新文件查看字幕</p>
            </div>
          ) : (
            <>
              <div className="se-result-meta">
                <strong>{result.source_name || result.job_id}</strong>
                <span>
                  {statusLabel(result.status)}
                  {result.language ? ` · ${result.language}` : ''}
                  {result.duration_sec != null ? ` · ${Number(result.duration_sec).toFixed(1)}s` : ''}
                </span>
                {result.files?.length ? <span>产物 {result.files.join(' · ')}</span> : null}
              </div>

              {tab === 'text' && (
                <pre className="se-pre">{textBody || '（无文本）'}</pre>
              )}
              {tab === 'srt' && <pre className="se-pre">{srtBody || '（无字幕）'}</pre>}
              {tab === 'segments' && (
                <div className="se-segments">
                  {!segments.length ? (
                    <p className="se-empty">暂无分段</p>
                  ) : (
                    <ol>
                      {segments.slice(0, 80).map((s, i) => (
                        <li key={`${s.id ?? i}-${s.start}`}>
                          <time>
                            {Number(s.start || 0).toFixed(1)}–{Number(s.end || 0).toFixed(1)}s
                          </time>
                          <span>{s.text}</span>
                        </li>
                      ))}
                    </ol>
                  )}
                  {segments.length > 80 ? <p className="se-empty">仅显示前 80 段</p> : null}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </main>
  );
}
