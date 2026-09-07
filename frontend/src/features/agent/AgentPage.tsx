import { FormEvent, KeyboardEvent, MouseEvent, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../../api/client';
import { AgentRichText } from './AgentRichText';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import './agent.css';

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
  const t = text.trim().replace(/\s+/g, ' ');
  return t.length > 28 ? `${t.slice(0, 28)}…` : t || '未命名对话';
}

const ACTIVE_RUN_KEY = 'evadance.agent.activeRunId';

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
  const [toolCatalog, setToolCatalog] = useState<Record<string, ToolMeta>>({});
  const [plannerInfo, setPlannerInfo] = useState<{
    mode: string;
    model?: string | null;
    note?: string;
  } | null>(null);
  const activeRunIdRef = useRef<string | null>(null);
  const askInputRef = useRef<HTMLTextAreaElement | null>(null);
  const askPanelRef = useRef<HTMLDivElement | null>(null);
  const opsAnchorRef = useRef<HTMLDivElement | null>(null);
  const scrollBoxRef = useRef<HTMLDivElement | null>(null);
  const latestTurnRef = useRef<HTMLDivElement | null>(null);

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
              const rest = prev.filter((r) => r.id !== fresh.id);
              return [fresh, ...rest].slice(0, 50);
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
      turns.push({ role, content: c.content });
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
  }, [run?.id]);

  // 有待确认写入或正在执行工具时自动展开工具抽屉
  useEffect(() => {
    if (needsConfirm || (toolStepCount > 0 && run?.status === 'running')) {
      setToolsOpen(true);
    }
  }, [needsConfirm, toolStepCount, run?.status, run?.id]);

  const doneCount = useMemo(
    () =>
      run?.plan.steps.filter((s) =>
        ['succeeded', 'cancelled', 'skipped_needs_confirmation'].includes(s.status)
      ).length ?? 0,
    [run]
  );

  const isBusy = loading || run?.status === 'running';
  const runningStep = useMemo(
    () => run?.plan.steps.find((s) => s.status === 'running') ?? null,
    [run]
  );
  const busyHint = runningStep
    ? `正在调用 · ${stepKindLabel(runningStep, toolCatalog)} · ${runningStep.title}`
    : loading
      ? 'Agent 推理 / 执行中…'
      : null;

  const rememberRun = (next: AgentRun) => {
    activeRunIdRef.current = next.id;
    writeActiveRunId(next.id);
    setRun(next);
    setHistory((prev) => {
      const rest = prev.filter((r) => r.id !== next.id);
      return [next, ...rest].slice(0, 20);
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
    setError(null);
    setExpanded({});
    setSidebarOpen(false);
  };

  const handleReply = async (text?: string) => {
    if (!run || loading) return;
    const reply = (text ?? replyDraft ?? message).trim();
    if (!reply) return;
    setPendingUserMsg(reply);
    setMessage('');
    setReplyDraft('');
    setLoading(true);
    setError(null);
    try {
      const next = toAgentRun(await api.agent.reply(run.id, reply));
      rememberRun(next);
      setPendingUserMsg(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '回复失败');
      setMessage(reply);
      setPendingUserMsg(null);
    } finally {
      setLoading(false);
    }
  };

  const handlePlan = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!message.trim() || loading) return;
    const text = message.trim();

    if (run?.status === 'awaiting_user') {
      await handleReply(text);
      return;
    }

    // 同会话继续（Cursor 式）
    if (
      run &&
      ['succeeded', 'failed', 'interrupted', 'planned'].includes(run.status) &&
      !needsConfirm
    ) {
      setPendingUserMsg(text);
      setMessage('');
      setLoading(true);
      setError(null);
      try {
        const next = toAgentRun(await api.agent.message(run.id, text));
        rememberRun(next);
        setPendingUserMsg(null);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : '发送失败');
        setMessage(text);
        setPendingUserMsg(null);
      } finally {
        setLoading(false);
      }
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const created = await api.agent.plan(text, { mode: 'react', auto_start: false });
      const createdRun = toAgentRun(created.run);
      rememberRun(createdRun);
      setExpanded({});
      setMessage('');
      setPendingUserMsg(null);
      const next = toAgentRun(await api.agent.loop(createdRun.id));
      rememberRun(next);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '请求失败');
    } finally {
      setLoading(false);
    }
  };

  const handleStop = async () => {
    const id = activeRunIdRef.current || run?.id;
    if (!id) return;
    try {
      const next = toAgentRun(await api.agent.stop(id));
      rememberRun(next);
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

  const onComposerKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void handlePlan();
    }
  };

  const renderComposer = (variant: 'landing' | 'dock') => (
    <form
      className={`agent-prompt agent-prompt--${variant}`}
      onSubmit={handlePlan}
    >
      {variant === 'landing' && (
        <div className="agent-prompt__hintline">
          会根据你的话自动：追问 · 只出计划 · 或直接执行（写飞书仍需确认）
        </div>
      )}

      <div className={variant === 'dock' ? 'agent-dock__row' : undefined}>
        {variant === 'dock' && (
          <>
            <button
              type="button"
              className="agent-icon-btn"
              title="插入示例"
              onClick={() => setMessage(EXAMPLES[0])}
              disabled={loading}
            >
              +
            </button>
              <span className="agent-dock-chip agent-dock-chip--static" title="LangGraph Agent">
              {awaitingUser ? '等待你的回复' : 'LangGraph Agent'}
            </span>
          </>
        )}

        <textarea
          className="agent-prompt__input"
          rows={variant === 'dock' ? 1 : 3}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={onComposerKeyDown}
          placeholder={
            awaitingUser
              ? pending?.question || '回复 Agent 的问题…'
              : variant === 'dock'
                ? '发送消息开始新任务，或在追问时直接回复…'
                : '随便聊，或直接说要办的事；缺能力时会给你写需求草案'
          }
          disabled={loading}
        />

        {variant === 'landing' && (
          <div className="agent-prompt__bar">
            <div className="agent-prompt__tools">
              <button
                type="button"
                className="agent-icon-btn"
                title="插入示例"
                onClick={() => setMessage(EXAMPLES[0])}
                disabled={loading}
              >
                +
              </button>
              <div className="agent-prompt__hints">
                {EXAMPLES.slice(0, 2).map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    className="agent-hint-chip"
                    onClick={() => setMessage(ex)}
                    disabled={loading}
                  >
                    {shortTitle(ex)}
                  </button>
                ))}
              </div>
            </div>
            {loading ? (
              <button type="button" className="agent-stop" onClick={handleStop}>
                停止
              </button>
            ) : (
              <button
                type="submit"
                className="agent-send"
                disabled={!message.trim()}
                aria-label="发送"
              >
                <SendIcon />
              </button>
            )}
          </div>
        )}

        {variant === 'dock' && (
          <>
            <span className="agent-dock-model" title="当前规划器">
              {run?.plan.planner || 'react'}
            </span>
            {loading ? (
              <button type="button" className="agent-stop" onClick={handleStop}>
                停止
              </button>
            ) : (
              <button
                type="submit"
                className="agent-send"
                disabled={!message.trim()}
                aria-label="发送"
              >
                <SendIcon />
              </button>
            )}
          </>
        )}
      </div>
    </form>
  );

  return (
    <div className={`agent-shell${sidebarOpen ? ' is-sidebar-open' : ''}`}>
      <button
        type="button"
        className="agent-sidebar-backdrop"
        aria-label="关闭侧栏"
        onClick={() => setSidebarOpen(false)}
      />

      <aside className="agent-sidebar">
        <div className="agent-sidebar__top">
          <div className="agent-workspace">
            <div className="agent-workspace__mark">ED</div>
            <div className="agent-workspace__meta">
              <strong>EvaDance</strong>
              <span>平台 Agent</span>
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
                    <span className="agent-history__status">{statusLabel(item.status)}</span>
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

        <div className="agent-sidebar__foot">
          <SettingsNavLink to="/agent/settings" label="Agent 配置" />
          <span className="agent-sidebar__foot-text">
            {plannerInfo?.mode === 'llm'
              ? `规划器 · ${plannerInfo.model || 'LLM'}`
              : '规划器 · mock_rules'}
          </span>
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
              <div className="agent-hero__logo" aria-hidden>
                ED
              </div>
              <h1 className="agent-hero__title">探索平台能力</h1>
              <span className="agent-hero__badge">
                {plannerInfo?.mode === 'llm' ? 'LLM' : 'Beta'}
              </span>
            </div>
            <div className="agent-landing__composer">{renderComposer('landing')}</div>
          </div>
        ) : (
          <div className="agent-thread">
            <header className="agent-chatbar">
              <div className="agent-chatbar__inner">
                <div className="agent-chatbar__left">
                  <button
                    type="button"
                    className="agent-mobile-toggle"
                    onClick={() => setSidebarOpen(true)}
                  >
                    菜单
                  </button>
                  <nav className="agent-crumb" aria-label="当前位置">
                    <span>平台 Agent</span>
                    <span className="agent-crumb__sep">/</span>
                    <strong>{shortTitle(run.message)}</strong>
                  </nav>
                </div>
                <div className="agent-chatbar__right">
                  <span className="agent-pill agent-pill--react">Agent</span>
                  <span className={`agent-pill agent-pill--${run.status}`}>
                    {statusLabel(run.status)}
                  </span>
                  <span className="agent-chatbar__meta">
                    {run.loop?.iterations ?? 0}/{run.loop?.max_steps ?? 8} 轮 · {doneCount}/
                    {run.plan.steps.length} 步
                  </span>
                  {loading && (
                    <button type="button" className="agent-stop agent-stop--bar" onClick={handleStop}>
                      停止
                    </button>
                  )}
                </div>
              </div>
              {isBusy && busyHint && (
                <div className="agent-busybar" role="status" aria-live="polite">
                  <span className="agent-busybar__spin" aria-hidden />
                  <span className="agent-busybar__text">{busyHint}</span>
                </div>
              )}
            </header>

            <div className="agent-thread__scroll" ref={scrollBoxRef}>
              <div className="agent-thread__scroll-inner">
              {chatTurns.map((turn, i) => {
                const isLatest = i === chatTurns.length - 1 && !pendingUserMsg;
                return turn.role === 'user' ? (
                  <div
                    key={`turn-${i}-u`}
                    className="agent-msg agent-msg--user"
                    ref={isLatest ? latestTurnRef : undefined}
                  >
                    <div className="agent-msg__bubble">
                      <AgentRichText text={turn.content} />
                    </div>
                  </div>
                ) : (
                  <div
                    key={`turn-${i}-a`}
                    className="agent-msg agent-msg--assistant"
                    ref={isLatest ? latestTurnRef : undefined}
                  >
                    <div className="agent-msg__avatar" aria-hidden>
                      A
                    </div>
                    <div className="agent-msg__body">
                      <div className="agent-msg__meta">
                        <span className="agent-msg__name">Agent</span>
                        <span className="agent-msg__model">{run.plan.planner || 'langgraph'}</span>
                      </div>
                      <AgentRichText text={turn.content} className="agent-msg__summary" />
                    </div>
                  </div>
                );
              })}

              {pendingUserMsg && (
                <div className="agent-msg agent-msg--user is-pending" ref={latestTurnRef}>
                  <div className="agent-msg__bubble">{pendingUserMsg}</div>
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
                          {pendingWriteSteps.length} 步将写入飞书。确认后继续；取消则跳过写入。
                        </span>
                      </div>
                      <div className="agent-confirm__actions">
                        <button
                          type="button"
                          className="agent-confirm__ok"
                          onClick={() => handleConfirm()}
                          disabled={loading}
                        >
                          {loading ? '处理中…' : '确认写入'}
                        </button>
                        <button
                          type="button"
                          className="agent-confirm__cancel"
                          onClick={() => handleCancelWrites()}
                          disabled={loading}
                        >
                          取消写入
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
                  <span>请在上方「针对当前问题回复」输入框回答后继续</span>
                  <button
                    type="button"
                    className="agent-dock-hint__btn"
                    onClick={() => {
                      askInputRef.current?.focus({ preventScroll: true });
                      frameLatestDialogue('smooth');
                    }}
                  >
                    去回复
                  </button>
                </div>
              ) : (
                renderComposer('dock')
              )}
            </div>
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
