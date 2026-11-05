const BASE = '/api/tools/video-review';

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

export type VideoReviewJob = {
  job_id?: string;
  status?: string;
  mode?: string;
  lang?: string;
  input_summary?: string | null;
  video_count?: number;
  artifact_dir?: string;
  report_paths?: string[];
  error_summary?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
  logs?: string[];
  active?: boolean;
};

export type VideoReviewMeta = {
  supports_durable_batch_queue?: boolean;
  can_edit_shared?: boolean;
  configuration_scope?: string;
  missing_config?: string[];
  ok: boolean;
  jobs?: VideoReviewJob[];
  active_job_id?: string | null;
  active_job_ids?: string[];
  running_count?: number;
  max_concurrent?: number;
  api_base_url?: string;
  api_key_masked?: string;
  has_api_key?: boolean;
  model_name?: string;
  model_locked?: boolean;
  ffmpeg_dir?: string;
  ffmpeg_resolved?: string;
  default_lang?: string;
  default_mode?: string;
  default_blooper?: boolean;
  default_cncheck?: boolean;
  default_stylecheck?: boolean;
  default_contcheck?: boolean;
  default_violcheck?: boolean;
  default_viol_region?: string;
  supported_viol_regions?: string[];
  ffmpeg_available?: boolean;
  engine_ready?: boolean;
  project_root?: string;
  artifact_root?: string;
};

export type StartBody = {
  inputs: string[];
  urls?: string[];
  mode: string;
  lang?: string;
  blooper?: boolean;
  cncheck?: boolean;
  stylecheck?: boolean;
  contcheck?: boolean;
  violcheck?: boolean;
  viol_region?: string;
  save_to_selected_folder?: boolean;
};

export type UploadResult = {
  ok: boolean;
  batch_id: string;
  batch_dir: string;
  count: number;
  files: { name: string; relpath: string; path: string; size: number }[];
  skipped?: string[];
  max_upload_mb?: number;
};

export type ReportPreview = {
  ok: boolean;
  job_id?: string;
  report_idx?: number;
  filename?: string;
  sheet_names?: string[];
  sheet_index?: number;
  sheet_name?: string;
  headers?: string[];
  rows?: unknown[][];
  row_count?: number;
  truncated?: boolean;
  report_count?: number;
};

export type VideoReviewBatch = {
  batch_id: string;
  status: 'queued' | 'success' | 'partial' | 'attention';
  is_retry?: boolean;
  total_items: number;
  total_parts: number;
  completed_items?: number | null;
  failed_items?: number | null;
  parts: Record<string, number>;
  created_at: string;
  finished_at: string | null;
  jobs: {job_id: string | null; status: string; error?: string | null}[];
};

export const videoReviewApi = {
  meta: () => request<VideoReviewMeta>('/meta'),
  batches: () => request<{ok:boolean;items:VideoReviewBatch[]}>('/batches?limit=20'),
  getSettings: () => request<VideoReviewMeta>('/settings'),
  listModels: (body?: { api_base_url?: string; api_key?: string }) =>
    request<{ ok: boolean; items: string[]; count?: number; current?: string; base_url?: string }>(
      '/settings/models',
      { method: 'POST', body: JSON.stringify(body || {}) },
    ),
  updateSettings: (body: {
    api_base_url?: string;
    api_key?: string;
    model_name?: string;
    ffmpeg_dir?: string;
    default_lang?: string;
    default_mode?: string;
    default_blooper?: boolean;
    default_cncheck?: boolean;
    default_stylecheck?: boolean;
    default_contcheck?: boolean;
    default_violcheck?: boolean;
    default_viol_region?: string;
  }) =>
    request<VideoReviewMeta>('/settings', { method: 'PATCH', body: JSON.stringify(body) }),
  scan: (inputs: string[]) =>
    request<{ ok: boolean; count: number; valid: string[]; invalid: string[] }>('/scan', {
      method: 'POST',
      body: JSON.stringify({ inputs }),
    }),
  upload: async (fileList: File[]) => {
    const fd = new FormData();
    for (const f of fileList) {
      const rel =
        'webkitRelativePath' in f && typeof f.webkitRelativePath === 'string' && f.webkitRelativePath
          ? f.webkitRelativePath
          : f.name;
      fd.append('files', f, f.name);
      fd.append('relpaths', rel);
    }
    const res = await fetch(`${BASE}/upload`, { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (data as { detail?: unknown }).detail;
      let msg = `上传失败 HTTP ${res.status}`;
      if (typeof detail === 'string') msg = detail;
      else if (Array.isArray(detail)) {
        msg = detail
          .map((d) => (typeof d === 'object' && d && 'msg' in d ? String((d as { msg: string }).msg) : String(d)))
          .join('; ');
      }
      throw new Error(msg);
    }
    return data as UploadResult;
  },
  pick: () =>
    request<{ ok: boolean; cancelled?: boolean; paths: string[] }>('/pick', {
      method: 'POST',
      body: '{}',
    }),
  start: (body: StartBody) =>
    request<{ ok: boolean; job_id?: string; status?: string; video_count?: number; message?: string }>(
      '/start',
      { method: 'POST', body: JSON.stringify(body) },
    ),
  stop: (jobId?: string) =>
    request<{ ok: boolean; stopped?: string[]; job_id?: string | null }>('/stop', {
      method: 'POST',
      body: JSON.stringify(jobId ? { job_id: jobId } : {}),
    }),
  jobs: (limit = 30) => request<{ ok: boolean; items: VideoReviewJob[] }>(`/jobs?limit=${limit}`),
  getJob: (jobId: string) => request<VideoReviewJob>(`/jobs/${encodeURIComponent(jobId)}`),
  previewReport: (jobId: string, opts?: { idx?: number; sheet?: number; limit?: number }) => {
    const q = new URLSearchParams();
    q.set('idx', String(opts?.idx ?? 0));
    q.set('sheet', String(opts?.sheet ?? 0));
    q.set('limit', String(opts?.limit ?? 300));
    return request<ReportPreview>(`/jobs/${encodeURIComponent(jobId)}/report/preview?${q}`);
  },
  reportUrl: (jobId: string, idx = 0) =>
    `${BASE}/jobs/${encodeURIComponent(jobId)}/report?idx=${idx}`,
};
