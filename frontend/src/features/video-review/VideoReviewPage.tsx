import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import {
  videoReviewApi,
  type ReportPreview,
  type VideoReviewJob,
  type VideoReviewBatch,
} from '../../api/videoReview';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import ReviewStandardHelp from '../../components/ReviewStandardHelp';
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
  if (status === 'partial') return '部分完成';
  if (status === 'cancelled') return '已取消';
  if (status === 'running') return '进行中';
  return status || '未知';
}

function isTerminalReviewStatus(status?: string | null) {
  return status === 'success' || status === 'failed'
    || status === 'partial' || status === 'cancelled';
}

/** 路径/摘要 → 文件名，避免近期任务露出 /Volumes/... 本机路径 */
function fileBaseName(path: string): string {
  const cleaned = (path || '').trim().replace(/\\/g, '/').replace(/…$/, '').replace(/\.{3}$/, '');
  if (!cleaned) return '';
  const parts = cleaned.split('/').filter(Boolean);
  return parts[parts.length - 1] || cleaned;
}

function parseInputNames(summary?: string | null): string[] {
  if (!summary) return [];
  return summary
    .split(/[；;]/)
    .map((s) => fileBaseName(s))
    .filter(Boolean);
}

function jobTitle(j: VideoReviewJob): string {
  const names = parseInputNames(j.input_summary);
  const n = Number(j.video_count || names.length || 0);
  if (names.length === 1) return names[0];
  if (names.length > 1) {
    return n > names.length ? `${names[0]} 等 ${n} 个视频` : `${names[0]} 等 ${names.length} 个`;
  }
  if (n > 0) return `${n} 个视频`;
  return j.job_id || '未命名任务';
}

function jobSubtitle(j: VideoReviewJob): string {
  const names = parseInputNames(j.input_summary);
  const n = Number(j.video_count || 0);
  const id = (j.job_id || '').slice(0, 8);
  const bits: string[] = [];
  if (n > 1) bits.push(`${n} 个视频`);
  else if (n === 1 && names[0]) bits.push('1 个视频');
  if (j.mode) bits.push(String(j.mode));
  if (id) bits.push(id);
  // 多文件时副行补其余文件名
  if (names.length > 1) bits.push(names.slice(1, 3).join('、') + (names.length > 3 ? '…' : ''));
  return bits.filter(Boolean).join(' · ') || j.job_id || '';
}

