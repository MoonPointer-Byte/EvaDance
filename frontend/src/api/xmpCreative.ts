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
  can_edit_shared?: boolean;
  configuration_scope?: string;
  missing_config?: string[];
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
  schedule_execution?: 'administrator_instance';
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
  deduplicated?: boolean;
  central_sync?: boolean;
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

export type XmpCatalogItem = {
  material_key: string;
  local_id: string;
  material_id: string;
  name: string;
  designer: string;
  tags: string;
  folder_id: number | null;
  folder_name: string;
  video_url: string;
  created_time: string;
  snapshot_at?: string;
  updated_time: string | null;
};

export type XmpCatalogFolder = {
  folder_id: number;
  folder_name: string;
  material_count: number;
};

type XmpCatalogCriteria = {
  start_date: string; end_date: string; folder_id?: number; folder_query?: string;
  designer?: string; tag?: string; query?: string; page?: number; page_size?: number;
};

function catalogQuery(criteria: XmpCatalogCriteria): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(criteria)) {
    if (value !== undefined && value !== '') search.set(key, String(value));
  }
  return search.toString();
}

export const xmpCreativeApi = {
  catalogStats: () => req<{ ok: boolean; total: number; last_snapshot_at: string }>('/catalog/stats'),
  catalogCheckLive: (local_ids: string[]) => req<{
    ok: boolean;
    checked: number;
    items: { local_id: string; status: 'active' | 'missing_or_forbidden' | 'unavailable' | 'incomplete' }[];
  }>('/catalog/check-live', { method: 'POST', body: JSON.stringify({ local_ids }) }),
  catalogFolders: (query = '') => req<{ok: boolean; items: XmpCatalogFolder[]}>(
    '/catalog/folders?query=' + encodeURIComponent(query)),
  catalogItems: (criteria: XmpCatalogCriteria) => req<{
    ok: boolean; total: number; items: XmpCatalogItem[]; page: number; pages: number;
  }>('/catalog/items?' + catalogQuery(criteria)),
  // Download and return the EXACT SAME CSV bytes for optional extension transfer.
  catalogExport: async (criteria: XmpCatalogCriteria): Promise<string> => {
    const response = await fetch('/api/tools/xmp-creative/catalog/export.csv?' + catalogQuery(criteria),
      { credentials: 'include' });
    if (!response.ok) {
      let reason = '';
      try {
        const body = await response.json();
        reason = typeof body?.detail === 'string' ? body.detail : '';
      } catch { /* HTTP response may be empty or not JSON */ }
      throw new Error(reason || ('CSV导出失败（HTTP ' + response.status + '）'));
    }
    const blob = await response.blob();
    const csv = await blob.text();
    const url = URL.createObjectURL(blob);
    try {
      const a = document.createElement('a');
      a.href = url;
      a.download = 'XMP公司素材-' + criteria.start_date + '-' + criteria.end_date + '.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
    } finally { setTimeout(() => URL.revokeObjectURL(url), 2000); }
    return csv;
  },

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
