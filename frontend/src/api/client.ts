const API_BASE = '/api';

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const { headers: optHeaders, ...rest } = options || {};
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(optHeaders || {}) },
    ...rest,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail || data.message || `请求失败 (${res.status})`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data as T;
}

export const api = {
  health: () => request<{ status: string; platform: string }>('/health'),

  auth: {
    me: (opts?: { signal?: AbortSignal }) =>
      request<{ user: AuthUser }>('/auth/me', { signal: opts?.signal }),
    login: (body: { username: string; password: string; account_type: 'user' | 'admin' }) =>
      request<{ user: AuthUser }>('/auth/login', { method: 'POST', body: JSON.stringify(body) }),
    register: (body: { username: string; password: string; display_name: string; email: string }) =>
      request<{ user: AuthUser }>('/auth/register', { method: 'POST', body: JSON.stringify(body) }),
    requestPasswordReset: (email: string) =>
      request<{ message: string }>('/auth/password-reset/request', { method: 'POST', body: JSON.stringify({ email }) }),
    confirmPasswordReset: (email: string, code: string, newPassword: string) =>
      request<{ message: string }>('/auth/password-reset/confirm', {
        method: 'POST', body: JSON.stringify({ email, code, new_password: newPassword }),
      }),
    adminResetPassword: (userId: number, password: string) =>
      request<void>(`/auth/users/${userId}/password`, {
        method: 'PUT', body: JSON.stringify({ new_password: password }),
      }),
    logout: () => request<void>('/auth/logout', { method: 'POST' }),
    updateProfile: (displayName: string) =>
      request<{ user: AuthUser }>('/auth/me/profile', { method: 'PUT', body: JSON.stringify({ display_name: displayName }) }),
    changePassword: (currentPassword: string, newPassword: string) =>
      request<void>('/auth/me/password', { method: 'PUT', body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }) }),
    users: () => request<{ items: AuthUser[] }>('/auth/users'),
    permissions: () => request<{ items: PermissionItem[] }>('/auth/permissions'),
    updateAccess: (userId: number, body: { status: number; access_level: 1 | 2; permissions: string[] }) =>
      request<{ user: AuthUser }>(`/auth/users/${userId}/access`, {
        method: 'PUT', body: JSON.stringify(body),
      }),
    permissionRequests: () => request<{ items: PermissionRequest[] }>('/auth/permission-requests'),
    requestPermission: (body: { permission_code: string; reason: string }) =>
      request<{ request: PermissionRequest }>('/auth/permission-requests', { method: 'POST', body: JSON.stringify(body) }),
    reviewPermission: (requestId: number, decision: 'approved' | 'rejected') =>
      request<{ request: PermissionRequest }>(`/auth/permission-requests/${requestId}/review`, { method: 'POST', body: JSON.stringify({ decision }) }),
  },

  catalog: {
    modules: (category?: string) =>
      request<{ items: ModuleItem[]; auth_required: boolean }>(
        `/catalog/modules${category ? `?category=${encodeURIComponent(category)}` : ''}`
      ),
  },

  tools: {
    biMeta: () => request<any>('/tools/bi/meta'),
    biInspect: (body: { dashboard_url?: string; dashboard_id?: number }) =>
      request<{
        dashboard_id: number;
        group_id?: number;
        name: string;
        widgets: Array<{ index: number; id?: number; name: string; query_id?: number; viz_type?: string }>;
      }>('/tools/bi/inspect', { method: 'POST', body: JSON.stringify(body) }),
    biGroupDashboards: (groupId?: number) =>
      request<{ items: Array<{ id: number; name: string; group_id: number }> }>(
        `/tools/bi/group-dashboards${groupId != null ? `?group_id=${groupId}` : ''}`
      ),
    biSaveSource: (body: { label: string; url: string }) =>
      request<{ items: Array<{ label: string; url: string }> }>('/tools/bi/sources', {
        method: 'POST',
        body: JSON.stringify(body),
      }),
    biListSources: () =>
      request<{ items: Array<{ label: string; url: string }> }>('/tools/bi/sources'),
    biDeleteSource: (url: string) =>
      request<{ items: Array<{ label: string; url: string }> }>('/tools/bi/sources', {
        method: 'DELETE',
        body: JSON.stringify({ url }),
      }),
    biScrape: (body: {
      start_date: string;
      end_date: string;
      cycle?: string;
      appcodes?: string[];
      copyright?: string[];
      persist?: boolean;
      dashboard_url?: string;
      dashboard_id?: number;
      widget_index?: number;
      target_columns?: string[];
      all_columns?: boolean;
      filename_prefix?: string;
    }) => request<ScrapeResult>('/tools/bi/scrape', { method: 'POST', body: JSON.stringify(body) }),
    biFiles: () => request<{ items: FileItem[] }>('/tools/bi/files'),
    feishuMeta: () => request<any>('/tools/feishu/meta'),
    feishuFields: () => request<{ items: Array<{ name: string; type?: string }> }>('/tools/feishu/fields'),
    feishuScrape: (body?: { persist?: boolean }) =>
      request<ScrapeResult>('/tools/feishu/scrape', {
        method: 'POST',
        body: JSON.stringify(body ?? { persist: true }),
      }),
    getSettings: () => request<Record<string, any>>('/tools/settings'),
    updateSettings: (body: Record<string, string>) =>
      request<Record<string, any>>('/tools/settings', {
        method: 'PATCH',
        body: JSON.stringify(body),
      }),
  },

  assignment: {
    getSettings: () => request<Record<string, any>>('/assignment/settings'),
    updateSettings: (body: Record<string, string>) =>
      request<Record<string, any>>('/assignment/settings', {
        method: 'PATCH',
        body: JSON.stringify(body),
      }),
    getCriteria: () => request<any>('/assignment/criteria'),
    getConfig: () => request<any>('/assignment/config'),
    getFilterOptions: () =>
      request<{
        assignment_date_field?: string;
        language_field?: string;
        assignment_dates: string[];
        languages: string[];
      }>('/assignment/filter-options'),
    analyze: (body: Record<string, unknown>) =>
      request<any>('/assignment/analyze', { method: 'POST', body: JSON.stringify(body) }),
    apply: (body: Record<string, unknown>) =>
      request<any>('/assignment/apply', { method: 'POST', body: JSON.stringify(body) }),
    saveWritePreferences: (body: Record<string, unknown>) =>
      request<any>('/assignment/write-preferences', { method: 'POST', body: JSON.stringify(body) }),
    previewWrite: (body: Record<string, unknown>) =>
      request<any>('/assignment/preview-write', { method: 'POST', body: JSON.stringify(body) }),
    optimizerMappings: {
      list: () =>
        request<{ mappings: Record<string, { display_name: string; open_id: string }> }>(
          '/assignment/optimizer-mappings'
        ),
      save: (mappings: Record<string, { display_name: string; open_id: string }>) =>
        request<any>('/assignment/optimizer-mappings', {
          method: 'POST',
          body: JSON.stringify({ mappings }),
        }),
      searchUsers: (q: string) =>
        request<{ users: Array<{ open_id: string; name: string; email?: string; department?: string }> }>(
          `/assignment/optimizer-mappings/search-users?q=${encodeURIComponent(q)}`
        ),
      listBiCodes: () => request<{ codes: string[] }>('/assignment/optimizer-mappings/bi-codes'),
    },
  },

  agent: {
    tools: () => request<{ items: Array<Record<string, unknown>>; note?: string }>('/agent/tools'),
    getSettings: () =>
      request<{
        llm_base_url?: string;
        llm_model?: string;
        llm_api_key_masked?: string;
        react_max_steps?: number;
        react_timeout_sec?: number;
        has_api_key?: boolean;
        api_key_note?: string;
      }>('/agent/settings'),
    listModels: (body?: { llm_base_url?: string; llm_api_key?: string }) =>
      request<{ ok?: boolean; count?: number; items?: string[]; current?: string; base_url?: string }>(
        '/agent/settings/models',
        {
          method: 'POST',
          body: JSON.stringify(body || {}),
        },
      ),
    updateSettings: (body: {
      llm_base_url?: string;
      llm_model?: string;
      llm_api_key?: string;
      react_max_steps?: number;
      react_timeout_sec?: number;
    }) =>
      request<Record<string, any>>('/agent/settings', {
        method: 'PATCH',
        body: JSON.stringify(body),
      }),
    status: () =>
      request<{
        mode: string;
        configured: boolean;
        base_url?: string | null;
        model?: string | null;
        note?: string;
        modes?: string[];
      }>('/agent/status'),
    plan: (
      message: string,
      opts?: { mode?: 'plan' | 'react'; auto_start?: boolean; run_id?: string | null }
    ) =>
      request<{ run: Record<string, unknown> }>('/agent/plan', {
        method: 'POST',
        body: JSON.stringify({
          message,
          mode: opts?.mode ?? 'react',
          auto_start: opts?.auto_start ?? true,
          run_id: opts?.run_id ?? null,
        }),
      }),
    getRun: (runId: string) => request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}`),
    listRuns: (limit = 50) =>
      request<{ items: Array<Record<string, unknown>> }>(`/agent/runs?limit=${limit}`),
    deleteRun: (runId: string) =>
      request<{ ok: boolean; id: string }>(`/agent/runs/${encodeURIComponent(runId)}`, {
        method: 'DELETE',
      }),
    execute: (runId: string) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/execute`, {
        method: 'POST',
      }),
    loop: (runId: string, opts?: { resume?: boolean; max_steps?: number }) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/loop`, {
        method: 'POST',
        body: JSON.stringify({
          resume: opts?.resume ?? false,
          max_steps: opts?.max_steps ?? null,
        }),
      }),
    reply: (runId: string, message: string) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/reply`, {
        method: 'POST',
        body: JSON.stringify({ message }),
      }),
    message: (runId: string, message: string) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/message`, {
        method: 'POST',
        body: JSON.stringify({ message }),
      }),
    stop: (runId: string) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/stop`, {
        method: 'POST',
      }),
    confirm: (runId: string, stepIds?: string[], resumeLoop = true) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/confirm`, {
        method: 'POST',
        body: JSON.stringify({ step_ids: stepIds ?? null, resume_loop: resumeLoop }),
      }),
    cancel: (runId: string, stepIds?: string[]) =>
      request<Record<string, unknown>>(`/agent/runs/${encodeURIComponent(runId)}/cancel`, {
        method: 'POST',
        body: JSON.stringify({ step_ids: stepIds ?? null }),
      }),
  },

  files: {
    listAssignments: () => request<any[]>('/files/assignments'),
    deleteFolder: (source: string, folderName: string) =>
      request<any>(`/files/folder/${source}/${encodeURIComponent(folderName)}`, { method: 'DELETE' }),
    delete: (path: string) => request<any>(`/files/${encodeURIComponent(path)}`, { method: 'DELETE' }),
    downloadUrl: (path: string) => `${API_BASE}/files/download/${encodeURIComponent(path)}`,
  },

  resources: {
    automation: () => request<{ modules: any[] }>('/resources/automation'),
    assignment: () => request<{ module: any; dates: any[] }>('/resources/automation/assignment'),
    assignmentByDate: (date: string) =>
      request<any>(`/resources/automation/assignment/${encodeURIComponent(date)}`),
    tools: () => request<{ sources: any[] }>('/resources/tools'),
    toolBySource: (source: string) => request<any>(`/resources/tools/${encodeURIComponent(source)}`),
    toolBySourceDate: (source: string, date: string) =>
      request<any>(
        `/resources/tools/${encodeURIComponent(source)}/${encodeURIComponent(date)}`
      ),
  },
};

export interface ModuleItem {
  code: string;
  name: string;
  description: string;
  category: string;
  status: string;
  icon: string;
  route_path: string;
  allowed: boolean;
  permission_code: string;
}

export interface PermissionRequest {
  id: number;
  user_id?: number;
  username?: string;
  display_name?: string;
  permission_code: string;
  permission_name?: string;
  permission_category?: string;
  reason?: string;
  status: 'pending' | 'approved' | 'rejected';
  created_at?: string;
}

export interface AuthUser {
  id: number;
  username: string;
  display_name: string;
  email: string;
  avatar_text: string;
  status: number;
  roles: string[];
  permissions: string[];
  capabilities: string[];
  is_admin: boolean;
  access_level: 1 | 2;
  password_change_required?: boolean;
}

export interface PermissionItem {
  code: string;
  name: string;
  category: string;
}

export interface ScrapeResult {
  ok: boolean;
  empty?: boolean;
  path?: string | null;
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  preview_count: number;
  message?: string;
  filters?: Record<string, unknown>;
}

export interface FileItem {
  path: string;
  name: string;
  size: number;
  mtime?: string | null;
}