function cellText(v: unknown) {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

const VIDEO_ACCEPT =
  'video/*,.mp4,.mov,.mkv,.avi,.m4v,.flv,.wmv,.ts,.webm';

function formatBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export default function VideoReviewPage() {
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const isEmbed =
    searchParams.get('embed') === '1' ||
    searchParams.get('embed') === 'true' ||
    location.pathname.startsWith('/embed/');

  const [urlText, setUrlText] = useState('');
  const [uploadedBatches, setUploadedBatches] = useState<
    { batch_id: string; batch_dir: string; count: number; totalSize: number }[]
  >([]);
  const [scanCount, setScanCount] = useState<number | null>(null);
  const [mode, setMode] = useState('balanced');
  const [lang, setLang] = useState('');
  const [blooper, setBlooper] = useState(true);
  const [cncheck, setCncheck] = useState(true);
  const [stylecheck, setStylecheck] = useState(true);
  const [contcheck, setContcheck] = useState(true);
  const [violcheck, setViolcheck] = useState(true);
  const [saveToSelectedFolder, setSaveToSelectedFolder] = useState(false);
  const [violRegion, setViolRegion] = useState('general');
  const [supportedViolRegions, setSupportedViolRegions] = useState<string[]>([]);
  const [jobs, setJobs] = useState<VideoReviewJob[]>([]);
  const [serverBatches, setServerBatches] = useState<VideoReviewBatch[]>([]);
  const [serverBatchEnabled, setServerBatchEnabled] = useState(false);
  const [batchNotice, setBatchNotice] = useState('');
  const knownBatchStates = useRef<Record<string,string>>({});
  const [active, setActive] = useState<VideoReviewJob | null>(null);
  const [hasKey, setHasKey] = useState(false);
  const [ffmpegOk, setFfmpegOk] = useState(false);
  const [engineOk, setEngineOk] = useState(true);
  const [model, setModel] = useState('');
  const [runningCount, setRunningCount] = useState(0);
  const [maxConcurrent, setMaxConcurrent] = useState(4);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState('');
  const [modal, setModal] = useState<ModalKind>(null);
  const [preview, setPreview] = useState<ReportPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [reportIdx, setReportIdx] = useState(0);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const [sheetIdx, setSheetIdx] = useState(0);
  const logRef = useRef<HTMLPreElement>(null);
  const pollStop = useRef(false);

  const inputs = useMemo(
    () => Array.from(new Set(uploadedBatches.map((b) => b.batch_dir))),
    [uploadedBatches],
  );

  const uploadedCount = useMemo(
    () => uploadedBatches.reduce((n, b) => n + b.count, 0),
    [uploadedBatches],
  );

  // Direct URL batch review remains available without a Chrome extension.
  // These are plain review links, not verified XMP asset identities.
  const urls = useMemo(() => Array.from(new Set(
    urlText.split(/\r?\n/).map((u) => u.trim()).filter(Boolean),
  )), [urlText]);

  const reportCount = active?.report_paths?.length || 0;

  async function refresh() {
    const m = await videoReviewApi.meta();
    setJobs(m.jobs || []);
    setServerBatchEnabled(m.supports_durable_batch_queue===true);
    setHasKey(Boolean(m.has_api_key));
    setFfmpegOk(Boolean(m.ffmpeg_available));
    setEngineOk(m.engine_ready !== false);
    setModel(m.model_name || '');
    setRunningCount(Number(m.running_count || 0));
    setMaxConcurrent(Number(m.max_concurrent || 4));
    if (m.default_mode) setMode(m.default_mode);
    if (typeof m.default_lang === 'string') setLang(m.default_lang);
    if (typeof m.default_blooper === 'boolean') setBlooper(m.default_blooper);
    if (typeof m.default_cncheck === 'boolean') setCncheck(m.default_cncheck);
    if (typeof m.default_stylecheck === 'boolean') setStylecheck(m.default_stylecheck);
    if (typeof m.default_contcheck === 'boolean') setContcheck(m.default_contcheck);
    if (typeof m.default_violcheck === 'boolean') setViolcheck(m.default_violcheck);
    if (m.default_viol_region) setViolRegion(m.default_viol_region);
    setSupportedViolRegions(m.supported_viol_regions || []);
    return m;
  }

  useEffect(() => {
    let active=true;
    const check = async () => {
      if (!serverBatchEnabled) return;
      try {
        const data=await videoReviewApi.batches();
        if (!active) return;
        const items=data.items || [];
        for (const entry of items) {
          const prior=knownBatchStates.current[entry.batch_id];
          if (prior === 'queued' && (entry.status === 'success' || entry.status === 'partial' || entry.status === 'attention')) {
            setBatchNotice(entry.status === 'success'
              ? `后台审核任务 ${entry.batch_id.slice(0,8)} 已完成，共 ${entry.total_items} 条视频，可在下方打开报告`
              : entry.status === 'partial'
                ? `后台审核任务 ${entry.batch_id.slice(0,8)} 已处理全部批次，但部分视频失败；请核对异常报告`
                : `后台审核任务 ${entry.batch_id.slice(0,8)} 有需要处理的批次，后续提交已安全暂停`);
          }
          knownBatchStates.current[entry.batch_id]=entry.status;
        }
        setServerBatches(items);
      } catch {
        // Intermittent VPN loss must not mark a server-owned job failed.
      }
    };
    void check();
    const interval=setInterval(()=>void check(),15000);
    return ()=>{active=false;clearInterval(interval);};
  },[serverBatchEnabled]);

  useEffect(() => {
    let mounted = true;
    // Reattach the UI to a server-owned review after reload, VPN reconnect,
    // or Chrome service worker suspension. A browser tab never owns the job.
    void refresh().then((meta) => {
      const ongoing = (meta.jobs || []).find((j) => j.status === 'running' && j.job_id);
      if (mounted && ongoing?.job_id) {
        setActive(ongoing);
        setLoading(true);
        void pollJob(ongoing.job_id);
      }
    }).catch((e: Error) => {
      if (mounted) setError(e.message);
    });
    return () => {
      mounted = false;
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

  async function onUploadFiles(fileList: FileList | File[] | null) {
    // 必须立刻拷成 File[]：若先清空 input.value，活的 FileList 会变成空（点「打开」像没上传）
    const all = Array.isArray(fileList) ? fileList.slice() : Array.from(fileList || []);
    // 取消对话框时为空，不要报错
    if (!all.length) return;

    const isVideo = (f: File) => {
      const rel =
        'webkitRelativePath' in f && typeof f.webkitRelativePath === 'string'
          ? f.webkitRelativePath
          : '';
      const name = `${rel || f.name || ''}`.toLowerCase();
      if (/\.(mp4|mov|mkv|avi|m4v|flv|wmv|ts|webm)$/.test(name)) return true;
      const t = (f.type || '').toLowerCase();
      return t.startsWith('video/');
    };
    const files = all.filter(isVideo);
    if (!files.length) {
      setError(
        `已选 ${all.length} 个文件，但没有支持的视频（mp4 / mov / mkv / avi / m4v / flv / wmv / ts / webm）`,
      );
      return;
    }
    setUploading(true);
    setError('');
    setSummary(
      `正在上传 ${files.length} 个视频到服务器…` +
        (files.length < all.length ? `（已忽略 ${all.length - files.length} 个非视频）` : ''),
    );
    try {
      const r = await videoReviewApi.upload(files);
      const totalSize = (r.files || []).reduce((n, f) => n + (f.size || 0), 0);
      setUploadedBatches((prev) => [
        ...prev,
        { batch_id: r.batch_id, batch_dir: r.batch_dir, count: r.count, totalSize },
      ]);
      setScanCount(null);
      const skip = r.skipped?.length ? `，跳过 ${r.skipped.length} 个非视频` : '';
      setSummary(`已上传 ${r.count} 个视频到服务器${skip} · ${formatBytes(totalSize)}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '上传失败');
      setSummary('');
    } finally {
      setUploading(false);
    }
  }

  async function pollJob(jobId: string) {
    pollStop.current = false;
    setModal('log');
    let polls = 0;
    let networkFailures = 0;
    // Never declare a server job failed merely because a browser request fails.
    // The server owns its lifecycle and persisted report; polling is read-only.
    while (!pollStop.current) {
      const delay = networkFailures
        ? Math.min(30_000, 2_000 * 2 ** Math.min(networkFailures - 1, 4))
        : polls < 2 ? 600 : 3_000;
      await sleep(delay);
      if (pollStop.current) return;
      let j: VideoReviewJob;
      try {
        j = await videoReviewApi.getJob(jobId);
      } catch {
        networkFailures += 1;
        if (networkFailures === 1 || networkFailures % 8 === 0) {
          setSummary('与 EVA 服务暂时断开，后台任务不受网页轮询影响；正在自动重新连接…');
        }
        continue;
      }
      polls += 1;
      networkFailures = 0;
      setActive(j);
      // Metadata polling every ~24s, not every 1.5s for every employee.
      if (polls % 8 === 0) void refresh().catch(() => undefined);
      if (isTerminalReviewStatus(j.status)) {
        if (j.status === 'partial') {
          // A single child review is not the server-owned whole-manifest task.
          setError('');
          setSummary('仅此子任务有未完成视频：' + (j.error_summary || '请查看异常报告')
            + '。如来自整批审核，其余批次由后台继续处理，请查看下方总任务进度。');
        } else if (j.status === 'failed') {
          setError(j.error_summary || '此子任务审核失败，请检查报告');
          setSummary('此子任务审核失败，整批任务状态请以服务器任务记录为准');
        } else if (j.status === 'cancelled') {
          setSummary('任务已取消');
        } else {
          setError('');
          setSummary(`完成 · 报告 ${(j.report_paths || []).length} 份 · 已保存在 EVA 后端`);
          if ((j.report_paths || []).length > 0) {
            await openReportPreview(jobId, 0, 0);
          }
        }
        setLoading(false);
        return;
      }
      setSummary(`${j.video_count || '?'} 个视频 · EVA 后台审核中…`);
    }
  }

  async function onStart() {
    if (!inputs.length && !urls.length) {
      setError('请先上传视频，或粘贴视频直链');
      return;
    }
    if (urls.length > 40 || urls.some((u) => !/^https?:\/\//i.test(u))) {
      setError('直链每行一个，必须是 HTTP(S) 地址，单次最多 40 条');
      return;
    }
    if (violcheck && violRegion === 'youtube_channel' &&
        !supportedViolRegions.includes('youtube_channel')) {
      setError('当前视频审核后端尚未升级为 YouTube 规则 V1.0；已阻止提交，避免误用通用规则。');
      return;
    }

    if (!hasKey) {
      setError('缺少公司共享 API Key，请联系管理员补充模块配置');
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
        urls,
        mode,
        lang,
        blooper,
        cncheck,
        stylecheck,
        contcheck,
        violcheck,
        viol_region: violRegion,
        save_to_selected_folder: saveToSelectedFolder,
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
      await videoReviewApi.stop(active?.job_id);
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
    // 仅触发浏览器下载到「正在访问网页的那台电脑」，不打开服务端 WPS
    const a = document.createElement('a');
    a.href = videoReviewApi.reportUrl(jobId, idx);
    a.setAttribute('download', `video-review-report-${jobId}-${idx}.xlsx`);
    a.rel = 'noopener';
    a.target = '_self';
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  return (
    <div className={`vr-page${isEmbed ? ' is-embed' : ''}`}>
      <div className="vr-hero-top">
        <div className="vr-hero">
          <h1>视频审核{isEmbed ? ' · 悬浮' : ''}</h1>
          {!isEmbed ? (
            <p className="vr-lead">
              批量质检短剧成片并导出 Excel。
            </p>
          ) : (
            <p className="vr-lead">悬浮窗模式 · 拖入视频即可审核</p>
          )}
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
            {runningCount > 0 ? (
              <span className="vr-chip is-ok">
                并发 {runningCount}/{maxConcurrent}
              </span>
            ) : null}
            {active?.job_id ? (
              <span className={`vr-chip is-${active.status === 'success' ? 'ok' : active.status === 'failed' ? 'warn' : ''}`}>
                当前选中的子任务：{statusLabel(active.status)} · {active.job_id}
              </span>
            ) : null}
          </div>
        </div>
        {!isEmbed ? <SettingsNavLink to="/tools/video-review/settings" /> : null}
      </div>

      {(error || summary) && (
        <div className={`vr-banner ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      {serverBatchEnabled && (
        <section className="vr-panel" aria-label="服务端批量审核">
          <h2>服务端批量审核任务</h2>
          <p>整表提交后由 EVA 后台自动排队；刷新或关闭浏览器不会取消已入库的任务。</p>
          {batchNotice && <div role="status" className="vr-banner is-ok">{batchNotice}</div>}
          {serverBatches.length === 0 && <p>暂无本账号批量任务</p>}
          {serverBatches.slice(0,6).map(b => (
            <div key={b.batch_id} className="vr-banner is-ok">
              <strong>{b.is_retry ? '补审任务 · ' : '原始审核 · '}{b.status==='queued'?'后台处理中':b.status==='success'?'审核全部完成':b.status==='partial'?'已结束 · 本批次部分未完成':'需人工检查'}</strong>
              {' · '}{b.total_items} 条 · 已执行 {(b.parts.done || 0)+(b.parts.done_partial || 0)}/{b.total_parts} 批
              {' · '}{b.batch_id.slice(0,8)}
              {b.status==='queued' && <span>{' · '}{(b.parts.running || 0)+(b.parts.dispatching || 0)} 批执行中 · {b.parts.queued || 0} 批排队</span>}
              {b.status==='queued' && (b.parts.done_partial || 0)>0 && <p>已有 {b.parts.done_partial} 批存在个别视频失败；失败项已保存，剩余批次继续审核。</p>}
              {b.status==='success' && <p>全部素材审核已结束，报告已保存。</p>}
              {b.status==='partial' && <p>全部 {b.total_parts} 批已执行结束。{b.failed_items == null ? `其中 ${b.parts.done_partial || 0} 批存在未完成素材，请查看报告确认数量` : `已完成 ${b.completed_items ?? b.total_items - b.failed_items} 条、未完成 ${b.failed_items} 条`}；原报告已保留，本卡片只统计当前批次，后续补审结果请查看其他补审任务。</p>}
              {b.status==='attention' && <p>本次任务已暂停，不会自动重复提交。{b.jobs?.find(j => j.status==='attention')?.error || '请检查子批次状态，核实是否已启动模型。'}</p>}
              {b.jobs?.filter(j=>j.job_id).slice(0,6).map(j => (
                <button className="vr-btn ghost" type="button" key={j.job_id}
                  onClick={()=>{if(j.job_id){setActive({job_id:j.job_id,status:j.status});void videoReviewApi.getJob(j.job_id).then(setActive).catch(e=>setError(String(e)));}}}>
                  查看 {j.job_id?.slice(0,8)}
                </button>
              ))}
            </div>
          ))}
        </section>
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
        <button type="button" className="vr-btn ghost"
          disabled={!active?.job_id || reportCount === 0}
          onClick={() => active?.job_id && downloadReport(active.job_id, 0)}>
          网页下载 Excel（不依赖插件）
        </button>
      </div>

      <div className="vr-grid">
        <section className="vr-panel">
          <h2>1 · 上传视频</h2>
            <div
            className={`vr-drop${dragOver ? ' is-over' : ''}${uploading ? ' is-busy' : ''}`}
            onDragEnter={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={(e) => {
              e.preventDefault();
              if (e.currentTarget === e.target) setDragOver(false);
            }}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              if (loading || uploading) return;
              void onUploadFiles(Array.from(e.dataTransfer.files || []));
            }}
          >
            <p className="vr-drop-title">{uploading ? '上传中…' : '拖拽视频到此处，或选择文件 / 文件夹'}</p>
            <p className="vr-drop-sub">支持批量；文件夹会保留相对目录结构</p>
            <div className="vr-row">
              <input
                ref={fileInputRef}
                className="vr-file-input"
                type="file"
                accept={VIDEO_ACCEPT}
                multiple
                disabled={loading || uploading}
                onChange={(e) => {
                  const files = Array.from(e.target.files || []);
                  e.target.value = '';
                  void onUploadFiles(files);
                }}
              />
              <input
                ref={(el) => {
                  folderInputRef.current = el;
                  if (el) {
                    el.setAttribute('webkitdirectory', '');
                    el.setAttribute('directory', '');
                  }
                }}
                className="vr-file-input"
                type="file"
                multiple
                disabled={loading || uploading}
                onChange={(e) => {
                  const files = Array.from(e.target.files || []);
                  e.target.value = '';
                  void onUploadFiles(files);
                }}
              />
              <button
                type="button"
                className="vr-btn primary"
                disabled={loading || uploading}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  fileInputRef.current?.click();
                }}
              >
                选择文件
              </button>
              <button
                type="button"
                className="vr-btn ghost"
                disabled={loading || uploading}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  folderInputRef.current?.click();
                }}
              >
                选择文件夹
              </button>
              {uploadedBatches.length ? (
                <button
                  type="button"
                  className="vr-btn ghost"
                  disabled={loading || uploading}
                  onClick={() => {
                    setUploadedBatches([]);
                    setScanCount(null);
                    setSummary('已清空待审上传列表');
                  }}
                >
                  清空上传
                </button>
              ) : null}
            </div>
          </div>
          {uploadedBatches.length ? (
            <ul className="vr-upload-list">
              {uploadedBatches.map((b) => (
                <li key={b.batch_id}>
                  <span>
                    批次 {b.batch_id} · {b.count} 个 · {formatBytes(b.totalSize)}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          <div className="vr-row">
            <button
              type="button"
              className="vr-btn ghost"
              onClick={onScan}
              disabled={loading || uploading || !inputs.length}
            >
              扫描服务端文件
            </button>
            <span className="vr-count">
              {uploadedCount ? (
                <>
                  已上传 <b>{uploadedCount}</b> 个
                  {scanCount !== null ? (
                    <>
                      {' '}
                      · 扫描 <b>{scanCount}</b>
                    </>
                  ) : null}
                </>
              ) : scanCount === null ? (
                '—'
              ) : (
                <>
                  视频 <b>{scanCount}</b> 个
                </>
              )}
            </span>
          </div>
          <p className="vr-tip">支持 mp4 · mov · mkv · avi · m4v · flv · wmv · ts · webm</p>
          <label className="vr-field">
            <span>或直接粘贴视频链接（不需要浏览器审核插件）</span>
            <textarea
              className="vr-input"
              rows={4}
              placeholder="每行一条 http(s) 视频地址；支持批量提交，最多 40 条"
              value={urlText}
              onChange={(e) => setUrlText(e.target.value)}
              disabled={loading || uploading}
            />
          </label>
          <p className="vr-tip">网页只负责提交与查看结果；审核和 Excel 报告由当前 EVA 后端执行。普通直链不会自动认定为已核实的 XMP 素材身份。</p>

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
          <div className="vr-checks">
            <label>
              <input type="checkbox" checked={saveToSelectedFolder}
                onChange={(e) => setSaveToSelectedFolder(e.target.checked)} />
              审核完成后自动复制报告至 EVA 指定文件夹（在 XMP 创意模块设置）
            </label>
          </div>
          {violcheck ? (
            <div className="vr-field">
              <div className="review-rule-heading">
                <label htmlFor="vr-viol-standard">审核标准</label>
                <ReviewStandardHelp />
              </div>
              <select id="vr-viol-standard" value={violRegion} onChange={(e) => setViolRegion(e.target.value)}>
                <option value="general">通用</option>
                <option value="low">宽松</option>
                <option value="high">严格</option>
                <option value="metap">Meta 投放</option>
                <option value="youtube_channel" disabled={!supportedViolRegions.includes('youtube_channel')}>YouTube 频道</option>
              </select>
            </div>
          ) : null}

          <div className="vr-actions">
            <button
              type="button"
              className="vr-btn primary"
              onClick={onStart}
              disabled={loading || uploading || (!inputs.length && !urls.length)}
            >
              {loading ? '审核中…' : uploading ? '上传中…' : '开始审核'}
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
                          <b title={j.input_summary || j.job_id || ''}>{jobTitle(j)}</b>
                          <small title={j.input_summary || ''}>{jobSubtitle(j)}</small>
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
                        <button
                          type="button"
                          className="vr-btn ghost"
                          disabled={!j.report_paths?.length}
                          onClick={() => j.job_id && downloadReport(j.job_id, 0)}
                        >
                          网页下载 Excel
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
