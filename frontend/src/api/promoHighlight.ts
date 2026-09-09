const BASE = '/api/automation/promo-highlight';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data as { detail?: unknown }).detail;
    let msg = `请求失败 HTTP ${res.status}`;
    if (typeof detail === 'string') msg = detail;
    else if (Array.isArray(detail)) {
      msg = detail
        .map((d) => (typeof d === 'object' && d && 'msg' in d ? String((d as { msg: string }).msg) : String(d)))
        .join('; ');
    }
    throw new Error(msg);
  }
  return data as T;
}

export type PromoHighlight = {
  start: number;
  end: number;
  score?: number;
  reason?: string;
  caption?: string;
  vision_score?: number;
  vision_reason?: string;
  role?: string;
};

export type PromoJob = {
  ok?: boolean;
  job_id: string;
  title?: string;
  status?: string;
  source_name?: string;
  duration_sec?: number;
  target_duration?: number;
  soft_budget?: number;
  width?: number;
  height?: number;
  title_text?: string;
  highlights?: PromoHighlight[];
  analysis?: {
    method?: string;
    methods?: string[];
    events?: { volume?: number; scene?: number; semantic?: number };
    asr?: {
      ok?: boolean;
      provider?: string;
      error?: string;
      hit_count?: number;
      segment_count?: number;
      hits?: { start: number; end: number; text: string; keywords?: string[] }[];
    };
    scene_cuts?: number[];
    vision?: {
      ok?: boolean;
      model?: string;
      scored?: number;
      error?: string;
    };
    readthrough?: {
      ok?: boolean;
      model?: string;
      sample_count?: number;
      scored?: number;
      planner?: string;
      goal?: string;
      error?: string;
      fallback?: string;
    };
  };
  method?: string;
  quality?: string;
  pipeline?: string;
  route?: string;
  user_brief?: string;
  use_vision?: boolean;
  use_readthrough?: boolean;
  bgm_name?: string;
  bgm_volume?: number;
  project_id?: string;
  asset_id?: string;
  export_job_id?: string;
  export_path?: string;
  error_summary?: string;
  created_at?: string | null;
  updated_at?: string | null;
  plan_meta?: { goal?: string; packed_duration?: number; soft_budget?: number };
};

export type PromoMeta = {
  ok: boolean;
  ffmpeg_available?: boolean;
  asr_available?: boolean;
  asr_provider?: string | null;
  vision_available?: boolean;
  vision_model?: string | null;
  vision_error?: string | null;
  agent_llm_ready?: boolean;
  quality_presets?: Record<string, { use_asr?: boolean; use_scene?: boolean; use_vision?: boolean }>;
  pipelines?: string[];
  defaults?: {
    target_duration?: number;
    width?: number;
    height?: number;
    confirm_required?: boolean;
    quality?: string;
    pipeline?: string;
    use_asr?: boolean;
    use_scene?: boolean;
    use_vision?: boolean;
    bgm_volume?: number;
  };
  jobs?: PromoJob[];
};

export type CreateJobOpts = {
  title?: string;
  target_duration?: number;
  width?: number;
  height?: number;
  title_text?: string;
  auto_confirm?: boolean;
  route?: 'rules' | 'plan_file' | 'ai';
  quality?: 'fast' | 'standard' | 'premium' | 'readthrough';
  pipeline?: 'rules' | 'agent' | 'hybrid' | 'plan_file';
  user_brief?: string;
  bgm?: File | null;
  bgm_volume?: number;
};

export const promoHighlightApi = {
  meta: () => request<PromoMeta>('/meta'),
  listJobs: (limit = 30) => request<{ ok: boolean; items: PromoJob[] }>(`/jobs?limit=${limit}`),
  getJob: (jobId: string) => request<PromoJob>(`/jobs/${encodeURIComponent(jobId)}`),
  createJob: async (file: File, opts?: CreateJobOpts) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    if (opts?.title) fd.append('title', opts.title);
    if (opts?.target_duration != null) fd.append('target_duration', String(opts.target_duration));
    if (opts?.width != null) fd.append('width', String(opts.width));
    if (opts?.height != null) fd.append('height', String(opts.height));
    if (opts?.title_text) fd.append('title_text', opts.title_text);
    if (opts?.auto_confirm) fd.append('auto_confirm', 'true');
    fd.append('route', opts?.route || 'rules');
    fd.append('quality', opts?.quality || 'standard');
    fd.append('pipeline', opts?.pipeline || 'rules');
    if (opts?.user_brief) fd.append('user_brief', opts.user_brief);
    if (opts?.bgm_volume != null) fd.append('bgm_volume', String(opts.bgm_volume));
    if (opts?.bgm) fd.append('bgm', opts.bgm, opts.bgm.name);
    const res = await fetch(`${BASE}/jobs`, { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (data as { detail?: unknown }).detail;
      throw new Error(typeof detail === 'string' ? detail : `上传失败 HTTP ${res.status}`);
    }
    return data as PromoJob;
  },
  uploadBgm: async (jobId: string, file: File, volume = 0.35) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    fd.append('volume', String(volume));
    const res = await fetch(`${BASE}/jobs/${encodeURIComponent(jobId)}/bgm`, { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (data as { detail?: unknown }).detail;
      throw new Error(typeof detail === 'string' ? detail : `BGM 上传失败 HTTP ${res.status}`);
    }
    return data as PromoJob;
  },
  getBrief: (jobId: string) => request<Record<string, unknown>>(`/jobs/${encodeURIComponent(jobId)}/brief`),
  suggestAgentPlan: (jobId: string) =>
    request<PromoJob>(`/jobs/${encodeURIComponent(jobId)}/agent-plan`, { method: 'POST', body: '{}' }),
  applyPlan: (jobId: string, plan: Record<string, unknown>) =>
    request<PromoJob>(`/jobs/${encodeURIComponent(jobId)}/plan`, {
      method: 'POST',
      body: JSON.stringify({ plan }),
    }),
  uploadPlanFile: async (jobId: string, file: File) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    const res = await fetch(`${BASE}/jobs/${encodeURIComponent(jobId)}/plan-file`, { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (data as { detail?: unknown }).detail;
      throw new Error(typeof detail === 'string' ? detail : `规则文件上传失败 HTTP ${res.status}`);
    }
    return data as PromoJob;
  },
  updateHighlights: (jobId: string, highlights: PromoHighlight[]) =>
    request<PromoJob>(`/jobs/${encodeURIComponent(jobId)}/highlights`, {
      method: 'PUT',
      body: JSON.stringify({ highlights }),
    }),
  confirm: (jobId: string, highlights?: PromoHighlight[]) =>
    request<PromoJob>(`/jobs/${encodeURIComponent(jobId)}/confirm`, {
      method: 'POST',
      body: JSON.stringify(highlights ? { highlights } : {}),
    }),
  reanalyze: (jobId: string, opts?: { use_asr?: boolean; use_scene?: boolean; use_vision?: boolean }) =>
    request<PromoJob>(`/jobs/${encodeURIComponent(jobId)}/reanalyze`, {
      method: 'POST',
      body: JSON.stringify(opts || {}),
    }),
  deleteJob: (jobId: string) =>
    request<{ ok: boolean; job_id: string }>(`/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE' }),
  exportUrl: (jobId: string, bust?: string | number) =>
    `${BASE}/jobs/${encodeURIComponent(jobId)}/file${bust != null ? `?t=${encodeURIComponent(String(bust))}` : ''}`,
};
