export type CsvFileItem = {
  path: string;
  name?: string;
  size?: number;
  mtime?: string;
};

export type CsvPreviewResult = {
  ok: boolean;
  filename?: string;
  encoding?: string;
  columns?: string[];
  rows?: Record<string, string>[];
  row_count?: number;
  preview_count?: number;
  truncated?: boolean;
  delimiter?: string;
  artifact_dir?: string;
};

export type CsvViewerMeta = {
  ok: boolean;
  max_preview_rows?: number;
  default_encoding?: string;
  files?: CsvFileItem[];
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/tools/csv-viewer${path}`, {
    ...init,
    headers: init?.body instanceof FormData ? init.headers : {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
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

export const csvViewerApi = {
  meta: () => request<CsvViewerMeta>('/meta'),
  getSettings: () =>
    request<{ ok: boolean; max_preview_rows?: number; default_encoding?: string }>('/settings'),
  updateSettings: (body: { max_preview_rows?: number; default_encoding?: string }) =>
    request<{ ok: boolean; max_preview_rows?: number; default_encoding?: string }>('/settings', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  previewUpload: async (file: File, opts?: { encoding?: string; max_rows?: number }) => {
    const fd = new FormData();
    fd.append('file', file);
    const q = new URLSearchParams();
    if (opts?.encoding) q.set('encoding', opts.encoding);
    if (opts?.max_rows != null) q.set('max_rows', String(opts.max_rows));
    const suffix = q.toString() ? `?${q}` : '';
    return request<CsvPreviewResult>(`/preview${suffix}`, { method: 'POST', body: fd });
  },
  previewPath: (body: { path: string; encoding?: string; max_rows?: number }) =>
    request<CsvPreviewResult>('/preview-path', { method: 'POST', body: JSON.stringify(body) }),
};
