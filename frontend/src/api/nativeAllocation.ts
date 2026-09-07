export interface NativeAllocationMeta {
  mode: 'dry-run';
  write_enabled: boolean;
  snapshot_date: string;
  source: string;
  groups: Record<string, string[]>;
  connections: { satori: boolean; dashboard: boolean; feishu: boolean };
  rules: { proportional: string; equal: string; optimizer: string };
  settings?: Record<string, unknown>;
}

export interface NativeDryRunResult {
  ok: boolean;
  mode: 'dry-run';
  write_performed: boolean;
  snapshot_date: string;
  periods: Record<string, { start: string; end: string }>;
  source_rows: { revenue: number; cumulative: number; feishu: number };
  summary: {
    eligible: number;
    already_assigned: number;
    proportional: number;
    equal: number;
    missing_history: number;
  };
  groups: Array<{
    group: string;
    revenue: string;
    share: string;
    proportional_quota: number;
    equal_quota: number;
    total_quota: number;
    members: string[];
  }>;
  anomalies: Record<string, number>;
  rows: Array<{
    record_id: string;
    drama_id: string;
    asset_code: string;
    drama_name: string;
    cumulative_spend: string | null;
    effective_spend: string;
    has_history: boolean;
    pool: 'proportional' | 'equal';
    suggested_group: string | null;
    already_assigned: boolean;
  }>;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/automation/native-allocation${path}`, {
    headers: { 'Content-Type': 'application/json', ...options?.headers },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `请求失败 (${response.status})`);
  return data as T;
}

export const nativeAllocationApi = {
  meta: () => request<NativeAllocationMeta>('/meta'),
  getSettings: () => request<{ ok: boolean } & Record<string, unknown>>('/settings'),
  updateSettings: (body: Record<string, string>) =>
    request<{ ok: boolean }>('/settings', { method: 'PATCH', body: JSON.stringify(body) }),
  dryRun: (body: {
    revenue_start: string;
    revenue_end: string;
    cumulative_start: string;
    cumulative_end: string;
  }) => request<NativeDryRunResult>('/dry-run', { method: 'POST', body: JSON.stringify(body) }),
};
