import { useEffect, useMemo, useRef, useState } from 'react';
import {
  videoReviewApi,
  type ReportPreview,
  type VideoReviewJob,
} from '../../api/videoReview';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import '../module-settings/module-settings.css';
import './video-review.css';

const LANGS = [
  { code: '', label: '自动' },
  { code: 'en', label: 'EN' },
  { code: 'es', label: 'ES' },
  { code: 'pt', label: 'PT' },
  { code: 'zh', label: 'ZH' },
  { code: 'ar', label: 'AR' },
  { code: 'th', label: 'TH' },
  { code: 'ko', label: 'KO' },
  { code: 'vi', label: 'VI' },
  { code: 'id', label: 'ID' },
  { code: 'fr', label: 'FR' },
];

type ModalKind = 'log' | 'jobs' | 'report' | null;

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

function statusLabel(status?: string | null) {
  if (status === 'success') return '成功';
  if (status === 'failed') return '失败';
  if (status === 'running') return '进行中';
  return status || '未知';
}

function cellText(v: unknown) {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

export default function VideoReviewPage() {
  const [pathsText, setPathsText] = useState('');
  const [scanCount, setScanCount] = useState<number | null>(null);
  const [mode, setMode] = useState('balanced');
  const [lang, setLang] = useState('');
  const [blooper, setBlooper] = useState(true);
  const [cncheck, setCncheck] = useState(true);
  const [stylecheck, setStylecheck] = useState(true);
  const [contcheck, setContcheck] = useState(true);
  const [violcheck, setViolcheck] = useState(true);
  const [violRegion, setViolRegion] = useState('general');
  const [jobs, setJobs] = useState<VideoReviewJob[]>([]);
  const [active, setActive] = useState<VideoReviewJob | null>(null);
  const [hasKey, setHasKey] = useState(false);
  const [ffmpegOk, setFfmpegOk] = useState(false);
  const [engineOk, setEngineOk] = useState(true);
  const [model, setModel] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState('');
  const [modal, setModal] = useState<ModalKind>(null);
  const [preview, setPreview] = useState<ReportPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [reportIdx, setReportIdx] = useState(0);
  const [sheetIdx, setSheetIdx] = useState(0);
  const logRef = useRef<HTMLPreElement>(null);
  const pollStop = useRef(false);

  const inputs = useMemo(
    () =>
      pathsText
        .split(/\n+/)
        .map((s) => s.trim().replace(/^['"]|['"]$/g, ''))
        .filter(Boolean),
    [pathsText],
  );

  const reportCount = active?.report_paths?.length || 0;

  async function refresh() {
    const m = await videoReviewApi.meta();
    setJobs(m.jobs || []);
    setHasKey(Boolean(m.has_api_key));
    setFfmpegOk(Boolean(m.ffmpeg_available));
    setEngineOk(m.engine_ready !== false);
    setModel(m.model_name || '');
    if (m.default_mode) setMode(m.default_mode);
    if (typeof m.default_lang === 'string') setLang(m.default_lang);
    if (typeof m.default_blooper === 'boolean') setBlooper(m.default_blooper);
    if (typeof m.default_cncheck === 'boolean') setCncheck(m.default_cncheck);
    if (typeof m.default_stylecheck === 'boolean') setStylecheck(m.default_stylecheck);
    if (typeof m.default_contcheck === 'boolean') setContcheck(m.default_contcheck);
    if (typeof m.default_violcheck === 'boolean') setViolcheck(m.default_violcheck);
    if (m.default_viol_region) setViolRegion(m.default_viol_region);
    return m;
  }

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
    return () => {
      pollStop.current = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (modal === 'log' && logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [active?.logs, modal]);

  async function openReportPreview(jobId: string, idx = 0, sheet = 0) {
    setPreviewLoading(true);
    setError('');
    try {
      const data = await videoReviewApi.previewReport(jobId, { idx, sheet, limit: 400 });
      setPreview(data);
      setReportIdx(idx);
      setSheetIdx(data.sheet_index ?? sheet);
      setModal('report');
    } catch (e) {
      setError(e instanceof Error ? e.message : '预览失败');
    } finally {
      setPreviewLoading(false);
    }
  }

  async function onScan() {
    setError('');
    try {
      const r = await videoReviewApi.scan(inputs);
      setScanCount(r.count);
      if (r.invalid?.length) setError(`无效路径 ${r.invalid.length} 条`);
      setSummary(r.count ? `扫描到 ${r.count} 个视频` : '未找到视频文件');
    } catch (e) {
      setError(e instanceof Error ? e.message : '扫描失败');
    }
  }

  async function onPick() {
    setError('');
    try {
      const r = await videoReviewApi.pick();
      if (r.cancelled) return;
      const next = [...inputs, ...(r.paths || [])];
      setPathsText(Array.from(new Set(next)).join('\n'));
      setSummary(`已选择 ${r.paths?.length || 0} 个文件夹`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '选择文件夹失败');
    }
  }

  async function pollJob(jobId: string) {
    pollStop.current = false;
    setModal('log');
    for (let i = 0; i < 3600; i++) {
      if (pollStop.current) return;
      await sleep(i < 2 ? 600 : 1500);
      const j = await videoReviewApi.getJob(jobId);
      setActive(j);
      await refresh().catch(() => undefined);
      if (j.status === 'success' || j.status === 'failed') {
        if (j.status === 'failed') {
          setError(j.error_summary || '审核失败');
          setSummary(j.error_summary || '失败');
        } else {
          setError('');
          setSummary(`完成 · 报告 ${(j.report_paths || []).length} 份`);
          if ((j.report_paths || []).length > 0) {
            await openReportPreview(jobId, 0, 0);
          }
        }
        setLoading(false);
        return;
      }
      setSummary(`${j.video_count || '?'} 集 · 审核中…`);
    }
    setLoading(false);
    setError('轮询超时，请在「近期任务」查看');
  }

  async function onStart() {
    if (!hasKey) {
      setError('请先在「模块配置」填写 API Key');
      return;
    }
    if (!ffmpegOk) {
      setError('未检测到 ffmpeg，请安装或在模块配置指定目录');
      return;
    }
    setLoading(true);
    setError('');
    setSummary('正在启动…');
    setActive(null);
    setPreview(null);
    try {
      const r = await videoReviewApi.start({
        inputs,
        mode,
        lang,
        blooper,
        cncheck,
        stylecheck,
        contcheck,
        violcheck,
        viol_region: violRegion,
      });
      setSummary(r.message || '已启动');
      if (r.job_id) {
        setActive({ job_id: r.job_id, status: 'running', logs: [] });
        await pollJob(r.job_id);
      } else {
        setLoading(false);
      }
    } catch (e) {
      setLoading(false);
      setError(e instanceof Error ? e.message : '启动失败');
    }
  }

  async function onStop() {
    try {
      await videoReviewApi.stop();
      setSummary('已请求停止');
    } catch (e) {
      setError(e instanceof Error ? e.message : '停止失败');
    }
  }

  async function selectJob(j: VideoReviewJob) {
    if (!j.job_id) return;
    try {
      const detail = await videoReviewApi.getJob(j.job_id);
      setActive(detail);
      setModal('log');
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取任务失败');
    }
  }

  function downloadReport(jobId: string, idx: number) {
    // attachment 强制下载，避免浏览器用 WPS 直接打开
    const a = document.createElement('a');
    a.href = videoReviewApi.reportUrl(jobId, idx);
    a.setAttribute('download', '');
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  return (
    <div className="vr-page">
      <div className="vr-hero-top">
        <div className="vr-hero">
          <h1>视频审核</h1>
          <p className="vr-lead">
            本地抽帧 + 视觉模型质检短剧成片。报告在平台内预览，日志与任务用弹窗查看，无需打开外部
            WPS。
          </p>
          <div className="vr-meta">
            <span className={`vr-chip ${hasKey ? 'is-ok' : 'is-warn'}`}>
              {hasKey ? 'API Key 已配置' : '未配置 API Key'}
            </span>
            <span className={`vr-chip ${ffmpegOk ? 'is-ok' : 'is-warn'}`}>
              ffmpeg {ffmpegOk ? '可用' : '缺失'}
            </span>
            <span className={`vr-chip ${engineOk ? 'is-ok' : 'is-warn'}`}>
              引擎 {engineOk ? '就绪' : '缺失'}
            </span>
            {model ? <span className="vr-chip">模型 {model}</span> : null}
            {active?.job_id ? (
              <span className={`vr-chip is-${active.status === 'success' ? 'ok' : active.status === 'failed' ? 'warn' : ''}`}>
                当前 {statusLabel(active.status)} · {active.job_id}
              </span>
            ) : null}
          </div>
        </div>
        <SettingsNavLink to="/tools/video-review/settings" />
      </div>

      {(error || summary) && (
        <div className={`vr-banner ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      <div className="vr-toolbar">
        <button type="button" className="vr-btn ghost" onClick={() => setModal('log')}>
          查看日志
        </button>
        <button type="button" className="vr-btn ghost" onClick={() => setModal('jobs')}>
          近期任务{jobs.length ? ` (${jobs.length})` : ''}
        </button>
        <button
          type="button"
          className="vr-btn ghost"
          disabled={!active?.job_id || reportCount === 0 || previewLoading}
          onClick={() => active?.job_id && openReportPreview(active.job_id, 0, 0)}
        >
          {previewLoading ? '加载预览…' : `预览报告${reportCount ? ` (${reportCount})` : ''}`}
        </button>
      </div>

      <div className="vr-grid">
        <section className="vr-panel">
          <h2>1 · 视频路径</h2>
          <p className="vr-hint">填写本机绝对路径（文件夹或文件，每行一个）。后端需与文件在同一台机器。</p>
          <textarea
            className="vr-textarea"
            rows={6}
            value={pathsText}
            onChange={(e) => setPathsText(e.target.value)}
            placeholder={'/Volumes/作品/某剧/\n/Users/me/Videos/ep01.mp4'}
          />
          <div className="vr-row">
            <button type="button" className="vr-btn ghost" onClick={onPick} disabled={loading}>
              选择文件夹
            </button>
            <button type="button" className="vr-btn ghost" onClick={onScan} disabled={loading || !inputs.length}>
              扫描
            </button>
            <span className="vr-count">
              {scanCount === null ? '—' : (
                <>
                  视频 <b>{scanCount}</b> 个
                </>
              )}
            </span>
          </div>
          <p className="vr-tip">支持 mp4 · mov · mkv · avi · m4v · flv · wmv · ts · webm</p>

          <h2 className="vr-sub">2 · 主语种</h2>
          <div className="vr-langs">
            {LANGS.map((l) => (
              <button
                key={l.code || 'auto'}
                type="button"
                className={`vr-lang ${lang === l.code ? 'on' : ''}`}
                onClick={() => setLang(l.code)}
              >
                {l.label}
              </button>
            ))}
          </div>
          <input
            className="vr-input"
            value={lang}
            onChange={(e) => setLang(e.target.value)}
            placeholder="其他语种代码（如 de / ru）"
          />
        </section>

        <section className="vr-panel">
          <h2>3 · 运行模式</h2>
          <div className="vr-modes">
            {(
              [
                ['fast', '快速', '多并发，赶量'],
                ['balanced', '均衡', '分批降温，更稳'],
                ['low', '低配', '单集顺序，最温和'],
              ] as const
            ).map(([id, title, desc]) => (
              <button
                key={id}
                type="button"
                className={`vr-mode ${mode === id ? 'on' : ''}`}
                onClick={() => setMode(id)}
              >
                <strong>{title}</strong>
                <span>{desc}</span>
              </button>
            ))}
          </div>

          <div className="vr-checks">
            <label>
              <input type="checkbox" checked={blooper} onChange={(e) => setBlooper(e.target.checked)} />
              穿帮镜头检测
            </label>
            <label>
              <input type="checkbox" checked={cncheck} onChange={(e) => setCncheck(e.target.checked)} />
              中国元素检查
            </label>
            <label>
              <input type="checkbox" checked={stylecheck} onChange={(e) => setStylecheck(e.target.checked)} />
              字幕版式检查
            </label>
            <label>
              <input type="checkbox" checked={contcheck} onChange={(e) => setContcheck(e.target.checked)} />
              连续性 / 画面异常
            </label>
            <label>
              <input type="checkbox" checked={violcheck} onChange={(e) => setViolcheck(e.target.checked)} />
              违规素材审核
            </label>
          </div>
          {violcheck ? (
            <label className="vr-field">
              投放区域标准
              <select value={violRegion} onChange={(e) => setViolRegion(e.target.value)}>
                <option value="general">通用</option>
                <option value="low">宽松</option>
                <option value="high">严格</option>
                <option value="metap">Meta 投放</option>
              </select>
            </label>
          ) : null}

          <div className="vr-actions">
            <button type="button" className="vr-btn primary" onClick={onStart} disabled={loading || !inputs.length}>
              {loading ? '审核中…' : '开始审核'}
            </button>
            <button type="button" className="vr-btn ghost" onClick={onStop} disabled={!loading}>
              停止
            </button>
          </div>
        </section>
      </div>

      {modal ? (
        <div className="vr-modal-backdrop" role="presentation" onClick={() => setModal(null)}>
          <div
            className={`vr-modal ${modal === 'report' ? 'vr-modal--wide' : ''}`}
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="vr-modal-head">
              <h2>
                {modal === 'log' && '运行日志'}
                {modal === 'jobs' && '近期任务'}
                {modal === 'report' && '质检报告预览'}
              </h2>
              <button type="button" className="vr-btn ghost" onClick={() => setModal(null)}>
                关闭
              </button>
            </div>

            {modal === 'log' ? (
              <div className="vr-modal-body">
                <div className="vr-modal-meta">
                  {active?.job_id ? <span className="vr-chip">任务 {active.job_id}</span> : null}
                  <span className={`vr-status is-${active?.status}`}>{statusLabel(active?.status)}</span>
                  {reportCount > 0 && active?.job_id ? (
                    <button
                      type="button"
                      className="vr-btn dl"
                      onClick={() => openReportPreview(active.job_id!, 0, 0)}
                    >
                      预览报告
                    </button>
                  ) : null}
                </div>
                <pre className="vr-log" ref={logRef}>
                  {(active?.logs || []).join('\n') || '暂无日志。开始审核后会自动打开此弹窗。'}
                </pre>
              </div>
            ) : null}

            {modal === 'jobs' ? (
              <div className="vr-modal-body">
                <div className="vr-jobs">
                  {jobs.length === 0 ? <p className="vr-hint">暂无任务</p> : null}
                  {jobs.map((j) => (
                    <div key={j.job_id} className={`vr-job-row ${active?.job_id === j.job_id ? 'on' : ''}`}>
                      <button type="button" className="vr-job" onClick={() => selectJob(j)}>
                        <span className={`vr-status is-${j.status}`}>{statusLabel(j.status)}</span>
                        <span className="vr-job-main">
                          <b>{j.video_count ?? 0} 集</b>
                          <small>{j.input_summary || j.job_id}</small>
                        </span>
                        <span className="vr-job-meta">{j.created_at}</span>
                      </button>
                      <div className="vr-job-actions">
                        <button
                          type="button"
                          className="vr-btn ghost"
                          disabled={!j.report_paths?.length}
                          onClick={() => j.job_id && openReportPreview(j.job_id, 0, 0)}
                        >
                          预览
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            {modal === 'report' ? (
              <div className="vr-modal-body">
                {!preview ? (
                  <p className="vr-hint">{previewLoading ? '加载中…' : '暂无预览数据'}</p>
                ) : (
                  <>
                    <div className="vr-modal-meta">
                      <span className="vr-chip">{preview.filename}</span>
                      <span className="vr-chip">
                        {preview.row_count} 行{preview.truncated ? '（已截断）' : ''}
                      </span>
                      {(preview.report_count || 1) > 1 ? (
                        <select
                          value={reportIdx}
                          onChange={(e) => {
                            const idx = Number(e.target.value);
                            if (preview.job_id) openReportPreview(preview.job_id, idx, 0);
                          }}
                        >
                          {Array.from({ length: preview.report_count || 1 }).map((_, i) => (
                            <option key={i} value={i}>
                              报告 {i + 1}
                            </option>
                          ))}
                        </select>
                      ) : null}
                      {(preview.sheet_names || []).length > 1 ? (
                        <select
                          value={sheetIdx}
                          onChange={(e) => {
                            const s = Number(e.target.value);
                            if (preview.job_id) openReportPreview(preview.job_id, reportIdx, s);
                          }}
                        >
                          {(preview.sheet_names || []).map((name, i) => (
                            <option key={name} value={i}>
                              {name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="vr-chip">{preview.sheet_name}</span>
                      )}
                      {preview.job_id ? (
                        <button
                          type="button"
                          className="vr-btn ghost"
                          onClick={() => downloadReport(preview.job_id!, reportIdx)}
                        >
                          下载 xlsx
                        </button>
                      ) : null}
                    </div>
                    <div className="vr-table-wrap">
                      <table className="vr-table">
                        <thead>
                          <tr>
                            {(preview.headers || []).map((h) => (
                              <th key={h}>{h}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {(preview.rows || []).map((row, ri) => (
                            <tr key={ri}>
                              {(preview.headers || []).map((_, ci) => (
                                <td key={ci}>{cellText(row[ci])}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
