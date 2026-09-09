import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  promoHighlightApi,
  type PromoHighlight,
  type PromoJob,
} from '../../api/promoHighlight';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import './promo-highlight.css';

const FLOW_STEPS = [
  { id: 'upload', label: '上传' },
  { id: 'analyze', label: '分析' },
  { id: 'confirm', label: '确认' },
  { id: 'export', label: '导出' },
  { id: 'done', label: '完成' },
] as const;

type FlowId = (typeof FLOW_STEPS)[number]['id'];

function statusLabel(status?: string) {
  const map: Record<string, string> = {
    uploaded: '已上传',
    analyzing: '分析中',
    pending_plan: '待规则文件',
    pending_confirm: '待确认',
    pending_agent: '待 Agent 排片',
    rendering: '导出中',
    success: '已完成',
    failed: '失败',
  };
  return map[status || ''] || status || '未知';
}

function flowFromStatus(status?: string): FlowId {
  switch (status) {
    case 'uploaded':
    case 'analyzing':
      return 'analyze';
    case 'pending_plan':
    case 'pending_confirm':
    case 'pending_agent':
      return 'confirm';
    case 'rendering':
      return 'export';
    case 'success':
      return 'done';
    case 'failed':
      return 'confirm';
    default:
      return 'upload';
  }
}

function stepIndex(id: FlowId) {
  return FLOW_STEPS.findIndex((s) => s.id === id);
}

