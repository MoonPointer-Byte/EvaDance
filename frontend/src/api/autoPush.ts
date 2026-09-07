export type AutoPushSource = {
  code: string;
  name?: string;
  fact_table?: string;
  dashboard_id?: number | null;
  dashboard_url?: string;
  sync_cron?: string;
  enabled?: boolean;
  last_row_count?: number | null;
  last_status?: string | null;
  last_sync_at?: string | null;
};

export type AutoPushMeta = {
  ok: boolean;
  default_rule?: string;
  name?: string;
  enabled?: boolean;
  push_cron?: string;
  recipients?: string[];
  source_code?: string;
  top_n?: number;
  filter_start_date?: string | null;
  filter_end_date?: string | null;
  template_code?: string;
  receive_id_type?: string;
  last_push_at?: string | null;
  last_status?: string | null;
  sources?: AutoPushSource[];
  feishu_app_id?: string;
  feishu_app_secret_masked?: string;
  has_feishu_secret?: boolean;
  schedule?: {
    job_id?: string;
    enabled?: boolean;
    cron?: string;
    registered?: boolean;
    next_run_at?: string | null;
    timezone?: string;
  };
};

export type AutoPushRun = {
  id?: number;
  rule_id?: number;
  started_at?: string;
  finished_at?: string | null;
  status?: string;
  recipient_count?: number | null;
  message_preview?: string | null;
  error_summary?: string | null;
  detail?: Record<string, unknown> | null;
};

export type PushOpts = {
  source_code?: string;
  start_date?: string;
  end_date?: string;
  top_n?: number;
  recipients?: string[];
  receive_id_type?: string;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/automation/auto-push${path}`, {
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
      /* keep */
    }
    throw new Error(detail);
  }
  return res.json();
}

export const autoPushApi = {
  meta: () => request<AutoPushMeta>('/meta'),
  preview: (opts?: PushOpts) =>
    request<{
      message: string;
      recipients: string[];
      row_count: number;
      source_code?: string;
      filters?: { start?: string | null; end?: string | null; top_n?: number; push_all?: boolean };
    }>('/preview', {
      method: 'POST',
      body: JSON.stringify(opts || {}),
    }),
  run: (dry_run = false, opts?: PushOpts) =>
    request<{ ok: boolean; summary?: string; status?: string; message?: string; row_count?: number }>(
      '/run',
      {
        method: 'POST',
        body: JSON.stringify({ dry_run, ...(opts || {}) }),
      },
    ),
  updateRule: (
    code: string,
    body: {
      recipients?: string[];
      enabled?: boolean;
      push_cron?: string;
      top_n?: number;
      receive_id_type?: string;
      source_code?: string;
      filter_start_date?: string | null;
      filter_end_date?: string | null;
      clear_date_filter?: boolean;
      feishu_app_id?: string;
      feishu_app_secret?: string;
    },
  ) =>
    request<{ ok: boolean }>(`/rules/${encodeURIComponent(code)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  getSettings: () =>
    request<{
      ok: boolean;
      feishu_app_id?: string;
      feishu_app_secret_masked?: string;
      has_feishu_secret?: boolean;
      default_receive_id_type?: string;
      default_recipients?: string[];
    }>('/settings'),
  updateSettings: (body: {
    feishu_app_id?: string;
    feishu_app_secret?: string;
    default_receive_id_type?: string;
    default_recipients?: string[];
  }) =>
    request<{ ok: boolean; default_recipients?: string[] }>('/settings', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  runs: (limit = 20) => request<{ items: AutoPushRun[] }>(`/runs?limit=${limit}`),
};
