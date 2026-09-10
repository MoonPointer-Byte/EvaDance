import { CSSProperties, FormEvent, KeyboardEvent, MouseEvent, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import { videoEditApi, type VideoEditAsset } from '../../api/videoEdit';
import { AgentRichText } from './AgentRichText';
import './agent.css';

type PendingAsset = {
  asset_id: string;
  filename: string;
  kind: string;
  path?: string;
  duration_sec?: number;
  size_bytes?: number;
  width?: number;
  height?: number;
  suggest_width?: number;
  suggest_height?: number;
};

function assetFromUpload(res: VideoEditAsset): PendingAsset {
  return {
    asset_id: res.asset_id,
    filename: res.filename || res.asset_id,
    kind: res.kind || 'file',
    path: res.path,
    duration_sec: res.duration_sec,
    size_bytes: res.size_bytes,
    width: res.width ?? undefined,
    height: res.height ?? undefined,
    suggest_width: res.suggest_width ?? undefined,
    suggest_height: res.suggest_height ?? undefined,
  };
}

function kindLabel(kind: string): string {
  if (kind === 'audio') return '音频';
  if (kind === 'video') return '视频';
  return '文件';
}

function formatAssetsBlock(assets: PendingAsset[]): string {
  if (!assets.length) return '';
  const lines = assets.map((a) => {
    const dur =
      typeof a.duration_sec === 'number' && Number.isFinite(a.duration_sec) && a.duration_sec > 0
        ? ` duration_sec=${Number(a.duration_sec.toFixed(3))}`
        : '';
    const srcSize =
      a.width && a.height ? ` width=${a.width} height=${a.height}` : '';
    const suggest =
      a.suggest_width && a.suggest_height
        ? ` suggest_width=${a.suggest_width} suggest_height=${a.suggest_height}`
        : '';
    const path = a.path ? ` path=${a.path}` : '';
    return `- kind=${a.kind} asset_id=${a.asset_id} filename=${a.filename}${dur}${srcSize}${suggest}${path}`;
  });
  return (
    `【用户已上传素材】\n${lines.join('\n')}\n` +
    '请立刻用 video_edit.create_project（width/height 用 suggest_width×suggest_height，保留原片比例，勿默认竖屏）' +
    ' → set_timeline（video_track 填上述 asset_id 的 in/out 秒）→ render 完成任务；' +
    '禁止调用 resources.* / 自动化 / BI 列表。未指定起止时间时先按合理默认区间（如片头或片中 N 秒）剪并说明。' +
    '其它非音视频文件可按 path/filename 引用。'
  );
}

function composeOutbound(text: string, assets: PendingAsset[]): string {
  const body = text.trim();
  const block = formatAssetsBlock(assets);
  if (!block) return body;
  if (!body) return `请用我上传的素材创建/继续剪辑工程。\n\n${block}`;
  return `${body}\n\n${block}`;
}

type DisplayAttachment = {
  kind: string;
  asset_id: string;
  filename: string;
  duration_sec?: number;
};

/** 发送给后端仍是完整技术块；聊天气泡只展示干净文案 + 附件卡片 */
function parseUserMessageForDisplay(raw: string): {
  text: string;
  attachments: DisplayAttachment[];
} {
  const src = raw || '';
  const marker = '【用户已上传素材】';
  const idx = src.indexOf(marker);
  if (idx < 0) return { text: src.trim(), attachments: [] };

  let text = src.slice(0, idx).trim();
  if (text === '请用我上传的素材创建/继续剪辑工程。') text = '';

  const attachments: DisplayAttachment[] = [];
  for (const line of src.slice(idx).split('\n')) {
    if (!line.trim().startsWith('- kind=')) continue;
    const kind = line.match(/\bkind=(\S+)/)?.[1];
    const assetId = line.match(/\basset_id=(\S+)/)?.[1];
    const filename = line.match(/\bfilename=(.+?)(?:\s+(?:duration_sec|width|height|suggest_width|suggest_height|path)=|$)/)?.[1];
    if (!kind || !assetId || !filename) continue;
    const durRaw = line.match(/\bduration_sec=([\d.]+)/)?.[1];
    attachments.push({
      kind,
      asset_id: assetId,
      filename: filename.trim(),
      duration_sec: durRaw ? Number(durRaw) : undefined,
    });
  }
  return { text, attachments };
}

function formatBytes(n?: number): string {
  if (n == null || !Number.isFinite(n)) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDuration(sec?: number): string {
  if (sec == null || !Number.isFinite(sec) || sec <= 0) return '';
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}:${String(s).padStart(2, '0')}`;
}

function AgentUserBubble({ content }: { content: string }) {
  const { text, attachments } = parseUserMessageForDisplay(content);
  const [preview, setPreview] = useState<DisplayAttachment | null>(null);

  return (
    <div className="agent-msg__bubble agent-msg__bubble--user">
      {text ? <div className="agent-user-text">{text}</div> : null}
      {attachments.length > 0 && (
        <ul className={`agent-user-files${text ? ' has-text' : ''}`} aria-label="上传的文件">
          {attachments.map((a) => {
            const playable = a.kind === 'video' || a.kind === 'audio';
            return (
              <li key={a.asset_id}>
                <button
                  type="button"
                  className={`agent-user-file${playable ? ' is-playable' : ''}`}
                  title={playable ? '点击观看原始素材' : a.filename}
                  onClick={() => {
                    if (playable) setPreview(a);
                    else window.open(videoEditApi.assetUrl(a.asset_id), '_blank', 'noopener,noreferrer');
                  }}
                >
                  <span className="agent-user-file__icon" aria-hidden>
                    {a.kind === 'audio' ? '♪' : a.kind === 'video' ? '▶' : '▤'}
                  </span>
                  <span className="agent-user-file__body">
                    <span className="agent-user-file__name" title={a.filename}>
                      {a.filename}
                    </span>
                    <span className="agent-user-file__meta">
                      {[
                        kindLabel(a.kind),
                        formatDuration(a.duration_sec),
                        playable ? '点击观看' : null,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {!text && attachments.length === 0 ? <AgentRichText text={content} /> : null}

      {preview &&
        createPortal(
          <div
            className="agent-asset-preview"
            role="dialog"
            aria-modal="true"
            aria-label="原始素材预览"
            onClick={() => setPreview(null)}
          >
            <div
              className="agent-asset-preview__panel"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="agent-asset-preview__head">
                <span className="agent-asset-preview__title" title={preview.filename}>
                  {preview.filename}
                </span>
                <button
                  type="button"
                  className="agent-asset-preview__close"
                  aria-label="关闭"
                  onClick={() => setPreview(null)}
                >
                  ×
                </button>
              </div>
              {preview.kind === 'audio' ? (
                <audio
                  className="agent-asset-preview__audio"
                  src={videoEditApi.assetUrl(preview.asset_id)}
                  controls
                  autoPlay
                />
              ) : (
                <div className="agent-asset-preview__stage">
                  <video
                    className="agent-asset-preview__video"
                    src={videoEditApi.assetUrl(preview.asset_id)}
                    controls
                    autoPlay
                    playsInline
                  />
                </div>
              )}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}

interface AgentStep {
  id: string;
  tool: string;
  title: string;
  args: Record<string, unknown>;
  risk: string;
  status: string;
  result?: {
    ok?: boolean;
    summary?: string;
    skipped?: boolean;
    [key: string]: unknown;
  } | null;
  error?: string | null;
  plugin?: string | null;
  description?: string | null;
  kind?: string | null;
  kind_label?: string | null;
}

interface TrajectoryItem {
  thought?: string;
  action?: string;
  tool?: string | null;
  args?: Record<string, unknown>;
  observation?: string | null;
  final_answer?: string | null;
  question?: string | null;
  options?: string[];
  requirement?: {
    title?: string;
    problem?: string;
    proposed_capability?: string;
  };
}

interface AgentPending {
  kind?: string;
  question?: string;
  options?: string[];
  requirement?: {
    title?: string;
    problem?: string;
    proposed_capability?: string;
    acceptance_criteria?: string[];
    related_existing?: string[];
  };
}

interface AgentRun {
  id: string;
  message: string;
  mode?: 'plan' | 'react' | string;
  status: string;
  created_at: string;
  updated_at: string;
  plan: {
    goal: string;
    summary: string;
    needs_confirmation: boolean;
    steps: AgentStep[];
    planner?: string;
    planner_fallback?: string | null;
  };
  execution_note?: string;
  loop?: {
    max_steps?: number;
    iterations?: number;
    interrupted?: boolean;
    stop_requested?: boolean;
    trajectory?: TrajectoryItem[];
    final_answer?: string | null;
    conversation?: Array<{ role?: string; content?: string }>;
    pending?: AgentPending | null;
    progress?: { phase?: string; detail?: string; at?: number } | null;
  } | null;
}

function toAgentRun(raw: unknown): AgentRun {
  return raw as AgentRun;
}

function toAgentRuns(raw: unknown): AgentRun[] {
  return (Array.isArray(raw) ? raw : []) as AgentRun[];
}

const EXAMPLES = [
  '最近一次优化师分配结果怎么样？先分析不要写飞书',
  '你能帮我做什么？',
  '我想要一个自动汇总周报并发飞书的能力，现在有吗？',
];

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    planned: '待执行',
    running: '执行中',
    succeeded: '成功',
    failed: '失败',
    skipped_needs_confirmation: '待确认',
    awaiting_confirmation: '待确认写入',
    awaiting_user: '等待回复',
    cancelled: '已取消',
    blocked: '已阻塞',
    interrupted: '已打断',
  };
  return map[status] || status;
}

function statusTone(status: string): 'idle' | 'busy' | 'wait' | 'ok' | 'err' {
  if (status === 'running') return 'busy';
  if (status === 'awaiting_user' || status === 'awaiting_confirmation') return 'wait';
  if (status === 'succeeded') return 'ok';
  if (status === 'failed' || status === 'blocked') return 'err';
  if (status === 'interrupted') return 'idle';
  return 'idle';
}

function riskLabel(risk: string): string {
  if (risk === 'write') return '写';
  if (risk === 'destructive') return '高风险';
  return '读';
}

type ToolMeta = {
  name: string;
  description?: string;
  plugin?: string;
  risk?: string;
};

function annotateTool(toolName: string, catalog?: Record<string, ToolMeta>) {
  const name = toolName || '';
  const meta = catalog?.[name];
  const plugin = meta?.plugin || '';
  let kind = 'other';
  let kindLabel = '其它能力';
  if (
    name.startsWith('assignment.') ||
    name.startsWith('native_allocation.') ||
    name.startsWith('auto_push.') ||
    plugin.startsWith('automation_')
  ) {
    kind = 'automation';
    kindLabel = '自动化流程';
    } else if (
    name.startsWith('tools.') ||
    name.startsWith('data_analysis.') ||
    name.startsWith('csv_viewer.') ||
    name.startsWith('subtitle_extract.') ||
    plugin.startsWith('tools_')
  ) {
    kind = 'tools';
    kindLabel = '数据工具';
  } else if (name.startsWith('resources.') || plugin === 'agent_orchestrator' || plugin === 'platform') {
    kind = 'resources';
    kindLabel = '平台资源';
  }
  const pluginLabel =
    plugin === 'automation_assignment'
      ? '优化师分配'
      : plugin === 'automation_native_allocation'
        ? '端原生剧目分配'
        : plugin === 'automation_auto_push'
          ? '自动推送'
          : plugin === 'automation_scheduler'
            ? '定时任务调度'
            : plugin === 'tools_data_analysis'
              ? '数据分析'
              : plugin === 'tools_csv_viewer'
                ? 'CSV 预览器'
                : plugin === 'tools_subtitle_extract'
                  ? '字幕提取'
                  : plugin === 'tools_data'
                    ? 'BI / 飞书'
                    : plugin === 'agent_orchestrator' || plugin === 'platform'
                      ? '平台资源'
                      : plugin || undefined;
  return {
    kind,
    kindLabel,
    pluginLabel,
    description: meta?.description || undefined,
  };
}

function stepKindLabel(step: AgentStep, catalog?: Record<string, ToolMeta>): string {
  const ann = annotateTool(step.tool, catalog);
  if (ann.kind !== 'other') return ann.kindLabel;
  return step.kind_label || ann.kindLabel;
}

function resultSummary(step: AgentStep): string | null {
  if (step.error) return step.error;
  if (step.result?.summary) return String(step.result.summary);
  if (step.result && typeof step.result === 'object') {
    try {
      return JSON.stringify(step.result).slice(0, 240);
    } catch {
      return null;
    }
  }
  return null;
}

function shortTitle(text: string): string {
  const { text: display, attachments } = parseUserMessageForDisplay(text);
  const base =
    display.trim() ||
    (attachments.length
      ? `上传 · ${attachments.map((a) => a.filename).join('、')}`
      : text.trim());
  const t = base.replace(/\s+/g, ' ');
  return t.length > 28 ? `${t.slice(0, 28)}…` : t || '未命名对话';
}

const ACTIVE_RUN_KEY = 'evadance.agent.activeRunId';
const SIDEBAR_W_KEY = 'evadance.agent.sidebarWidth';
const RAIL_W_KEY = 'evadance.agent.railWidth';

const SIDEBAR_W_MIN = 180;
const SIDEBAR_W_MAX = 420;
const RAIL_W_MIN = 160;
const RAIL_W_MAX = 400;

function readStoredWidth(key: string, fallback: number, min: number, max: number): number {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    const n = Number(raw);
    if (!Number.isFinite(n)) return fallback;
    return Math.min(max, Math.max(min, Math.round(n)));
  } catch {
    return fallback;
  }
}

function writeStoredWidth(key: string, value: number) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    /* ignore */
  }
}

function readActiveRunId(): string | null {
  try {
    return sessionStorage.getItem(ACTIVE_RUN_KEY);
  } catch {
    return null;
  }
}

function writeActiveRunId(id: string | null) {
  try {
    if (id) sessionStorage.setItem(ACTIVE_RUN_KEY, id);
    else sessionStorage.removeItem(ACTIVE_RUN_KEY);
  } catch {
    /* ignore */
  }
}

export default function AgentPage() {
  const [message, setMessage] = useState('');
  const [run, setRun] = useState<AgentRun | null>(null);
  const [history, setHistory] = useState<AgentRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [trajOpen, setTrajOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [pendingUserMsg, setPendingUserMsg] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [replyDraft, setReplyDraft] = useState('');
  /** Harness 式：执行中排队的下一条消息（FIFO） */
  const [queue, setQueue] = useState<string[]>([]);
  const [attachments, setAttachments] = useState<PendingAsset[]>([]);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [sidebarWidth, setSidebarWidth] = useState(() =>
    readStoredWidth(SIDEBAR_W_KEY, 260, SIDEBAR_W_MIN, SIDEBAR_W_MAX)
  );
  const [railWidth, setRailWidth] = useState(() =>
    readStoredWidth(RAIL_W_KEY, 228, RAIL_W_MIN, RAIL_W_MAX)
  );
  const [toolCatalog, setToolCatalog] = useState<Record<string, ToolMeta>>({});
  const [plannerInfo, setPlannerInfo] = useState<{
    mode: string;
    model?: string | null;
    note?: string;
  } | null>(null);
  const activeRunIdRef = useRef<string | null>(null);
  const runRef = useRef<AgentRun | null>(null);
  const askInputRef = useRef<HTMLTextAreaElement | null>(null);
  const askPanelRef = useRef<HTMLDivElement | null>(null);
  const opsAnchorRef = useRef<HTMLDivElement | null>(null);
  const scrollBoxRef = useRef<HTMLDivElement | null>(null);
  const latestTurnRef = useRef<HTMLDivElement | null>(null);
  const resizeKindRef = useRef<'sidebar' | 'rail' | null>(null);
  const sidebarWidthRef = useRef(sidebarWidth);
  const railWidthRef = useRef(railWidth);
  sidebarWidthRef.current = sidebarWidth;
  railWidthRef.current = railWidth;

  /** 把目标滚到视口偏上（约 10% 高度处） */
  const frameInUpperMiddle = (
    target: HTMLElement | null,
    behavior: ScrollBehavior = 'smooth'
  ) => {
    const box = scrollBoxRef.current;
    if (!box || !target) return;
    const boxRect = box.getBoundingClientRect();
    const targetRect = target.getBoundingClientRect();
    const desiredY = boxRect.top + boxRect.height * 0.05;
    const nextTop = Math.max(0, box.scrollTop + (targetRect.top - desiredY));
    box.scrollTo({ top: nextTop, behavior });
  };

  const frameLatestDialogue = (behavior: ScrollBehavior = 'smooth') => {
    // 最新对话气泡优先；没有气泡时再落到追问/操作区
    const target =
      latestTurnRef.current || askPanelRef.current || opsAnchorRef.current;
    frameInUpperMiddle(target, behavior);
  };

  useEffect(() => {
    let alive = true;
    api.agent
      .status()
      .then((s) => {
        if (alive) setPlannerInfo({ mode: s.mode, model: s.model, note: s.note });
      })
      .catch(() => {
        if (alive) setPlannerInfo({ mode: 'mock', note: '规划器状态不可用' });
      });
    api.agent
      .tools()
      .then((res) => {
        if (!alive) return;
        const map: Record<string, ToolMeta> = {};
        for (const raw of res.items || []) {
          const name = String(raw.name || '');
          if (!name) continue;
          map[name] = {
            name,
            description: raw.description ? String(raw.description) : undefined,
            plugin: raw.plugin ? String(raw.plugin) : undefined,
            risk: raw.risk ? String(raw.risk) : undefined,
          };
        }
        setToolCatalog(map);
      })
      .catch(() => {
        /* ignore */
      });
    api.agent
      .listRuns(50)
      .then(async (res) => {
        if (!alive) return;
        const items = toAgentRuns(res.items);
        setHistory(items);

        // 刷新后恢复上次打开的对话，避免回到「探索平台能力」落地页
        const savedId = readActiveRunId();
        if (!savedId) return;
        const fromList = items.find((r) => r.id === savedId);
        if (fromList) {
          activeRunIdRef.current = fromList.id;
          setRun(fromList);
          // 再拉一次最新详情（含完整 conversation）
          try {
            const fresh = toAgentRun(await api.agent.getRun(savedId));
            if (!alive) return;
            activeRunIdRef.current = fresh.id;
            setRun(fresh);
            setHistory((prev) => {
              const idx = prev.findIndex((r) => r.id === fresh.id);
              if (idx === -1) return [fresh, ...prev].slice(0, 50);
              const copy = prev.slice();
              copy[idx] = fresh;
              return copy;
            });
          } catch {
            /* 列表项已足够展示 */
          }
          return;
        }
        try {
          const fresh = toAgentRun(await api.agent.getRun(savedId));
          if (!alive) return;
          activeRunIdRef.current = fresh.id;
          setRun(fresh);
          setHistory((prev) => {
            if (prev.some((r) => r.id === fresh.id)) return prev;
            return [fresh, ...prev].slice(0, 50);
          });
        } catch {
          writeActiveRunId(null);
        }
      })
      .catch(() => {
        /* ignore */
      });
    return () => {
      alive = false;
    };
  }, []);

  // 执行中轮询进度（Harness 式：阻塞请求期间也能看到工具/推理状态）
  useEffect(() => {
    const id = activeRunIdRef.current || run?.id;
    const shouldPoll = Boolean(id && (loading || run?.status === 'running'));
    if (!shouldPoll || !id) return;

    let alive = true;
    const tick = async () => {
      try {
        const fresh = toAgentRun(await api.agent.getRun(id));
        if (!alive || activeRunIdRef.current !== id) return;
        setRun(fresh);
        setHistory((prev) => {
          const idx = prev.findIndex((r) => r.id === fresh.id);
          if (idx === -1) return [fresh, ...prev].slice(0, 50);
          const copy = prev.slice();
          copy[idx] = fresh;
          return copy;
        });
      } catch {
        /* ignore transient poll errors */
      }
    };

    void tick();
    const timer = window.setInterval(() => void tick(), 1200);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [loading, run?.id, run?.status]);

  const pendingWriteSteps = useMemo(
    () => run?.plan.steps.filter((s) => s.status === 'awaiting_confirmation') ?? [],
    [run]
  );

  const needsConfirm = pendingWriteSteps.length > 0;
  const awaitingUser = run?.status === 'awaiting_user';
  const pending = run?.loop?.pending ?? null;
  const pendingOptions = pending?.options?.filter(Boolean) ?? [];

  useEffect(() => {
    if (!awaitingUser) {
      setReplyDraft('');
      return;
    }
    const t = window.setTimeout(() => {
      askInputRef.current?.focus({ preventScroll: true });
      frameLatestDialogue('smooth');
    }, 80);
    return () => window.clearTimeout(t);
  }, [awaitingUser, run?.id, pending?.question]);

  const canResumeLoop =
    !!run &&
    !needsConfirm &&
    !awaitingUser &&
    ['interrupted', 'failed'].includes(run.status);

  const canExecutePlan =
    !!run &&
    awaitingUser &&
    pending?.kind === 'approve_plan' &&
    run.plan.steps.some((s) => s.status === 'planned');

  const pendingRequirement = pending?.kind === 'requirement' ? pending.requirement : null;
  const trajectory = run?.loop?.trajectory ?? [];
  const toolStepCount = run?.plan.steps.length ?? 0;

  /** 多轮对话：优先 conversation；旧会话回退首条 message + summary */
  const chatTurns = useMemo(() => {
    if (!run) return [] as Array<{ role: 'user' | 'assistant'; content: string }>;
    const raw = (run.loop?.conversation || []).filter(
      (c): c is { role: string; content: string } =>
        !!c && typeof c.content === 'string' && c.content.trim().length > 0
    );
    const turns: Array<{ role: 'user' | 'assistant'; content: string }> = [];
    for (const c of raw) {
      const role = c.role === 'user' ? 'user' : 'assistant';
      const content = c.content;
      const prev = turns[turns.length - 1];
      // 避免连续两条完全相同的用户消息（轮询竞态 / 重复写入）
      if (
        role === 'user' &&
        prev?.role === 'user' &&
        prev.content.trim() === content.trim()
      ) {
        continue;
      }
      turns.push({ role, content });
    }
    if (turns.length === 0) {
      if (run.message?.trim()) turns.push({ role: 'user', content: run.message });
      const answer = (run.loop?.final_answer || run.plan.summary || '').trim();
      if (answer) turns.push({ role: 'assistant', content: answer });
    } else if (!turns.some((t) => t.role === 'user') && run.message?.trim()) {
      turns.unshift({ role: 'user', content: run.message });
    }
    return turns;
  }, [run]);

  const showPendingUser =
    !!pendingUserMsg?.trim() &&
    !(
      chatTurns.length > 0 &&
      chatTurns[chatTurns.length - 1]?.role === 'user' &&
      chatTurns[chatTurns.length - 1]?.content.trim() === pendingUserMsg.trim()
    );

  const userQuestions = useMemo(() => {
    const entries: Array<{ id: string; content: string }> = [];
    chatTurns.forEach((t, i) => {
      if (t.role !== 'user') return;
      const content = t.content.trim();
      if (!content) return;
      entries.push({ id: `agent-user-msg-${i}`, content });
    });
    if (showPendingUser && pendingUserMsg?.trim()) {
      entries.push({ id: 'agent-user-msg-pending', content: pendingUserMsg.trim() });
    }
    return entries;
  }, [chatTurns, pendingUserMsg, showPendingUser]);

  const jumpToUserMessage = (anchorId: string) => {
    const box = scrollBoxRef.current;
    const target = document.getElementById(anchorId);
    if (!box || !target) return;
    frameInUpperMiddle(target, 'smooth');
    target.classList.add('is-jump-flash');
    window.setTimeout(() => target.classList.remove('is-jump-flash'), 900);
  };

  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      const kind = resizeKindRef.current;
      if (!kind) return;
      const shell = document.querySelector('.agent-shell') as HTMLElement | null;
      if (kind === 'sidebar') {
        const left = shell?.getBoundingClientRect().left ?? 0;
        const w = Math.min(SIDEBAR_W_MAX, Math.max(SIDEBAR_W_MIN, Math.round(e.clientX - left)));
        sidebarWidthRef.current = w;
        setSidebarWidth(w);
      } else {
        const right = shell?.getBoundingClientRect().right ?? window.innerWidth;
        const w = Math.min(RAIL_W_MAX, Math.max(RAIL_W_MIN, Math.round(right - e.clientX)));
        railWidthRef.current = w;
        setRailWidth(w);
      }
    };
    const onUp = () => {
      if (!resizeKindRef.current) return;
      if (resizeKindRef.current === 'sidebar') {
        writeStoredWidth(SIDEBAR_W_KEY, sidebarWidthRef.current);
      } else {
        writeStoredWidth(RAIL_W_KEY, railWidthRef.current);
      }
      resizeKindRef.current = null;
      document.body.classList.remove('is-agent-resizing');
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
  }, []);

  const beginResize = (kind: 'sidebar' | 'rail') => (e: MouseEvent) => {
    e.preventDefault();
    resizeKindRef.current = kind;
    document.body.classList.add('is-agent-resizing');
  };

  // 打开会话 / 新消息：最新对话落在屏幕中间偏上
  useEffect(() => {
    if (!run || chatTurns.length === 0) return;
    const behavior: ScrollBehavior =
      run.status === 'running' || pendingUserMsg ? 'smooth' : 'auto';
    const t = window.setTimeout(() => frameLatestDialogue(behavior), 40);
    return () => window.clearTimeout(t);
  }, [
    run?.id,
    run?.status,
    awaitingUser,
    needsConfirm,
    pendingUserMsg,
    chatTurns.length,
    trajectory.length,
    toolStepCount,
  ]);

  // 切换会话时默认收起
  useEffect(() => {
    setTrajOpen(false);
    setToolsOpen(false);
    setPendingUserMsg(null);
    setQueue([]);
  }, [run?.id]);

  // 仅外部写操作待确认时展开工具抽屉；平时保持收起，由用户手动点开
  useEffect(() => {
    if (needsConfirm) {
      setToolsOpen(true);
    }
  }, [needsConfirm, run?.id]);

  const isBusy = loading || run?.status === 'running';
  runRef.current = run;
  const runningStep = useMemo(
    () => run?.plan.steps.find((s) => s.status === 'running') ?? null,
    [run]
  );
  const busyHint = runningStep
    ? `正在调用 · ${stepKindLabel(runningStep, toolCatalog)} · ${runningStep.title}`
    : run?.loop?.progress?.detail ||
      (run?.status === 'running' ? run.execution_note : null) ||
      (loading ? 'Agent 推理 / 执行中…' : null);

  const rememberRun = (next: AgentRun, opts?: { bump?: boolean }) => {
    activeRunIdRef.current = next.id;
    writeActiveRunId(next.id);
    setRun(next);
    setHistory((prev) => {
      const idx = prev.findIndex((r) => r.id === next.id);
      if (idx === -1) {
        // 新会话：插入列表顶部
        return [next, ...prev].slice(0, 50);
      }
      // 已有会话：默认保持原顺序，避免点击跳序
      if (!opts?.bump) {
        const copy = prev.slice();
        copy[idx] = next;
        return copy;
      }
      const rest = prev.filter((r) => r.id !== next.id);
      return [next, ...rest].slice(0, 50);
    });
  };

  const handleDeleteRun = async (runId: string, e: MouseEvent) => {
    e.stopPropagation();
    try {
      await api.agent.deleteRun(runId);
      setHistory((prev) => prev.filter((r) => r.id !== runId));
      if (run?.id === runId) {
        writeActiveRunId(null);
        setRun(null);
        setMessage('');
        setExpanded({});
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '删除失败');
    }
  };

  const handleNewChat = () => {
    writeActiveRunId(null);
    activeRunIdRef.current = null;
    setRun(null);
    setMessage('');
    setQueue([]);
    setAttachments([]);
    setError(null);
    setExpanded({});
    setSidebarOpen(false);
  };

  const pickAnyFiles = () => {
    const el = fileInputRef.current;
    if (!el || uploading) return;
    el.accept = '';
    el.value = '';
    el.click();
  };

  const onFilesSelected = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    setError(null);
    const next: PendingAsset[] = [];
    try {
      for (const file of Array.from(files)) {
        const res = await videoEditApi.upload(file);
        if (!res?.asset_id) throw new Error(`上传失败：${file.name}`);
        next.push(assetFromUpload(res));
      }
      setAttachments((prev) => [...prev, ...next]);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '上传失败');
    } finally {
      setUploading(false);
    }
  };

  const sendTurn = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    const current = runRef.current;

    const finishAndFlush = () => {
      setLoading(false);
      setQueue((q) => {
        if (q.length === 0) return q;
        const [head, ...rest] = q;
        window.setTimeout(() => {
          void sendTurn(head);
        }, 0);
        return rest;
      });
    };

    if (current?.status === 'awaiting_user') {
      setPendingUserMsg(trimmed);
      setMessage('');
      setReplyDraft('');
      setLoading(true);
      setError(null);
      try {
        const next = toAgentRun(await api.agent.reply(current.id, trimmed));
        rememberRun(next);
        setPendingUserMsg(null);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : '回复失败');
        setMessage(trimmed);
        setPendingUserMsg(null);
      } finally {
        finishAndFlush();
      }
      return;
    }

    if (
      current &&
      ['succeeded', 'failed', 'interrupted', 'planned'].includes(current.status) &&
      !(current.plan.steps.some((s) => s.status === 'awaiting_confirmation'))
    ) {
      setPendingUserMsg(trimmed);
      setMessage('');
      setLoading(true);
      setError(null);
      try {
        const next = toAgentRun(await api.agent.message(current.id, trimmed));
        rememberRun(next);
        setPendingUserMsg(null);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : '发送失败');
        setMessage(trimmed);
        setPendingUserMsg(null);
      } finally {
        finishAndFlush();
      }
      return;
    }

    if (current?.plan.steps.some((s) => s.status === 'awaiting_confirmation')) {
      setError('请先确认或取消写操作，再发送新消息');
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const created = await api.agent.plan(trimmed, { mode: 'react', auto_start: false });
      const createdRun = toAgentRun(created.run);
      rememberRun(createdRun, { bump: true });
      setExpanded({});
      setMessage('');
      setPendingUserMsg(null);
      const next = toAgentRun(await api.agent.loop(createdRun.id));
      rememberRun(next, { bump: true });
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '请求失败');
    } finally {
      finishAndFlush();
    }
  };

  const handleReply = async (text?: string) => {
    const outbound = composeOutbound(text ?? replyDraft ?? message, attachments);
    if (!outbound.trim()) return;
    setAttachments([]);
    if (!run || isBusy) {
      if (isBusy) {
        setQueue((q) => [...q, outbound]);
        setMessage('');
        setReplyDraft('');
      }
      return;
    }
    setReplyDraft('');
    setMessage('');
    await sendTurn(outbound);
  };

  const enqueueOrSend = (text: string) => {
    const outbound = composeOutbound(text, attachments);
    if (!outbound.trim()) return;
    setAttachments([]);
    if (isBusy) {
      // Harness：忙时发送 = 排队到下一轮
      setQueue((q) => [...q, outbound]);
      setMessage('');
      return;
    }
    setMessage('');
    void sendTurn(outbound);
  };

  const handlePlan = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!message.trim() && attachments.length === 0) return;
    enqueueOrSend(message);
  };

  const handleStop = async () => {
    const id = activeRunIdRef.current || run?.id;
    if (!id) return;
    try {
      const next = toAgentRun(await api.agent.stop(id));
      rememberRun(next);
      try {
        const fresh = toAgentRun(await api.agent.getRun(id));
        rememberRun(fresh);
      } catch {
        /* ignore */
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '停止失败');
    }
  };

  const handleResumeLoop = async () => {
    if (!run || !canResumeLoop) return;
    setLoading(true);
    setError(null);
    try {
      const next = toAgentRun(await api.agent.loop(run.id, { resume: true }));
      rememberRun(next);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '继续失败');
    } finally {
      setLoading(false);
    }
  };

  const handleConfirm = async (stepId?: string) => {
    if (!run) return;
    setLoading(true);
    setError(null);
    try {
      const next = toAgentRun(
        await api.agent.confirm(run.id, stepId ? [stepId] : undefined)
      );
      rememberRun(next);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '确认失败');
    } finally {
      setLoading(false);
    }
  };

  const handleCancelWrites = async (stepId?: string) => {
    if (!run) return;
    setLoading(true);
    setError(null);
    try {
      const next = toAgentRun(
        await api.agent.cancel(run.id, stepId ? [stepId] : undefined)
      );
      rememberRun(next);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '取消失败');
    } finally {
      setLoading(false);
    }
  };

  const canSend = Boolean(message.trim() || attachments.length > 0);
  /** Harness：忙且无可发送内容 → 主按钮是停止；有草稿/附件 → 发送（排队） */
  const primaryStops = isBusy && !canSend;

  const onComposerKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      if (e.nativeEvent.isComposing || e.repeat) return;
      e.preventDefault();
      if (primaryStops) {
        void handleStop();
        return;
      }
      if (!canSend) return;
      enqueueOrSend(message);
    }
  };

  const renderComposer = (variant: 'landing' | 'dock') => {
    const placeholder = isBusy
      ? queue.length > 0
        ? `已排队 ${queue.length} 条 · Enter 继续排队 · 空草稿点停止`
        : '执行中可输入下一条（Enter 排队）· 空草稿点停止'
      : awaitingUser
        ? pending?.question || '回复 Agent 的问题…'
        : variant === 'dock'
          ? '发送消息、继续任务，或点 + 上传任意文件…'
          : '随便聊，或直接说要办的事；点 + 可上传任意文件';

    const primaryBtn = primaryStops ? (
      <button type="button" className="agent-stop" onClick={handleStop} aria-label="停止">
        停止
      </button>
    ) : (
      <button
        type="submit"
        className="agent-send"
        disabled={!canSend || uploading}
        aria-label={isBusy ? '排队发送' : '发送'}
        title={isBusy ? '排队到下一轮' : '发送'}
      >
        <SendIcon />
      </button>
    );

    const attachChips =
      attachments.length > 0 || uploading ? (
        <div className="agent-attach" aria-label="已上传素材">
          {uploading && <div className="agent-attach__status">上传中…</div>}
          <ul className="agent-attach__list">
            {attachments.map((a) => (
              <li key={a.asset_id} className="agent-attach__chip">
                <span className="agent-attach__kind">{kindLabel(a.kind)}</span>
                <span className="agent-attach__name" title={a.filename}>
                  {a.filename}
                </span>
                {(formatDuration(a.duration_sec) || formatBytes(a.size_bytes)) && (
                  <span className="agent-attach__meta">
                    {[formatDuration(a.duration_sec), formatBytes(a.size_bytes)]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                )}
                <button
                  type="button"
                  className="agent-attach__rm"
                  title="移除"
                  onClick={() =>
                    setAttachments((prev) => prev.filter((x) => x.asset_id !== a.asset_id))
                  }
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null;

    return (
    <form
      className={`agent-prompt agent-prompt--${variant}`}
      onSubmit={handlePlan}
    >
      <input
        ref={fileInputRef}
        type="file"
        className="agent-file-input"
        multiple
        hidden
        onChange={(e) => {
          void onFilesSelected(e.target.files);
          e.target.value = '';
        }}
      />

      {variant === 'landing' && (
        <div className="agent-prompt__hintline">
          {plannerInfo?.mode === 'llm'
            ? `${plannerInfo.model || 'LLM'} · 自动追问 · 出计划 · 调工具`
            : '自动追问 · 出计划 · 调工具（写飞书需确认）'}
        </div>
      )}

      {attachChips}

      {variant === 'dock' && queue.length > 0 && (
        <div className="agent-queue" aria-label="排队消息">
          <div className="agent-queue__head">
            {queue.length} 条已排队
            <button
              type="button"
              className="agent-queue__clear"
              onClick={() => setQueue([])}
            >
              清空
            </button>
          </div>
          <ul className="agent-queue__list">
            {queue.map((item, i) => (
              <li key={`q-${i}-${item.slice(0, 12)}`} className="agent-queue__item">
                <span className="agent-queue__text">{shortTitle(item)}</span>
                <button
                  type="button"
                  className="agent-queue__rm"
                  title="移除"
                  onClick={() => setQueue((q) => q.filter((_, j) => j !== i))}
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className={variant === 'dock' ? 'agent-dock__row' : undefined}>
        {variant === 'dock' && (
          <button
            type="button"
            className="agent-icon-btn"
            title="上传任意文件"
            aria-label="上传任意文件"
            disabled={uploading}
            onClick={pickAnyFiles}
          >
            +
          </button>
        )}

        <textarea
          className="agent-prompt__input"
          rows={variant === 'dock' ? 1 : 3}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={onComposerKeyDown}
          placeholder={placeholder}
        />

        {variant === 'landing' && (
          <div className="agent-prompt__bar">
            <div className="agent-prompt__tools">
              <button
                type="button"
                className="agent-icon-btn"
                title="上传任意文件"
                aria-label="上传任意文件"
                disabled={uploading}
                onClick={pickAnyFiles}
              >
                +
              </button>
              <span className="agent-prompt__bar-hint">
                {uploading
                  ? '正在上传…'
                  : isBusy
                    ? 'Enter 排队 · 空草稿停止'
                    : '点 + 上传任意文件 · Enter 发送'}
              </span>
            </div>
            {primaryBtn}
          </div>
        )}

        {variant === 'dock' && (
          <>
            <Link
              className="agent-dock-model"
              to="/agent/settings"
              title="打开 Agent 配置"
            >
              {plannerInfo?.model || run?.plan.planner || 'model'}
            </Link>
            {primaryBtn}
          </>
        )}
      </div>
    </form>
    );
  };

  return (
    <div
      className={`agent-shell${sidebarOpen ? ' is-sidebar-open' : ''}`}
      style={
        {
          '--agent-sidebar': `${sidebarWidth}px`,
          '--agent-rail': `${railWidth}px`,
        } as CSSProperties
      }
    >
      <button
        type="button"
        className="agent-sidebar-backdrop"
        aria-label="关闭侧栏"
        onClick={() => setSidebarOpen(false)}
      />

      <aside className="agent-sidebar">
        <div
          className="agent-resize agent-resize--sidebar"
          title="拖拽调节宽度"
          onMouseDown={beginResize('sidebar')}
        />
        <div className="agent-sidebar__top">
          <div className="agent-workspace">
            <div className="agent-workspace__mark">ED</div>
            <div className="agent-workspace__meta">
              <strong>EvaDance</strong>
            </div>
          </div>

          <button type="button" className="agent-newchat" onClick={handleNewChat}>
            <span className="agent-newchat__plus">+</span>
            新对话
          </button>

          <div className="agent-sidebar__section">
            <div className="agent-sidebar__label">最近对话</div>
            <div className="agent-history">
              {history.length === 0 && (
                <p className="agent-history__empty">发送任务后会出现在这里（已持久化）</p>
              )}
              {history.map((item) => (
                <div
                  key={item.id}
                  className={`agent-history__row${run?.id === item.id ? ' is-active' : ''}`}
                >
                  <button
                    type="button"
                    className="agent-history__item"
                    onClick={() => {
                      writeActiveRunId(item.id);
                      activeRunIdRef.current = item.id;
                      setRun(item);
                      setMessage('');
                      setSidebarOpen(false);
                      void api.agent
                        .getRun(item.id)
                        .then((raw) => {
                          const fresh = toAgentRun(raw);
                          if (activeRunIdRef.current !== fresh.id) return;
                          rememberRun(fresh);
                        })
                        .catch(() => {
                          /* 列表缓存可继续用 */
                        });
                    }}
                  >
                    <span className="agent-history__title">{shortTitle(item.message)}</span>
                    <span className={`agent-history__status agent-history__status--${statusTone(item.status)}`}>
                      <i className={`agent-status-dot agent-status-dot--${statusTone(item.status)}`} aria-hidden />
                      {statusLabel(item.status)}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="agent-history__del"
                    title="删除对话"
                    onClick={(e) => handleDeleteRun(item.id, e)}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      </aside>

      <div className="agent-stage">
        {error && <div className="agent-alert">{error}</div>}

        {!run ? (
          <div className="agent-landing">
            <button
              type="button"
              className="agent-mobile-toggle agent-mobile-toggle--float"
              onClick={() => setSidebarOpen(true)}
            >
              菜单
            </button>
            <div className="agent-hero">
              <p className="agent-hero__brand">EvaDance</p>
              <h1 className="agent-hero__title">平台 Agent</h1>
              <p className="agent-hero__sub">
                闲聊、追问、编排计划；需要时调用自动化与资源工具
              </p>
            </div>
            <div className="agent-landing__composer">
              {renderComposer('landing')}
              <div className="agent-landing__hints">
                {EXAMPLES.slice(0, 2).map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    className="agent-hint-chip agent-hint-chip--lg"
                    onClick={() => setMessage(ex)}
                    disabled={isBusy}
                  >
                    {shortTitle(ex)}
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="agent-thread">
            <div className="agent-thread__main">
              <div className="agent-thread__scroll" ref={scrollBoxRef}>
                <div className="agent-thread__scroll-inner">
              {chatTurns.map((turn, i) => {
                const isLatest = i === chatTurns.length - 1 && !pendingUserMsg;
                return turn.role === 'user' ? (
                  <div
                    key={`turn-${i}-u`}
                    id={`agent-user-msg-${i}`}
                    className="agent-msg agent-msg--user"
                    ref={isLatest ? latestTurnRef : undefined}
                  >
                    <AgentUserBubble content={turn.content} />
                  </div>
                ) : (
                  <div
                    key={`turn-${i}-a`}
                    className="agent-msg agent-msg--assistant"
                    ref={isLatest ? latestTurnRef : undefined}
                  >
                    <div className="agent-msg__avatar" aria-hidden>
                      ED
                    </div>
                    <div className="agent-msg__bubble agent-msg__bubble--assistant">
                      <AgentRichText text={turn.content} />
                    </div>
                  </div>
                );
              })}

              {showPendingUser && pendingUserMsg && (
                <div
                  id="agent-user-msg-pending"
                  className="agent-msg agent-msg--user is-pending"
                  ref={latestTurnRef}
                >
                  <AgentUserBubble content={pendingUserMsg} />
                </div>
              )}

              <div className="agent-thread__extras" ref={opsAnchorRef}>
                  {run.plan.planner_fallback && (
                    <p className="agent-note is-warn">{run.plan.planner_fallback}</p>
                  )}
                  {run.execution_note && <p className="agent-note">{run.execution_note}</p>}

                  {awaitingUser && pending && (
                    <div
                      ref={askPanelRef}
                      className={`agent-ask${pending.kind === 'requirement' ? ' is-requirement' : ''}${
                        pending.kind === 'approve_plan' ? ' is-plan' : ''
                      }`}
                    >
                      <div className="agent-ask__text">
                        <strong>
                          {pending.kind === 'approve_plan'
                            ? '计划待确认'
                            : pending.kind === 'requirement'
                              ? '能力需求草案'
                              : '需要你回答'}
                        </strong>
                        <span>
                          <AgentRichText text={pending.question || ''} />
                        </span>
                      </div>
                      {pendingRequirement && (
                        <div className="agent-req">
                          <div className="agent-req__title">{pendingRequirement.title}</div>
                          {pendingRequirement.problem && (
                            <p>
                              <em>问题</em> {pendingRequirement.problem}
                            </p>
                          )}
                          {pendingRequirement.proposed_capability && (
                            <p>
                              <em>建议能力</em> {pendingRequirement.proposed_capability}
                            </p>
                          )}
                          {(pendingRequirement.acceptance_criteria?.length ?? 0) > 0 && (
                            <ul>
                              {pendingRequirement.acceptance_criteria!.map((c) => (
                                <li key={c}>{c}</li>
                              ))}
                            </ul>
                          )}
                          {(pendingRequirement.related_existing?.length ?? 0) > 0 && (
                            <p className="agent-req__related">
                              相关现有工具：{pendingRequirement.related_existing!.join(' · ')}
                            </p>
                          )}
                        </div>
                      )}
                      {(pendingOptions.length > 0 || canExecutePlan) && (
                        <div className="agent-ask__options">
                          {canExecutePlan && !pendingOptions.includes('执行') && (
                            <button
                              type="button"
                              className="agent-ask__opt is-primary"
                              disabled={loading}
                              onClick={() => handleReply('执行')}
                            >
                              执行此计划
                            </button>
                          )}
                          {pendingOptions.map((opt) => (
                            <button
                              key={opt}
                              type="button"
                              className={`agent-ask__opt${
                                opt === '执行' || opt === '知道了' ? ' is-primary' : ''
                              }`}
                              disabled={loading}
                              onClick={() => handleReply(opt)}
                            >
                              {opt}
                            </button>
                          ))}
                        </div>
                      )}
                      <form
                        className="agent-ask__form"
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleReply(replyDraft);
                        }}
                      >
                        <label className="agent-ask__label" htmlFor="agent-ask-input">
                          针对当前问题回复
                        </label>
                        <div className="agent-ask__form-row">
                          <textarea
                            id="agent-ask-input"
                            ref={askInputRef}
                            className="agent-ask__input"
                            rows={3}
                            value={replyDraft}
                            onChange={(e) => setReplyDraft(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' && !e.shiftKey) {
                                e.preventDefault();
                                void handleReply(replyDraft);
                              }
                            }}
                            placeholder={
                              pending.kind === 'requirement'
                                ? '确认需求、补充细节，或点上方快捷选项…'
                                : pending.kind === 'approve_plan'
                                  ? '回复「执行」或说明要怎么改计划…'
                                  : pendingOptions.length > 0
                                    ? '点上方选项，或在此输入你的回答…'
                                    : '在这里回答上面的问题…'
                            }
                            disabled={loading}
                          />
                          <button
                            type="submit"
                            className="agent-ask__send"
                            disabled={loading || !replyDraft.trim()}
                          >
                            {loading ? '提交中…' : '回复此问题'}
                          </button>
                        </div>
                      </form>
                    </div>
                  )}

                  {canResumeLoop && (
                    <button
                      type="button"
                      className="agent-exec-btn"
                      onClick={handleResumeLoop}
                      disabled={loading}
                    >
                      {loading ? '继续中…' : '继续'}
                    </button>
                  )}

                  {needsConfirm && (
                    <div className="agent-confirm">
                      <div className="agent-confirm__text">
                        <strong>需要确认写操作</strong>
                        <span>
                          {(() => {
                            const tools = pendingWriteSteps
                              .map((s) => s.tool || s.title)
                              .filter(Boolean);
                            const looksExternal = tools.some((t) =>
                              /assignment|feishu|飞书|write_back|apply|auto_push|scheduler|data_analysis\.sync/i.test(
                                String(t)
                              )
                            );
                            const tip = tools.length
                              ? tools.join('、')
                              : `${pendingWriteSteps.length} 步`;
                            return looksExternal
                              ? `${tip} 将写入飞书/外部系统。确认后继续；取消则跳过。`
                              : `${tip} 待确认执行。确认后继续；取消则跳过。`;
                          })()}
                        </span>
                      </div>
                      <div className="agent-confirm__actions">
                        <button
                          type="button"
                          className="agent-confirm__ok"
                          onClick={() => handleConfirm()}
                          disabled={loading}
                        >
                          {loading ? '处理中…' : '确认执行'}
                        </button>
                        <button
                          type="button"
                          className="agent-confirm__cancel"
                          onClick={() => handleCancelWrites()}
                          disabled={loading}
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  )}

                  {trajectory.length > 0 && (
                    <div className={`agent-drawer${trajOpen ? ' is-open' : ''}`}>
                      <button
                        type="button"
                        className="agent-drawer__toggle"
                        aria-expanded={trajOpen}
                        onClick={() => setTrajOpen((v) => !v)}
                      >
                        <span className="agent-drawer__chevron" aria-hidden />
                        <span className="agent-drawer__title">推理轨迹</span>
                        <span className="agent-drawer__meta">{trajectory.length} 步</span>
                      </button>
                      {trajOpen && (
                        <div className="agent-drawer__body agent-react">
                          {trajectory.map((item, i) => {
                            const ann = item.tool ? annotateTool(item.tool, toolCatalog) : null;
                            return (
                              <div key={`traj-${i}`} className="agent-react__item">
                                <div className="agent-react__thought">
                                  <span className="agent-react__n">{i + 1}</span>
                                  <AgentRichText
                                    text={item.thought || '…'}
                                    className="agent-react__md"
                                  />
                                </div>
                                {item.action === 'call_tool' && (
                                  <div className="agent-react__act">
                                    <span className={`agent-kind agent-kind--${ann?.kind || 'other'}`}>
                                      {ann?.kindLabel || '工具'}
                                    </span>
                                    <span className="agent-react__toolname">{item.tool}</span>
                                    {ann?.pluginLabel && (
                                      <span className="agent-react__plugin">{ann.pluginLabel}</span>
                                    )}
                                    {item.observation ? (
                                      <span className="agent-react__obs">
                                        {' · '}
                                        <AgentRichText
                                          text={item.observation}
                                          className="agent-react__md is-inline"
                                        />
                                      </span>
                                    ) : null}
                                  </div>
                                )}
                                {item.action === 'ask_user' && (
                                  <div className="agent-react__act is-ask">
                                    <span className="agent-react__act-prefix">追问 · </span>
                                    <AgentRichText
                                      text={item.question || item.final_answer || ''}
                                      className="agent-react__md"
                                    />
                                  </div>
                                )}
                                {item.action === 'propose_plan' && (
                                  <div className="agent-react__act is-plan">
                                    <span className="agent-react__act-prefix">计划 · </span>
                                    <AgentRichText
                                      text={item.final_answer || item.question || ''}
                                      className="agent-react__md"
                                    />
                                  </div>
                                )}
                                {item.action === 'propose_requirement' && (
                                  <div className="agent-react__act is-req">
                                    <span className="agent-react__act-prefix">需求 · </span>
                                    <AgentRichText
                                      text={
                                        item.requirement?.title ||
                                        item.final_answer ||
                                        '能力缺口'
                                      }
                                      className="agent-react__md"
                                    />
                                  </div>
                                )}
                                {item.action === 'finish' && item.final_answer && (
                                  <div className="agent-react__act is-finish">
                                    <span className="agent-react__act-prefix">结论 · </span>
                                    <AgentRichText
                                      text={item.final_answer}
                                      className="agent-react__md"
                                    />
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}

                  <div className={`agent-drawer agent-drawer--tools${toolsOpen ? ' is-open' : ''}`}>
                    <button
                      type="button"
                      className="agent-drawer__toggle"
                      aria-expanded={toolsOpen}
                      onClick={() => setToolsOpen((v) => !v)}
                    >
                      <span className="agent-drawer__chevron" aria-hidden />
                      <span className="agent-drawer__title">调用的工具 / 自动化流程</span>
                      <span className="agent-drawer__meta">
                        {toolStepCount > 0 ? `${toolStepCount} 个` : '未调用'}
                      </span>
                    </button>
                    {toolsOpen && (
                    <div className="agent-drawer__body agent-trace">
                    {run.plan.steps.length === 0 && (
                      <p className="agent-note">尚未调用工具。计划确认或执行后会出现在这里。</p>
                    )}
                    {run.plan.steps.map((s, i) => {
                      const summary = resultSummary(s);
                      const open = expanded[s.id];
                      const awaiting = s.status === 'awaiting_confirmation';
                      const ann = annotateTool(s.tool, toolCatalog);
                      const kindLabel = stepKindLabel(s, toolCatalog);
                      const isRunning = s.status === 'running' || (loading && runningStep?.id === s.id);
                      return (
                        <div
                          key={s.id}
                          className={`agent-trace__item agent-trace__item--${s.status}${
                            open ? ' is-open is-wide' : ''
                          }${awaiting ? ' is-wide' : ''}${isRunning ? ' is-running' : ''}`}
                          style={{ animationDelay: `${i * 40}ms` }}
                        >
                          <div className="agent-trace__head">
                            <span className="agent-trace__icon" aria-hidden>
                              {isRunning ? <span className="agent-spin-inline" /> : i + 1}
                            </span>
                            <div className="agent-trace__titles">
                              <div className="agent-trace__kindrow">
                                <span className={`agent-kind agent-kind--${ann.kind !== 'other' ? ann.kind : s.kind || 'other'}`}>
                                  {kindLabel}
                                </span>
                                {(s.plugin || ann.pluginLabel) && (
                                  <span className="agent-trace__plugin">
                                    {ann.pluginLabel || s.plugin}
                                  </span>
                                )}
                              </div>
                              <strong>{s.title}</strong>
                              <span className="agent-trace__tool" title={s.description || ann.description || s.tool}>
                                {s.tool}
                                {(s.description || ann.description) &&
                                  ` · ${s.description || ann.description}`}
                              </span>
                            </div>
                            <div className="agent-trace__tags">
                              <span className="agent-badge">{riskLabel(s.risk)}</span>
                              <span className={`agent-badge agent-badge--${s.status}`}>
                                {isRunning ? '执行中' : statusLabel(s.status)}
                              </span>
                            </div>
                          </div>

                          {s.args && Object.keys(s.args).length > 0 && (
                            <div className="agent-trace__args">
                              参数 ·{' '}
                              {Object.entries(s.args)
                                .map(([k, v]) => `${k}=${String(v)}`)
                                .join(' · ')}
                            </div>
                          )}

                          {summary && (
                            <div className={`agent-trace__result${s.error ? ' is-error' : ''}`}>
                              <AgentRichText text={summary} />
                              {s.result && (
                                <button
                                  type="button"
                                  className="agent-link-btn"
                                  onClick={() =>
                                    setExpanded((prev) => ({
                                      ...prev,
                                      [s.id]: !prev[s.id],
                                    }))
                                  }
                                >
                                  {open ? '收起详情' : '查看详情'}
                                </button>
                              )}
                              {open && s.result && (
                                <pre className="agent-json">
                                  {JSON.stringify(s.result, null, 2)}
                                </pre>
                              )}
                            </div>
                          )}

                          {awaiting && (
                            <div className="agent-trace__confirm">
                              <button
                                type="button"
                                className="agent-confirm__ok"
                                onClick={() => handleConfirm(s.id)}
                                disabled={loading}
                              >
                                确认此步
                              </button>
                              <button
                                type="button"
                                className="agent-confirm__cancel"
                                onClick={() => handleCancelWrites(s.id)}
                                disabled={loading}
                              >
                                取消此步
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                    </div>
                    )}
                  </div>
              </div>
              </div>
            </div>

            <div className="agent-thread__dock">
              {awaitingUser && pending ? (
                <div className="agent-dock-hint" role="status">
                  <span>也可在下方输入框直接回复当前问题</span>
                  <button
                    type="button"
                    className="agent-dock-hint__btn"
                    onClick={() => {
                      askInputRef.current?.focus({ preventScroll: true });
                      frameLatestDialogue('smooth');
                    }}
                  >
                    去上方回复
                  </button>
                </div>
              ) : null}
              {renderComposer('dock')}
            </div>
            </div>

            <aside className="agent-rail" aria-label="本轮提问">
              <div
                className="agent-resize agent-resize--rail"
                title="拖拽调节宽度"
                onMouseDown={beginResize('rail')}
              />
              <div className="agent-rail__top">
                <button
                  type="button"
                  className="agent-mobile-toggle"
                  onClick={() => setSidebarOpen(true)}
                >
                  菜单
                </button>
                <div className="agent-rail__label">本轮提问</div>
              </div>

              <div className="agent-rail__asks">
                {userQuestions.length === 0 ? (
                  <p className="agent-rail__asks-empty">发送消息后会出现在这里</p>
                ) : (
                  <ol className="agent-rail__asks-list">
                    {userQuestions.map((q, i) => (
                      <li key={q.id} className="agent-rail__ask">
                        <button
                          type="button"
                          className="agent-rail__ask-btn"
                          onClick={() => jumpToUserMessage(q.id)}
                          title="跳转到该提问"
                        >
                          <span className="agent-rail__ask-n">{i + 1}</span>
                          <span className="agent-rail__ask-text">{q.content}</span>
                        </button>
                      </li>
                    ))}
                  </ol>
                )}
              </div>

              {isBusy && busyHint ? (
                <div className="agent-busybar agent-busybar--rail" role="status" aria-live="polite">
                  <span className="agent-busybar__spin" aria-hidden />
                  <span className="agent-busybar__text">{busyHint}</span>
                </div>
              ) : null}

              <div className="agent-rail__actions">
                {isBusy ? (
                  <button type="button" className="agent-stop agent-stop--rail" onClick={handleStop}>
                    停止
                  </button>
                ) : null}
                {canResumeLoop ? (
                  <button
                    type="button"
                    className="agent-rail__resume"
                    onClick={() => void handleResumeLoop()}
                    disabled={loading}
                  >
                    {loading ? '继续中…' : '继续'}
                  </button>
                ) : null}
              </div>
            </aside>
          </div>
        )}
      </div>
    </div>
  );
}

function SendIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M12 19V5M12 5l-6 6M12 5l6 6"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