function fmtSec(n?: number) {
  const v = Math.max(0, Number(n) || 0);
  const m = Math.floor(v / 60);
  const s = Math.floor(v % 60);
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function softBudget(target?: number) {
  const t = Math.max(1, Number(target) || 30);
  return Math.min(t + 8, Math.max(t * 1.15, t + 3.5));
}

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

function ToggleChip({
  checked,
  disabled,
  title,
  onChange,
  children,
}: {
  checked: boolean;
  disabled?: boolean;
  title?: string;
  onChange: (v: boolean) => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className={`ph-chip ${checked ? 'is-on' : ''} ${disabled ? 'is-disabled' : ''}`}
      disabled={disabled}
      title={title}
      aria-pressed={checked}
      onClick={() => onChange(!checked)}
    >
      {children}
    </button>
  );
}

type RouteId = 'rules' | 'plan_file' | 'ai';

export default function PromoHighlightPage() {
  const fileRef = useRef<HTMLInputElement>(null);
  const planFileRef = useRef<HTMLInputElement>(null);
  const previewRef = useRef<HTMLVideoElement>(null);
  const bgmRef = useRef<HTMLInputElement>(null);
  const activeBgmRef = useRef<HTMLInputElement>(null);
  const [jobs, setJobs] = useState<PromoJob[]>([]);
  const [activeId, setActiveId] = useState('');
  const [active, setActive] = useState<PromoJob | null>(null);
  const [ffmpegOk, setFfmpegOk] = useState(true);
  const [asrOk, setAsrOk] = useState(false);
  const [asrProvider, setAsrProvider] = useState('');
  const [visionOk, setVisionOk] = useState(false);
  const [visionModel, setVisionModel] = useState('');
  const [targetDuration, setTargetDuration] = useState(30);
  const [ratio, setRatio] = useState<'9:16' | '16:9'>('9:16');
  const [titleText, setTitleText] = useState('');
  const [jobTitle, setJobTitle] = useState('');
  const [route, setRoute] = useState<RouteId>('rules');
  const [userBrief, setUserBrief] = useState('');
  const [planFile, setPlanFile] = useState<File | null>(null);
  const [bgmFile, setBgmFile] = useState<File | null>(null);
  const [bgmVolume, setBgmVolume] = useState(0.35);
  const [autoConfirm, setAutoConfirm] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [tip, setTip] = useState('');
  const [drafts, setDrafts] = useState<PromoHighlight[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const [showMore, setShowMore] = useState(false);
  /** 确认导出 / 重分析后重启轮询（activeId 不变时 effect 否则不会再跑） */
  const [pollNonce, setPollNonce] = useState(0);

  const size = useMemo(
    () => (ratio === '9:16' ? { width: 1080, height: 1920 } : { width: 1920, height: 1080 }),
    [ratio],
  );

  const currentFlow = flowFromStatus(active?.status);
  const currentStep = stepIndex(active ? currentFlow : 'upload');
  const isWorking =
    active?.status === 'analyzing' || active?.status === 'rendering' || active?.status === 'uploaded';
  const budget = softBudget(active?.target_duration ?? targetDuration);

  const refreshList = useCallback(async () => {
    const [m, list] = await Promise.all([promoHighlightApi.meta(), promoHighlightApi.listJobs(40)]);
    setFfmpegOk(Boolean(m.ffmpeg_available));
    setAsrOk(Boolean(m.asr_available));
    setAsrProvider(String(m.asr_provider || ''));
    setVisionOk(Boolean(m.vision_available));
    setVisionModel(String(m.vision_model || ''));
    if (m.defaults?.target_duration) setTargetDuration(Number(m.defaults.target_duration) || 30);
    if (m.defaults?.bgm_volume != null) setBgmVolume(Number(m.defaults.bgm_volume) || 0.35);
    const defRoute = (m.defaults as { route?: string } | undefined)?.route;
    if (defRoute === 'rules' || defRoute === 'plan_file' || defRoute === 'ai') setRoute(defRoute);
    setJobs(list.items || []);
  }, []);

  const loadActive = useCallback(async (jobId: string) => {
    if (!jobId) {
      setActive(null);
      setDrafts([]);
      return;
    }
    const job = await promoHighlightApi.getJob(jobId);
    setActive(job);
    setDrafts([...(job.highlights || [])]);
  }, []);

  useEffect(() => {
    refreshList().catch((e: Error) => setError(e.message));
  }, [refreshList]);

  useEffect(() => {
    if (!activeId) return;
    let stop = false;
    const tick = async () => {
      while (!stop) {
        try {
          const job = await promoHighlightApi.getJob(activeId);
          if (stop) return;
          setActive(job);
          if (
            job.status === 'pending_confirm' ||
            job.status === 'pending_agent' ||
            job.status === 'pending_plan' ||
            job.status === 'success' ||
            job.status === 'failed'
          ) {
            setDrafts([...(job.highlights || [])]);
          }
          if (job.status === 'success') {
            setTip('成片已就绪，可预览下载');
            setBusy(false);
          } else if (job.status === 'failed') {
            setError(job.error_summary || '任务失败');
            setBusy(false);
          }
          await refreshList().catch(() => undefined);
          if (job.status === 'analyzing' || job.status === 'rendering' || job.status === 'uploaded') {
            await sleep(1500);
            continue;
          }
          // 分析结束可能立刻 auto_confirm → rendering，再探一次避免轮询提前停
          if (job.status === 'pending_confirm' || job.status === 'pending_agent') {
            await sleep(900);
            if (stop) return;
            const again = await promoHighlightApi.getJob(activeId);
            if (stop) return;
            setActive(again);
            if (
              again.status === 'pending_confirm' ||
              again.status === 'pending_agent' ||
              again.status === 'success' ||
              again.status === 'failed'
            ) {
              setDrafts([...(again.highlights || [])]);
            }
            await refreshList().catch(() => undefined);
            if (again.status === 'analyzing' || again.status === 'rendering' || again.status === 'uploaded') {
              await sleep(1500);
              continue;
            }
            if (again.status === 'success') {
              setTip('成片已就绪，可预览下载');
              setBusy(false);
            } else if (again.status === 'failed') {
              setError(again.error_summary || '任务失败');
              setBusy(false);
            }
          }
          break;
        } catch {
          break;
        }
      }
    };
    void tick();
    return () => {
      stop = true;
    };
  }, [activeId, refreshList, pollNonce]);

  async function onUpload(file: File, planOverride?: File | null) {
    setUploading(true);
    setError('');
    setTip('');
    try {
      const job = await promoHighlightApi.createJob(file, {
        title: jobTitle.trim() || undefined,
        target_duration: targetDuration,
        width: size.width,
        height: size.height,
        title_text: titleText.trim() || undefined,
        auto_confirm: autoConfirm && route === 'rules',
        route,
        user_brief: userBrief.trim() || undefined,
        bgm: bgmFile,
        bgm_volume: bgmVolume,
      });
      setActiveId(job.job_id);
      setActive(job);
      setDrafts([...(job.highlights || [])]);

      const plan = planOverride === undefined ? planFile : planOverride;
      if (route === 'plan_file') {
        if (plan) {
          const applied = await promoHighlightApi.uploadPlanFile(job.job_id, plan);
          setActive(applied);
          setDrafts([...(applied.highlights || [])]);
          setTip(`已上传视频并导入规则：${plan.name}（${applied.highlights?.length || 0} 段）`);
          setPlanFile(null);
        } else {
          setTip('视频已上传，请在下方或右侧「上传规则文件」导入剪辑点');
        }
        setPollNonce((n) => n + 1);
      } else {
        setTip(route === 'ai' ? '已提交，正在 AI 通读分析…' : '已提交，正在做常规规则分析…');
      }
      await refreshList();
    } catch (e) {
      setError(e instanceof Error ? e.message : '上传失败');
    } finally {
      setUploading(false);
    }
  }

  function updateDraft(idx: number, patch: Partial<PromoHighlight>) {
    setDrafts((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)));
  }

  function removeDraft(idx: number) {
    setDrafts((prev) => prev.filter((_, i) => i !== idx));
  }

  async function saveHighlights() {
    if (!activeId) return;
    setBusy(true);
    setError('');
    try {
      const job = await promoHighlightApi.updateHighlights(activeId, drafts);
      setActive(job);
      setDrafts([...(job.highlights || [])]);
      setTip('片段已保存');
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败');
    } finally {
      setBusy(false);
    }
  }

  async function onConfirm() {
    if (!activeId) return;
    setBusy(true);
    setError('');
    setTip('');
    try {
      const job = await promoHighlightApi.confirm(activeId, drafts);
      setActive(job);
      setTip('正在调用视频剪辑导出…');
      setPollNonce((n) => n + 1);
      await refreshList();
    } catch (e) {
      setError(e instanceof Error ? e.message : '确认失败');
      setBusy(false);
    }
  }

  async function onDelete(jobId: string) {
    if (!window.confirm('确定删除该任务？')) return;
    try {
      await promoHighlightApi.deleteJob(jobId);
      if (activeId === jobId) {
        setActiveId('');
        setActive(null);
        setDrafts([]);
      }
      await refreshList();
    } catch (e) {
      setError(e instanceof Error ? e.message : '删除失败');
    }
  }

  const totalPick = drafts.reduce((acc, s) => acc + Math.max(0, (s.end || 0) - (s.start || 0)), 0);
  const sourceDur = Math.max(Number(active?.duration_sec) || 0, 0.001);
  const overSoft = totalPick > budget + 0.25;

  const flowHint = (() => {
    if (!active) return '上传长视频后，右侧会展示分析结果与成片预览。';
    if (active.status === 'failed') return active.error_summary || '任务失败，可调整参数后重新分析。';
    if (active.status === 'analyzing' || active.status === 'uploaded') {
      return active.route === 'ai' || active.quality === 'readthrough' || active.use_readthrough
        ? '正在 AI 通读：采样 → 视觉打分 → 连贯排片…'
        : '正在做常规规则分析（亮点召回 → 连贯宣传装箱）…';
    }
    if (active.status === 'pending_plan') {
      return '请上传规则文件（JSON / CSV / 12.5-18 文本 / SRT），再确认导出。';
    }    if (active.status === 'pending_agent') return '预分析完成。可一键 Agent 排片，或在 Agent 聊天里 get_brief → apply_plan。';
    if (active.status === 'pending_confirm') return '核对片段后确认导出。目标可略超软上限，优先镜头完整。';
    if (active.status === 'rendering') return '视频剪辑正在拼接、烧字幕、混音…';
    if (active.status === 'success') return '成片已就绪，可预览或打开剪辑工程精修。';
    return '';
  })();

  return (
    <main className="ph-page">
      <header className="ph-hero">
        <div className="ph-hero-top">
          <h1>宣传片精彩集锦</h1>
          <SettingsNavLink to="/automation/promo-highlight/settings" />
        </div>
        <div className="ph-meta">
          <span className={`ph-tag ${ffmpegOk ? 'is-ok' : 'is-warn'}`}>{ffmpegOk ? 'ffmpeg 就绪' : 'ffmpeg 缺失'}</span>
          <span className={`ph-tag ${asrOk ? 'is-ok' : ''}`} title={asrProvider || undefined}>
            ASR {asrOk ? '可用' : '关闭'}
          </span>
          <span className={`ph-tag ${visionOk ? 'is-ok' : ''}`} title={visionModel || undefined}>
            视觉 {visionOk ? visionModel || '可用' : '关闭'}
          </span>
        </div>
        <ol className="ph-steps" aria-label="处理链路">
          {FLOW_STEPS.map((step, i) => {
            const done = active ? i < currentStep || active.status === 'success' : false;
            const current = active ? i === currentStep && active.status !== 'success' : i === 0;
            return (
              <li key={step.id} className={`${done ? 'is-done' : ''} ${current ? 'is-current' : ''}`}>
                <span>{i + 1}</span>
                {step.label}
              </li>
            );
          })}
        </ol>
      </header>

      {(error || tip) && <div className={`ph-flash ${error ? 'is-err' : 'is-ok'}`}>{error || tip}</div>}

      <section
        className={`ph-drop ${dragOver ? 'is-over' : ''} ${uploading ? 'is-busy' : ''} ${!ffmpegOk ? 'is-warn' : ''}`}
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
          const list = e.dataTransfer.files;
          if (!list?.length || uploading || !ffmpegOk) return;
          const files = Array.from(list);
          const ruleExt = /\.(json|csv|tsv|txt|srt|vtt)$/i;
          const rule = files.find((f) => ruleExt.test(f.name) || f.type.includes('json') || f.type.startsWith('text/'));
          const video = files.find((f) => !ruleExt.test(f.name) && !f.type.includes('json'));
          if (route === 'plan_file') {
            if (rule) setPlanFile(rule);
            if (video) void onUpload(video, rule || planFile);
            else if (rule) setTip(`已选择规则文件：${rule.name}，请再选择视频`);
            return;
          }
          if (video) void onUpload(video);
        }}
      >
        <div className="ph-drop-copy">
          <strong>
            {uploading
              ? '上传中…'
              : route === 'plan_file'
                ? '拖入视频，或同时拖入视频 + 规则文件'
                : '拖入视频，或右侧选择文件'}
          </strong>
          <p>
            {route === 'plan_file'
              ? '规则支持 JSON / CSV / 文本时间段 / SRT / VTT。可先选规则再选视频，或先传视频后补规则。'
              : '三条路线：常规规则 / 规则文件 / AI分析。上传 → 确认 → 剪辑导出。'}{' '}
            目标约 {targetDuration}s，允许到约 {Math.round(softBudget(targetDuration))}s。
          </p>
          <div className="ph-toggles">
            <ToggleChip
              checked={route === 'rules'}
              onChange={() => setRoute('rules')}
              title="音量/切镜/ASR 找亮点，再粘合成可播宣传段"
            >
              常规规则
            </ToggleChip>
            <ToggleChip
              checked={route === 'plan_file'}
              onChange={() => setRoute('plan_file')}
              title="视频 + 规则文件（JSON/CSV/文本/SRT）"
            >
              规则文件
            </ToggleChip>
            <ToggleChip
              checked={route === 'ai'}
              disabled={!visionOk}
              onChange={() => setRoute('ai')}
              title={visionOk ? '视觉通读连贯排片' : '需在宣传片设置配置视觉中转站'}
            >
              AI分析
            </ToggleChip>
            <ToggleChip
              checked={autoConfirm}
              disabled={route !== 'rules'}
              onChange={setAutoConfirm}
              title="仅常规规则可用"
            >
              自动导出
            </ToggleChip>
          </div>
        </div>

        <div className="ph-drop-actions">
          <label className="ph-field">
            <span>目标秒数</span>
            <input
              type="number"
              min={8}
              max={180}
              value={targetDuration}
              disabled={uploading}
              onChange={(e) => setTargetDuration(Number(e.target.value) || 30)}
            />
          </label>
          <label className="ph-field">
            <span>画幅</span>
            <select
              value={ratio}
              disabled={uploading}
              onChange={(e) => setRatio(e.target.value as '9:16' | '16:9')}
            >
              <option value="9:16">竖屏 9:16</option>
              <option value="16:9">横屏 16:9</option>
            </select>
          </label>
          <button type="button" className="btn btn-ghost" disabled={uploading} onClick={() => setShowMore((v) => !v)}>
            {showMore ? '收起' : '更多'}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="video/*,.mp4,.mov,.mkv,.avi,.m4v,.webm"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (f) void onUpload(f);
            }}
          />
          <input
            ref={planFileRef}
            type="file"
            accept=".json,.csv,.tsv,.txt,.srt,.vtt,application/json,text/plain,text/csv"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (!f) return;
              // 已有待规则任务：直接导入；否则先记住，等视频一起传
              if (activeId && active?.status === 'pending_plan') {
                setBusy(true);
                setError('');
                void promoHighlightApi
                  .uploadPlanFile(activeId, f)
                  .then((job) => {
                    setActive(job);
                    setDrafts([...(job.highlights || [])]);
                    setTip(`已导入规则文件：${f.name}（${job.highlights?.length || 0} 段）`);
                    setPlanFile(null);
                    setPollNonce((n) => n + 1);
                  })
                  .catch((err: Error) => setError(err.message))
                  .finally(() => setBusy(false));
                return;
              }
              setPlanFile(f);
              setTip(`已选择规则文件：${f.name}，请再选择视频上传`);
            }}
          />
          {route === 'plan_file' ? (
            <button
              type="button"
              className="btn btn-ghost"
              disabled={uploading}
              onClick={() => planFileRef.current?.click()}
              title="支持 JSON / CSV / 文本 / SRT / VTT"
            >
              {planFile ? `规则: ${planFile.name}` : '选择规则文件'}
            </button>
          ) : null}
          <button
            type="button"
            className="btn btn-primary"
            disabled={uploading || !ffmpegOk}
            onClick={() => {
              if (route === 'plan_file' && active?.status === 'pending_plan' && !planFile) {
                planFileRef.current?.click();
                return;
              }
              fileRef.current?.click();
            }}
          >
            {uploading
              ? '上传中…'
              : route === 'plan_file'
                ? planFile
                  ? '选择视频并应用规则'
                  : active?.status === 'pending_plan'
                    ? '上传规则文件'
                    : '选择视频'
                : '选择视频'}
          </button>
        </div>

        {showMore ? (
          <div className="ph-more">
            <label className="ph-field">
              <span>任务名称</span>
              <input value={jobTitle} onChange={(e) => setJobTitle(e.target.value)} placeholder="可选" />
            </label>
            <label className="ph-field">
              <span>片头字幕</span>
              <input value={titleText} onChange={(e) => setTitleText(e.target.value)} placeholder="前 3 秒，可选" />
            </label>
            <label className="ph-field ph-field--wide">
              <span>宣传意图（Agent / 混合）</span>
              <input
                value={userBrief}
                onChange={(e) => setUserBrief(e.target.value)}
                placeholder="例：30 秒竖屏，强调冠军时刻，要燃"
              />
            </label>
            <label className="ph-field">
              <span>BGM</span>
              <button type="button" className="btn btn-ghost ph-file-btn" onClick={() => bgmRef.current?.click()}>
                {bgmFile ? bgmFile.name : '选择音频'}
              </button>
              <input
                ref={bgmRef}
                type="file"
                accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg"
                hidden
                onChange={(e) => {
                  setBgmFile(e.target.files?.[0] || null);
                  e.target.value = '';
                }}
              />
            </label>
            <label className="ph-field">
              <span>BGM 音量</span>
              <input
                type="number"
                min={0.05}
                max={1}
                step={0.05}
                value={bgmVolume}
                onChange={(e) => setBgmVolume(Number(e.target.value) || 0.35)}
              />
            </label>
          </div>
        ) : null}
      </section>

      <div className="ph-workspace">
        <aside className="ph-panel">
          <div className="ph-panel-head">
            <h2>近期任务</h2>
            <span>{jobs.length}</span>
          </div>
          {!jobs.length ? (
            <p className="ph-empty">还没有任务，上传后会出现在这里</p>
          ) : (
            <ul className="ph-job-list">
              {jobs.map((j) => (
                <li key={j.job_id}>
                  <button
                    type="button"
                    className={`ph-job ${activeId === j.job_id ? 'is-on' : ''}`}
                    onClick={() => {
                      setActiveId(j.job_id);
                      void loadActive(j.job_id).catch((e: Error) => setError(e.message));
                    }}
                  >
                    <div className="ph-job-top">
                      <span className="ph-job-name">{j.title || j.source_name || j.job_id}</span>
                      <span className={`ph-badge is-${j.status || 'mute'}`}>{statusLabel(j.status)}</span>
                    </div>
                    <span className="ph-job-meta">{j.created_at || j.job_id}</span>
                  </button>
                  <button type="button" className="btn btn-ghost ph-job-del" onClick={() => void onDelete(j.job_id)}>
                    删
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section className="ph-panel ph-panel--main">
          <div className="ph-panel-head">
            <div>
              <h2>{active ? active.title || active.source_name || '当前任务' : '工作台'}</h2>
              <p className="ph-hint">{flowHint}</p>
            </div>
            {active?.project_id ? (
              <Link className="ph-link" to={`/tools/video-edit/${encodeURIComponent(active.project_id)}`}>
                打开剪辑 →
              </Link>
            ) : null}
          </div>

          {!active ? (
            <div className="ph-placeholder">
              <p>选择左侧任务，或上传新视频开始</p>
              <span>链路：本模块找高光并确认 → 视频剪辑工具真正导出成片</span>
            </div>
          ) : (
            <>
              <div className="ph-status-row">
                <span className={`ph-badge is-${active.status}`}>{statusLabel(active.status)}</span>
                <span>
                  源长 {fmtSec(active.duration_sec)} · 已选 {fmtSec(totalPick)} / 目标{' '}
                  {fmtSec(active.target_duration)}
                  <em className="ph-soft">（软上限 {fmtSec(budget)}）</em>
                </span>
                {active.bgm_name ? <span>BGM {active.bgm_name}</span> : null}
                {isWorking ? <span className="ph-busy">处理中…</span> : null}
              </div>

              {overSoft ? <p className="ph-warn">已超过软上限，导出时会从末尾略裁，尽量保留完整镜头。</p> : null}

              {(active.method || active.analysis?.method) && (
                <p className="ph-method">
                  {(active.method || active.analysis?.method || '').replace(/\+/g, ' · ')}
                  {active.analysis?.asr
                    ? ` · ASR ${active.analysis.asr.ok ? `命中 ${active.analysis.asr.hit_count || 0}` : '跳过'}`
                    : ''}
                  {active.analysis?.scene_cuts?.length ? ` · 切镜 ${active.analysis.scene_cuts.length}` : ''}
                  {active.analysis?.vision
                    ? ` · 视觉 ${active.analysis.vision.ok ? `已评 ${active.analysis.vision.scored || 0}` : '跳过'}`
                    : ''}
                  {active.analysis?.readthrough
                    ? ` · 通读 ${
                        active.analysis.readthrough.ok
                          ? `${active.analysis.readthrough.scored || 0}/${active.analysis.readthrough.sample_count || 0}帧${
                              active.analysis.readthrough.planner ? ` · ${active.analysis.readthrough.planner}` : ''
                            }`
                          : active.analysis.readthrough.error || '失败'
                      }`
                    : ''}
                </p>
              )}

              {active.error_summary ? <p className="ph-warn">{active.error_summary}</p> : null}

              {drafts.length > 0 && active.duration_sec ? (
                <div className="ph-timeline" aria-hidden>
                  <div className="ph-timeline-track">
                    {drafts.map((seg, idx) => {
                      const left = (Math.max(0, seg.start) / sourceDur) * 100;
                      const width = (Math.max(0.2, (seg.end || 0) - (seg.start || 0)) / sourceDur) * 100;
                      return (
                        <span
                          key={`${seg.start}-${idx}`}
                          style={{ left: `${left}%`, width: `${Math.min(100 - left, width)}%` }}
                        />
                      );
                    })}
                  </div>
                  <div className="ph-timeline-labels">
                    <span>0:00</span>
                    <span>{fmtSec(active.duration_sec)}</span>
                  </div>
                </div>
              ) : null}

              {(active.status === 'pending_confirm' ||
                active.status === 'pending_plan' ||
                active.status === 'rendering' ||
                active.status === 'success' ||
                active.status === 'failed') &&
              drafts.length ? (
                <ul className="ph-seg-list">
                  {drafts.map((seg, idx) => (
                    <li key={`${seg.start}-${seg.end}-${idx}`}>
                      <span className="ph-seg-idx">{idx + 1}</span>
                      <label>
                        入点
                        <input
                          type="number"
                          step={0.1}
                          value={seg.start}
                          disabled={active.status !== 'pending_confirm'}
                          onChange={(e) => updateDraft(idx, { start: Number(e.target.value) })}
                        />
                      </label>
                      <label>
                        出点
                        <input
                          type="number"
                          step={0.1}
                          value={seg.end}
                          disabled={active.status !== 'pending_confirm'}
                          onChange={(e) => updateDraft(idx, { end: Number(e.target.value) })}
                        />
                      </label>
                      <div className="ph-seg-meta">
                        <strong>{fmtSec((seg.end || 0) - (seg.start || 0))}</strong>
                        <span title={seg.reason}>{seg.reason || '综合'}</span>
                        {seg.caption ? <span title={seg.caption}>{seg.caption}</span> : null}
                      </div>
                      {active.status === 'pending_confirm' ? (
                        <button type="button" className="btn btn-ghost" onClick={() => removeDraft(idx)}>
                          删除
                        </button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ) : null}

              {active.status === 'pending_plan' ? (
                <div className="ph-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy}
                    onClick={() => planFileRef.current?.click()}
                  >
                    {busy ? '导入中…' : '上传规则文件'}
                  </button>
                  <span className="ph-hint" style={{ margin: 0 }}>
                    支持 JSON / CSV / `12.5-18 说明` / SRT / VTT
                  </span>
                </div>
              ) : null}

              {active.status === 'pending_confirm' ? (
                <div className="ph-actions">
                  <input
                    ref={activeBgmRef}
                    type="file"
                    accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg"
                    hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.target.value = '';
                      if (!f || !activeId) return;
                      setBusy(true);
                      setError('');
                      void promoHighlightApi
                        .uploadBgm(activeId, f, bgmVolume)
                        .then((job) => {
                          setActive(job);
                          setTip(`已绑定 BGM：${job.bgm_name || f.name}`);
                        })
                        .catch((err: Error) => setError(err.message))
                        .finally(() => setBusy(false));
                    }}
                  />
                  <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => activeBgmRef.current?.click()}>
                    {active.bgm_name ? '更换 BGM' : '添加 BGM'}
                  </button>
                  {active.route !== 'plan_file' && active.pipeline !== 'plan_file' ? (
                    <button
                      type="button"
                      className="btn btn-ghost"
                      disabled={busy}
                      onClick={() => {
                        setBusy(true);
                        setError('');
                        void promoHighlightApi
                          .reanalyze(activeId)
                          .then((job) => {
                            setActive(job);
                            setTip('已重新开始分析…');
                            setPollNonce((n) => n + 1);
                          })
                          .catch((e: Error) => setError(e.message))
                          .finally(() => setBusy(false));
                      }}
                    >
                      重新分析
                    </button>
                  ) : null}
                  <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => void saveHighlights()}>
                    保存片段
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy || !drafts.length}
                    onClick={() => void onConfirm()}
                  >
                    {busy ? '提交中…' : '确认并生成宣传片'}
                  </button>
                </div>
              ) : null}

              {active.status === 'success' && active.job_id ? (
                <div className="ph-player">
                  <video
                    ref={previewRef}
                    key={`${active.job_id}-${active.updated_at || active.export_path || 'ok'}`}
                    src={promoHighlightApi.exportUrl(active.job_id, active.updated_at || Date.now())}
                    controls
                    playsInline
                    preload="metadata"
                    onLoadedMetadata={(e) => {
                      const el = e.currentTarget;
                      el.muted = false;
                      el.volume = 1;
                    }}
                    onPlay={(e) => {
                      const el = e.currentTarget;
                      el.muted = false;
                      if (el.volume < 0.05) el.volume = 1;
                    }}
                  />
                  <div className="ph-player-bar">
                    <a className="ph-link" href={promoHighlightApi.exportUrl(active.job_id, active.updated_at || '')} download>
                      下载成片
                    </a>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      onClick={() => {
                        const el = previewRef.current;
                        if (!el) return;
                        el.muted = false;
                        el.volume = 1;
                        void el.play().catch(() => undefined);
                      }}
                    >
                      有声播放
                    </button>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </section>
      </div>
    </main>
  );
}
