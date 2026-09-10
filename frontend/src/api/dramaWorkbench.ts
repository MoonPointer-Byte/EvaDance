const BASE = '/api/tools/drama-workbench';

async function json<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    credentials: 'include',
    headers: options?.body instanceof FormData ? options.headers : { 'Content-Type': 'application/json', ...options?.headers },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `请求失败 (${res.status})`);
  return data as T;
}

export type DramaProject = {
  id: number; drama_id: string; drama_name: string; asset_code: string; project_name: string;
  creator_name: string; created_at: string; status: string; progress: number; episode_count: number;
  subtitle_status: string; uploads?: UploadItem[]; latest_job?: EditJob | null;
};
export type UploadItem = { id: number; kind: string; original_name: string; file_size: number; item_count: number; status: string; created_at: string };
export type Rule = { intensity: number; hook_keywords: string; breakpoint_keywords: string };
export type RuleLibrary = { id: number; slot_no: number; name: string; enabled: number; rules: Rule[] };
export type EditJob = { id: number; status: string; progress: number; message: string; material_size: string; material_count: number };
export type Output = { id: number; project_id: number; project_name: string; drama_name: string; filename: string; file_size: number; duration_seconds?: number; review_status: string; created_at: string };

export const dramaWorkbenchApi = {
  projects: (keyword = '') => json<{ items: DramaProject[] }>(`/projects?keyword=${encodeURIComponent(keyword)}`),
  createProject: (body: { drama_id: string; drama_name: string; asset_code: string }) =>
    json<{ project: DramaProject }>('/projects', { method: 'POST', body: JSON.stringify(body) }),
  project: (id: number) => json<{ project: DramaProject }>(`/projects/${id}`),
  upload: (id: number, kind: 'episodes' | 'subtitles', file: File) => {
    const body = new FormData(); body.append('kind', kind); body.append('file', file);
    return json<{ project: DramaProject }>(`/projects/${id}/upload`, { method: 'POST', body });
  },
  generateSubtitles: (id: number) => json<{ project: DramaProject }>(`/projects/${id}/generate-subtitles`, { method: 'POST' }),
  libraries: () => json<{ items: RuleLibrary[]; priority: number[] }>('/rule-libraries'),
  saveLibrary: (library: RuleLibrary) => json<{ library: RuleLibrary }>(`/rule-libraries/${library.id}`, {
    method: 'PUT', body: JSON.stringify({ name: library.name, rules: library.rules }),
  }),
  createJob: (body: { project_id: number; rule_library_id: number; material_size: string; material_count: number }) =>
    json<{ job: EditJob }>('/edit-jobs', { method: 'POST', body: JSON.stringify(body) }),
  outputs: (projectId?: number) => json<{ items: Output[] }>(`/outputs${projectId ? `?project_id=${projectId}` : ''}`),
};
