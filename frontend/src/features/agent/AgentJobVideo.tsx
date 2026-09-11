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

function formatDuration(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '';
  const s = Math.round(sec);
  const m = Math.floor(s / 60);
  const r = s % 60;
  if (m >= 60) {
    const h = Math.floor(m / 60);
    return `${h}:${String(m % 60).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }
  return `${m}:${String(r).padStart(2, '0')}`;
}

export function AgentJobVideo({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<VideoEditJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mediaDur, setMediaDur] = useState<number | null>(null);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    let fails = 0;

    const tick = async () => {
      try {
        const next = await videoEditApi.getJob(jobId);
        if (!alive) return;
        fails = 0;
        setJob(next);
        setError(null);
        const st = String(next.status || '').toLowerCase();
        if (st === 'running' || st === 'queued' || st === 'pending') {
          timer = window.setTimeout(tick, 2000);
        }
      } catch (err: unknown) {
        if (!alive) return;
        fails += 1;
        const msg = err instanceof Error ? err.message : '无法加载渲染任务';
        // 后端重启/瞬断时常见 5xx/网络错：自动重试，避免红条钉死
        if (fails < 8) {
          setError(`连接波动，正在重试（${fails}/8）…`);
          timer = window.setTimeout(tick, Math.min(1500 * fails, 6000));
          return;
        }
        setError(msg);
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
  const durationSec =
    (typeof job?.duration_sec === 'number' && job.duration_sec > 0
      ? job.duration_sec
      : null) ?? mediaDur;
  const isPortrait =
    typeof job?.width === 'number' &&
    typeof job?.height === 'number' &&
    job.height > job.width;

  return (
    <div className={`agent-job-video${isPortrait ? ' is-portrait' : ''}`}>
      <div className="agent-job-video__head">
        <div className="agent-job-video__title">
          <span className="agent-job-video__label">成片预览</span>
          {durationSec != null && durationSec > 0 && (
            <span className="agent-job-video__meta">{formatDuration(durationSec)}</span>
          )}
          {job?.export_name && (
            <span className="agent-job-video__meta" title={job.export_name}>
              {job.export_name.length > 28
                ? `${job.export_name.slice(0, 12)}…${job.export_name.slice(-10)}`
                : job.export_name}
            </span>
          )}
        </div>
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
          <video
            className="agent-job-video__player"
            src={preview}
            controls
            playsInline
            preload="metadata"
            onLoadedMetadata={(e) => {
              const d = e.currentTarget.duration;
              if (Number.isFinite(d) && d > 0) setMediaDur(d);
            }}
          />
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
