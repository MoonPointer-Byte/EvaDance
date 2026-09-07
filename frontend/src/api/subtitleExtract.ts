export type SubtitleJob = {
  job_id?: string;
  source_name?: string;
  status?: string;
  language?: string | null;
  duration_sec?: number | null;
  segment_count?: number;
  artifact_dir?: string;
  error_summary?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
};

export type SubtitleSegment = {
  id?: number;
  start?: number;
  end?: number;
  text?: string;
};

export type SubtitleMeta = {
  ok: boolean;
  feature?: string;
  jobs?: SubtitleJob[];
  asr_provider?: string;
  asr_api_base?: string;
  asr_api_key_masked?: string;
  has_asr_api_key?: boolean;
  asr_ready?: boolean;
  local_asr_available?: boolean;
  asr_model?: string;
  default_language?: string;
  output_formats?: string;
  ffmpeg_available?: boolean;
  local_models?: string[];
};

export type SubtitleSettings = {
  ok?: boolean;
  asr_provider?: string;
  asr_api_base?: string;
  asr_api_key_masked?: string;
  has_asr_api_key?: boolean;
  asr_ready?: boolean;
  local_asr_available?: boolean;
  asr_model?: string;
  default_language?: string;
  output_formats?: string;
  ffmpeg_available?: boolean;
  local_models?: string[];
};

export type TranscribeResult = {
  ok: boolean;
  job_id?: string;
  source_name?: string;
  status?: string;
  language?: string | null;
  duration_sec?: number | null;
  segment_count?: number;
  text?: string;
  segments?: SubtitleSegment[];
  srt?: string;
  artifact_dir?: string;
  files?: string[];
  message?: string;
};

export type JobDetail = TranscribeResult & {
  meta?: Record<string, unknown>;
  srt_preview?: string;
  error_summary?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/tools/subtitle-extract${path}`, {
    headers: { ...(init?.headers || {}) },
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

export const subtitleExtractApi = {
  meta: () => request<SubtitleMeta>('/meta'),
  getSettings: () => request<SubtitleSettings>('/settings'),
  updateSettings: (body: {
    asr_provider?: string;
    asr_api_base?: string;
    asr_api_key?: string;
    asr_model?: string;
    default_language?: string;
    output_formats?: string;
  }) =>
    request<SubtitleSettings>('/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  jobs: (limit = 30) => request<{ ok: boolean; items: SubtitleJob[] }>(`/jobs?limit=${limit}`),
  getJob: (jobId: string) => request<JobDetail>(`/jobs/${encodeURIComponent(jobId)}`),
  transcribe: async (file: File, language?: string) => {
    const fd = new FormData();
    fd.append('file', file);
    if (language) fd.append('language', language);
    return request<TranscribeResult>('/transcribe', { method: 'POST', body: fd });
  },
};
