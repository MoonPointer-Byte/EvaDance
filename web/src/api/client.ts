const API_BASE = '/api';

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...options?.headers },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail || data.message || `请求失败 (${res.status})`;
    if (res.status === 404 && typeof detail === 'string' && detail.toLowerCase() === 'not found') {
      throw new Error('API 接口不存在，请确认后端已启动并重启：./start_backend.sh');
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

export const api = {
  assignment: {
    getCriteria: () => request<any>('/assignment/criteria'),
    getConfig: () => request<any>('/assignment/config'),
    getFilterOptions: () => request<{
      assignment_date_field?: string;
      language_field?: string;
      assignment_dates: string[];
      languages: string[];
    }>('/assignment/filter-options'),
    analyze: (body: {
      optimizer_field?: string;
      drama_field?: string;
      strategy?: string;
      previous_start_date?: string;
      previous_end_date?: string;
      start_date?: string;
      end_date?: string;
      cycle?: string;
      appcodes?: string[];
      satori_data?: Record<string, unknown>[];
      manual_overrides?: Record<string, string>;
      assignment_date?: string;
      language?: string;
      language_field?: string;
    }) => request<any>('/assignment/analyze', { method: 'POST', body: JSON.stringify(body) }),
    apply: (body: {
      optimizer_field?: string;
      assignment_date_field?: string;
      assignment_date?: string;
      field_bases?: Array<Record<string, unknown>>;
      analysis_context?: Record<string, unknown>;
      bi_period?: { start: string; end: string };
      assignments: { record_id: string; optimizer: string; group?: string; drama?: string; reason?: string }[];
    }) => request<any>('/assignment/apply', { method: 'POST', body: JSON.stringify(body) }),
    saveWritePreferences: (body: {
      enabled_fields: string[];
      empty_only?: boolean;
      optimizer_field?: string;
      assignment_date_field?: string;
    }) => request<any>('/assignment/write-preferences', { method: 'POST', body: JSON.stringify(body) }),
    previewWrite: (body: {
      assignment_date?: string;
      field_bases?: Array<Record<string, unknown>>;
      analysis_context?: Record<string, unknown>;
      bi_period?: { start: string; end: string };
      assignments: { record_id: string; optimizer: string; group?: string; drama?: string; reason?: string }[];
    }) => request<any>('/assignment/preview-write', { method: 'POST', body: JSON.stringify(body) }),
    optimizerMappings: {
      list: () => request<{ mappings: Record<string, { display_name: string; open_id: string }> }>(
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

  files: {
    listAssignments: () => request<any[]>('/files/assignments'),
    deleteFolder: (source: string, folderName: string) =>
      request<any>(`/files/folder/${source}/${encodeURIComponent(folderName)}`, { method: 'DELETE' }),
    delete: (path: string) => request<any>(`/files/${encodeURIComponent(path)}`, { method: 'DELETE' }),
    downloadUrl: (path: string) => `${API_BASE}/files/download/${encodeURIComponent(path)}`,
  },
};
