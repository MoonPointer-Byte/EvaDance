export type DataSourceItem = {
  code: string;
  name?: string;
  dashboard_id?: number | null;
  dashboard_group_id?: number | null;
  dashboard_url?: string;
  fact_table?: string;
  schema_kind?: string;
  enabled?: boolean;
  sync_cron?: string;
  last_sync_at?: string | null;
  last_status?: string | null;
  last_row_count?: number | null;
  last_content_hash?: string | null;
  updated_at?: string | null;
};

export type DataAnalysisMeta = {
  ok: boolean;
  db?: string;
  db_info?: { host?: string; database?: string };
  db_error?: string | null;
  default_source?: string;
  active_source?: string;
  dashboard_url?: string;
  sync_cron?: string;
  last_sync_at?: string | null;
  last_status?: string | null;
  last_row_count?: number | null;
  fact_table?: string;
  enabled?: boolean;
  sources?: DataSourceItem[];
  schedule?: {
    job_id?: string;
    enabled?: boolean;
    cron?: string;
    registered?: boolean;
    next_run_at?: string | null;
    timezone?: string;
  };
  settings?: {
    satori_base_url?: string;
    satori_email?: string;
    satori_password_masked?: string;
    has_satori_password?: boolean;
    satori_session_cookie_masked?: string;
    has_satori_session_cookie?: boolean;
  };
};

export type SyncResult = {
  ok: boolean;
  status?: string;
  summary?: string;
  was_update?: boolean;
  row_count?: number;
  fact_table?: string;
};

export type PreviewItem = {
  business_date?: string | null;
  is_total?: boolean;
  created_at?: string;
  payload: Record<string, unknown>;
  metrics?: Record<string, number | null | undefined>;
};

export type AnalysisSummary = {
  basis?: string;
  days?: number;
  rows?: number;
  schema_kind?: string;
  spend?: number | null;
  revenue_d0?: number | null;
  cash_spend?: number | null;
  bonus_spend?: number | null;
  subsidy_amount?: number | null;
  bonus_spend_ratio?: number | null;
  roi0?: number | null;
  cash_spend_roi0?: number | null;
};

export type PreviewResult = {
  count: number;
  items: PreviewItem[];
  analysis?: AnalysisSummary;
  total_row?: PreviewItem | null;
  fact_table?: string;
  filters?: { start?: string | null; end?: string | null; limit?: number };
};

export type UpdateSourceBody = {
  name?: string;
  dashboard_url?: string;
  sync_cron?: string;
  enabled?: boolean;
};

export type CreateSourceBody = {
  name: string;
  dashboard_url: string;
  sync_cron?: string;
  schema_kind?: 'spend' | 'optimizer';
  enabled?: boolean;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/tools/data-analysis${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    let detail = text || res.statusText;
    try {
      const j = JSON.parse(text) as { detail?: string };
      if (j.detail) detail = j.detail;
    } catch {
      /* keep raw */
    }
    throw new Error(detail);
  }
  return res.json();
}

export const dataAnalysisApi = {
  meta: (sourceCode?: string) => {
    const q = sourceCode ? `?source_code=${encodeURIComponent(sourceCode)}` : '';
    return request<DataAnalysisMeta>(`/meta${q}`);
  },
  sources: () => request<{ ok: boolean; items: DataSourceItem[] }>('/sources'),
  createSource: (body: CreateSourceBody) =>
    request<{ ok: boolean; item: DataSourceItem; summary?: string }>('/sources', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateSource: (code: string, body: UpdateSourceBody) =>
    request<{ ok: boolean; item: DataSourceItem; summary?: string }>(
      `/sources/${encodeURIComponent(code)}`,
      { method: 'PATCH', body: JSON.stringify(body) },
    ),
  updateSettings: (body: {
    satori_base_url?: string;
    satori_email?: string;
    satori_password?: string;
    satori_session_cookie?: string;
  }) =>
    request<{ ok: boolean }>('/settings', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  getSettings: () =>
    request<{
      ok: boolean;
      satori_base_url?: string;
      satori_email?: string;
      satori_password_masked?: string;
      satori_session_cookie_masked?: string;
      has_satori_password?: boolean;
      has_satori_session_cookie?: boolean;
    }>('/settings'),
  importChromeSession: () =>
    request<{
      ok: boolean;
      message?: string;
      satori_session_cookie_masked?: string;
      has_satori_session_cookie?: boolean;
    }>('/settings/import-chrome-session', { method: 'POST', body: '{}' }),
  sync: (body?: {
    source_code?: string;
    force?: boolean;
    start_date?: string;
    end_date?: string;
  }) => request<SyncResult>('/sync', { method: 'POST', body: JSON.stringify(body || {}) }),
  preview: (opts?: {
    source_code?: string;
    limit?: number;
    start_date?: string;
    end_date?: string;
  }) => {
    const q = new URLSearchParams();
    q.set('limit', String(opts?.limit ?? 100));
    if (opts?.source_code) q.set('source_code', opts.source_code);
    if (opts?.start_date) q.set('start_date', opts.start_date);
    if (opts?.end_date) q.set('end_date', opts.end_date);
    return request<PreviewResult>(`/preview?${q.toString()}`);
  },
  runs: (sourceCode?: string) => {
    const q = sourceCode ? `?source_code=${encodeURIComponent(sourceCode)}` : '';
    return request<{ items: Array<Record<string, unknown>> }>(`/runs${q}`);
  },
};
