const BASE = '/api/tools/video-edit';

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

export type VideoEditAsset = {
  asset_id: string;
  project_id?: string;
  kind?: string;
  filename?: string;
  path?: string;
  duration_sec?: number;
  size_bytes?: number;
  width?: number | null;
  height?: number | null;
  fps?: number | null;
  suggest_width?: number | null;
  suggest_height?: number | null;
  stock?: boolean;
};

export type VideoClip = {
  asset_id: string;
  in: number;
  out: number;
  /** 本段开头过渡；首段淡入，其后与上一段 xfade（若上一段无 outro） */
  transition?: string;
  transition_dur?: number;
  /** 本段结尾过渡；非末段接到下一段，末段淡出到黑/白 */
  outro?: string;
  outro_dur?: number;
};
export type AudioClip = {
  asset_id: string;
  in: number;
  out: number;
  volume?: number;
  /** 短于成片时循环铺满，默认 true */
  loop?: boolean;
};
export type TextItem = { text: string; start: number; end: number; x?: number; y?: number };

export type VideoEditProject = {
  ok?: boolean;
  project_id: string;
  title?: string;
  status?: string;
  fps?: number;
  width?: number;
  height?: number;
  video_track?: VideoClip[];
  audio_track?: AudioClip[];
  text_track?: TextItem[];
  assets?: VideoEditAsset[];
  clip_count?: number;
  created_at?: string | null;
  updated_at?: string | null;
};

export type VideoEditJob = {
  job_id?: string;
  project_id?: string;
  project_title?: string;
  status?: string;
  export_path?: string;
  export_name?: string;
  duration_sec?: number | null;
  width?: number | null;
  height?: number | null;
  error_summary?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
  logs?: string[];
  active?: boolean;
};

export type VideoEditMeta = {
  ok: boolean;
  ffmpeg_available?: boolean;
  running_count?: number;
  max_concurrent?: number;
  transitions?: string[];
  stock_bgm?: Array<{
    asset_id: string;
    title?: string;
    mood?: string;
    filename?: string;
    duration_sec?: number;
    stock?: boolean;
  }>;
  projects?: {
    project_id: string;
    title?: string;
    status?: string;
    clip_count?: number;
    created_at?: string | null;
    updated_at?: string | null;
  }[];
  jobs?: VideoEditJob[];
};

export type DramaSourceProject = {
  project_id: number;
  project_name: string;
  drama_name: string;
  resources: Array<{ resource_id: string; filename: string; kind: string; episode?: number; size_bytes: number }>;
};

export const videoEditApi = {
  meta: () => request<VideoEditMeta>('/meta'),
  stockBgm: () =>
    request<{ ok: boolean; items: NonNullable<VideoEditMeta['stock_bgm']> }>('/stock-bgm'),
  transitions: () =>
    request<{ ok: boolean; items: string[]; note?: string }>('/transitions'),
  listProjects: (limit = 30) => request<{ ok: boolean; items: VideoEditProject[] }>(`/projects?limit=${limit}`),
  createProject: (body?: { title?: string; width?: number; height?: number; fps?: number }) =>
    request<VideoEditProject>('/projects', { method: 'POST', body: JSON.stringify(body || {}) }),
  getProject: (projectId: string) =>
    request<VideoEditProject>(`/projects/${encodeURIComponent(projectId)}`),
  deleteProject: (projectId: string) =>
    request<{ ok: boolean; project_id: string; deleted_assets?: number }>(
      `/projects/${encodeURIComponent(projectId)}`,
      { method: 'DELETE' },
    ),
  updateProject: (
    projectId: string,
    body: {
      title?: string;
      fps?: number;
      width?: number;
      height?: number;
      video_track?: VideoClip[];
      audio_track?: AudioClip[];
      text_track?: TextItem[];
    },
  ) =>
    request<VideoEditProject>(`/projects/${encodeURIComponent(projectId)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  setTimeline: (
    projectId: string,
    body: {
      video_track?: VideoClip[];
      audio_track?: AudioClip[];
      text_track?: TextItem[];
      fps?: number;
      width?: number;
      height?: number;
    },
  ) =>
    request<VideoEditProject>(`/projects/${encodeURIComponent(projectId)}/timeline`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  upload: async (file: File, opts?: { projectId?: string; kind?: string }) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    if (opts?.projectId) fd.append('project_id', opts.projectId);
    if (opts?.kind) fd.append('kind', opts.kind);
    const res = await fetch(`${BASE}/upload`, { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (data as { detail?: unknown }).detail;
      throw new Error(typeof detail === 'string' ? detail : `上传失败 HTTP ${res.status}`);
    }
    return data as VideoEditAsset & { ok: boolean };
  },
  dramaProjects: () => request<{ ok: boolean; items: DramaSourceProject[] }>('/drama-projects'),
  openDramaProject: (dramaProjectId: number, body: { title: string; width: number; height: number }) =>
    request<VideoEditProject>(`/drama-projects/${dramaProjectId}/open`, { method: 'POST', body: JSON.stringify(body) }),
  importDramaResources: (projectId: string, dramaProjectId: number, filenames: string[]) =>
    request<{ ok: boolean; items: VideoEditAsset[]; project: VideoEditProject }>(
      `/projects/${encodeURIComponent(projectId)}/import-drama-resources`,
      { method: 'POST', body: JSON.stringify({ drama_project_id: dramaProjectId, filenames }) },
    ),
  dramaResourceUrl: (projectId: number, filename: string) =>
    `/api/tools/drama-workbench/projects/${projectId}/resources/${encodeURIComponent(filename)}`,
  render: (projectId: string) =>
    request<{ ok: boolean; job_id?: string; status?: string; message?: string }>('/render', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId }),
    }),
  stop: (jobId?: string) =>
    request<{ ok: boolean }>('/stop', { method: 'POST', body: JSON.stringify(jobId ? { job_id: jobId } : {}) }),
  jobs: (limit = 30) => request<{ ok: boolean; items: VideoEditJob[] }>(`/jobs?limit=${limit}`),
  getJob: (jobId: string) => request<VideoEditJob>(`/jobs/${encodeURIComponent(jobId)}`),
  downloadUrl: (jobId: string) => `${BASE}/jobs/${encodeURIComponent(jobId)}/download`,
  /** 成片在线预览（inline 流） */
  exportUrl: (jobId: string) => `${BASE}/jobs/${encodeURIComponent(jobId)}/file`,
  assetUrl: (assetId: string) => `${BASE}/assets/${encodeURIComponent(assetId)}/file`,
  /** 时间线胶片 / 素材封面抽帧 */
  frameUrl: (assetId: string, t = 0, w = 160) =>
    `${BASE}/assets/${encodeURIComponent(assetId)}/frame?t=${encodeURIComponent(String(t))}&w=${w}`,
  deleteAsset: (assetId: string, projectId?: string) =>
    request<{ ok: boolean; asset_id: string }>(
      `/assets/${encodeURIComponent(assetId)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`,
      { method: 'DELETE' },
    ),
};
