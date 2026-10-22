export type XmpCreativeItem = {
  id?: number | string;
  local_id?: number | string;
  name?: string;
  video_url?: string;
  file_url?: string;
  cover_url?: string;
  /** remote_url=视频链接地址；local_file=本地视频文件；empty=无地址 */
  media_ref_kind?: string;
  media_ref_label?: string;
  folder_name?: string;
  folder_id?: number | string;
  department?: string;
  designer?: string;
  customer?: string;
  tags?: string;
  duration?: number;
  size?: string;
  format?: string;
  md5?: string;
  created_time?: string;
  updated_time?: string;
  material_type?: string | number;
};

export type XmpCreativeSettings = {
  ok?: boolean;
  client_id?: string;
  client_secret_masked?: string;
  has_client_secret?: boolean;
  api_ready?: boolean;
  api_base?: string;
  folder_type?: number;
  use_system_proxy?: boolean;
  schedule_enabled?: boolean;
  schedule_cron?: string;
  schedule_lookback_days?: number;
  schedule?: {
    job_id?: string;
    enabled?: boolean;
    cron?: string;
    lookback_days?: number;
    registered?: boolean;
    next_run_at?: string | null;
    timezone?: string;
  };
  updated_at?: string | null;
  help_url?: string;
  token_hint?: string;
};

export type XmpCreativeJob = {
  job_id?: string;
  status?: string;
  item_count?: number;
  artifact_path?: string;
  error_summary?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
  items?: XmpCreativeItem[];
};

export type XmpFolder = {
  folder_id?: number | string;
  folder_name?: string;
  parent_folder_id?: number | string;
  parent_folder_name?: string;
  folder_type?: number;
  source?: string;
};

export type XmpCrawlResult = {
  ok: boolean;
  job_id?: string;
  count?: number;
  mode?: string;
  status?: string;
  message?: string;
  folder_ids?: number[];
  items?: XmpCreativeItem[];
  artifact_json?: string;
  artifact_csv?: string;
};

async function req<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`/api/tools/xmp-creative${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(options?.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data as { detail?: string }).detail || `请求失败 (${res.status})`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data as T;
}

export const xmpCreativeApi = {
  catalogItems: (params: {
    start_date: string; end_date: string; folder_id?: number; query?: string;
    page?: number; page_size?: number;
  }) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== '') q.set(key, String(value));
    });
    return req<{ ok: boolean; items: XmpCreativeItem[]; total: number; page: number; pages: number }>(
      `/catalog/items?${q.toString()}`);
  },
  catalogFolders: (query = '') => req<{
    ok: boolean; items: Array<{ folder_id: number | string; folder_name: string; material_count?: number }>;
    count: number; truncated?: boolean;
  }>(`/catalog/folders?query=${encodeURIComponent(query)}`),
  catalogStats: () => req<{ ok: boolean; total: number; last_snapshot_at?: string }>('/catalog/stats'),

  meta: () => req<XmpCreativeSettings & { jobs?: XmpCreativeJob[] }>('/meta'),
  getSettings: () => req<XmpCreativeSettings>('/settings'),
  updateSettings: (body: {
    client_id?: string;
    client_secret?: string;
    api_base?: string;
    folder_type?: number;
    use_system_proxy?: boolean;
    schedule_enabled?: boolean;
    schedule_cron?: string;
    schedule_lookback_days?: number;
  }) =>
    req<XmpCreativeSettings>('/settings', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  testConnection: () =>
    req<{ ok: boolean; message?: string; folder_total?: number; matched_haiwai?: number }>(
      '/settings/test',
      { method: 'POST', body: '{}' },
    ),
  searchFolders: (body: {
    query?: string;
    folder_type?: number;
    parent_folder_id?: number;
    include_api?: boolean;
  }) => {
    const q = new URLSearchParams();
    if (body.query) q.set('query', body.query);
    if (body.folder_type != null) q.set('folder_type', String(body.folder_type));
    if (body.parent_folder_id != null) q.set('parent_folder_id', String(body.parent_folder_id));
    if (body.include_api) q.set('include_api', '1');
    const qs = q.toString();
    return req<{
      ok: boolean;
      count?: number;
      items?: XmpFolder[];
      hint?: string;
      api_error?: string | null;
      local_count?: number;
    }>(`/folders${qs ? `?${qs}` : ''}`);
  },
  crawl: (body: {
    start_date?: string;
    end_date?: string;
    folder_type?: number;
    folder_ids?: number[];
  }) =>
    req<XmpCrawlResult>('/crawl', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  jobs: (limit = 30) => req<{ ok: boolean; items: XmpCreativeJob[] }>(`/jobs?limit=${limit}`),
  job: (jobId: string) => req<XmpCreativeJob>(`/jobs/${encodeURIComponent(jobId)}`),
};
