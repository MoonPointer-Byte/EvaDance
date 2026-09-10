import { useEffect, useState } from 'react';
import { videoEditApi, type VideoEditJob } from '../../api/videoEdit';

export function extractVideoEditJobIds(text: string): string[] {
  const src = text || '';
  const found: string[] = [];
  const push = (id: string) => {
    const v = id.toLowerCase();
    if (/^[a-f0-9]{16}$/.test(v) && !found.includes(v)) found.push(v);
  };
  for (const m of src.matchAll(/\/api\/tools\/video-edit\/jobs\/([a-f0-9]{16})/gi)) {
    push(m[1]);
  }
  for (const m of src.matchAll(/渲染任务[：:\s]*`?([a-f0-9]{16})`?/gi)) {
    push(m[1]);
  }
  for (const m of src.matchAll(/(?:生成)?任务\s*(?:ID|id)?[：:\s]*`?([a-f0-9]{16})`?/gi)) {
    push(m[1]);
  }
  for (const m of src.matchAll(/job[_\s-]?id[：:\s=`]*([a-f0-9]{16})/gi)) {
    push(m[1]);
  }
  for (const m of src.matchAll(/已开始渲染[^\n`]*`?([a-f0-9]{16})`?/gi)) {
    push(m[1]);
  }
  // 同条回复里若提到多个任务，只保留最后一次（本轮成片），避免叠出旧预览
  return found.length > 1 ? found.slice(-1) : found;
}

export function AgentJobVideo({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<VideoEditJob | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;

    const tick = async () => {
      try {
        const next = await videoEditApi.getJob(jobId);
        if (!alive) return;
        setJob(next);
        setError(null);
        const st = String(next.status || '').toLowerCase();
        if (st === 'running' || st === 'queued' || st === 'pending') {
          timer = window.setTimeout(tick, 2000);
        }
      } catch (err: unknown) {
        if (!alive) return;
        setError(err instanceof Error ? err.message : '无法加载渲染任务');
      }
    };

    void tick();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [jobId]);

  const status = String(job?.status || '').toLowerCase();
  const ready = status === 'success' || status === 'succeeded' || status === 'exported';
  const failed = status === 'failed' || status === 'error' || status === 'cancelled';
  const preview = videoEditApi.exportUrl(jobId);
  const download = videoEditApi.downloadUrl(jobId);

  return (
    <div className="agent-job-video">
      <div className="agent-job-video__head">
        <span className="agent-job-video__label">成片预览</span>
        <span className={`agent-job-video__status is-${status || 'unknown'}`}>
          {ready ? '已完成' : failed ? '失败' : status ? `状态 · ${status}` : '加载中…'}
        </span>
      </div>
      {error && <div className="agent-job-video__err">{error}</div>}
      {!error && !ready && !failed && (
        <div className="agent-job-video__wait">渲染中，完成后会自动播放…</div>
      )}
      {failed && (
        <div className="agent-job-video__err">
          {job?.error_summary || '渲染失败'}
        </div>
      )}
      {ready && (
        <>
          <video className="agent-job-video__player" src={preview} controls playsInline preload="metadata" />
          <div className="agent-job-video__actions">
            <a className="agent-job-video__link" href={preview} target="_blank" rel="noreferrer">
              新窗口打开
            </a>
            <a className="agent-job-video__link" href={download} download>
              下载成片
            </a>
          </div>
        </>
      )}
    </div>
  );
}
