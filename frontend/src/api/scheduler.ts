export type SchedulerJob = {
  id?: number;
  code: string;
  name?: string;
  pipeline_kind?: string;
  cron_expr?: string;
  enabled?: boolean;
  args?: Record<string, unknown>;
  last_run_at?: string | null;
  last_status?: string | null;
  last_summary?: string | null;
};

export type PlatformJob = {
  job_id: string;
  name?: string;
  next_run_at?: string | null;
  trigger?: string;
};

export type SchedulerMeta = {
  ok: boolean;
  timezone?: string;
  pipelines?: { kind: string; label: string }[];
  jobs?: SchedulerJob[];
  platform_jobs?: PlatformJob[];
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/automation/scheduler${path}`, {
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

export const schedulerApi = {
  meta: () => request<SchedulerMeta>('/meta'),
  getSettings: () => request<{ ok: boolean; timezone?: string }>('/settings'),
  updateSettings: (body: { timezone?: string }) =>
    request<{ ok: boolean; timezone?: string }>('/settings', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  upsertJob: (body: {
    code: string;
    name?: string;
    pipeline_kind?: string;
    cron_expr?: string;
    enabled?: boolean;
    args?: Record<string, unknown>;
  }) =>
    request<{ ok: boolean; item: SchedulerJob; summary?: string }>('/jobs', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  deleteJob: (code: string) =>
    request<{ ok: boolean; summary?: string }>(`/jobs/${encodeURIComponent(code)}`, {
      method: 'DELETE',
    }),
  runNow: (code: string) =>
    request<{ ok: boolean; status?: string; summary?: string }>(
      `/jobs/${encodeURIComponent(code)}/run`,
      { method: 'POST' },
    ),
};
