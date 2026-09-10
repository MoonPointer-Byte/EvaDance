import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type DragEvent,
  type PointerEvent,
} from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  videoEditApi,
  type AudioClip,
  type TextItem,
  type VideoClip,
  type VideoEditAsset,
  type VideoEditJob,
  type VideoEditProject,
  type DramaSourceProject,
} from "../../api/videoEdit";
import "./video-edit.css";

type TabId = "media" | "audio" | "text";

type TimelineSnapshot = {
  video: VideoClip[];
  audio: AudioClip[];
  text: TextItem[];
};

const LAYOUT_KEY = "evadance.ve.layout.v1";
const DEFAULT_LAYOUT = { left: 280, right: 300, timeline: 340 };
const UNDO_LIMIT = 40;
/** 时间轴左侧留白，避免 0 点指针/边框挡住片段开头 */
const TL_GUTTER = 16;

function cloneTrack<T>(items: T[]): T[] {
  return items.map((x) => ({ ...x }));
}

function clamp(n: number, min: number, max: number) {
  return Math.min(max, Math.max(min, n));
}

function roundSec(n: number, digits = 2) {
  const p = 10 ** digits;
  return Math.round(Number(n) * p) / p;
}

function PropRow({
  label,
  value,
  min,
  max,
  step = 0.1,
  suffix = "",
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  suffix?: string;
  onChange: (v: number) => void;
}) {
  const safeMax = max > min ? max : min + step;
  const clamped = clamp(value, min, safeMax);
  return (
    <div className="ve-prop-row">
      <span className="ve-prop-label">{label}</span>
      <input
        type="range"
        min={min}
        max={safeMax}
        step={step}
        value={clamped}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <input
        type="number"
        className="ve-prop-num"
        min={min}
        max={safeMax}
        step={step}
        value={roundSec(clamped, step < 0.1 ? 3 : 2)}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      {suffix ? <span className="ve-prop-suffix">{suffix}</span> : null}
    </div>
  );
}

function loadLayout() {
  try {
    const raw = localStorage.getItem(LAYOUT_KEY);
    if (!raw) return { ...DEFAULT_LAYOUT };
    const j = JSON.parse(raw) as Partial<typeof DEFAULT_LAYOUT>;
    return {
      left: clamp(Number(j.left) || DEFAULT_LAYOUT.left, 200, 560),
      right: clamp(Number(j.right) || DEFAULT_LAYOUT.right, 200, 520),
      timeline: clamp(Number(j.timeline) || DEFAULT_LAYOUT.timeline, 160, 720),
    };
  } catch {
    return { ...DEFAULT_LAYOUT };
  }
}

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

function fmtDur(sec?: number) {
  const s = Math.max(0, Number(sec || 0));
  const m = Math.floor(s / 60);
  const r = Math.floor(s % 60);
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function fmtTimecode(sec?: number) {
  const s = Math.max(0, Number(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = Math.floor(s % 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

type TimelineHit = {
  idx: number;
  clip: VideoClip;
  tlStart: number;
  tlEnd: number;
  sourceT: number;
};

/** 成片时间 → 命中的视频片段与源素材时间 */
function hitTimeline(track: VideoClip[], t: number): TimelineHit | null {
  if (!track.length) return null;
  const x = Math.max(0, t);
  let cursor = 0;
  for (let i = 0; i < track.length; i++) {
    const clip = track[i];
    const dur = Math.max(0, clip.out - clip.in);
    const tlStart = cursor;
    const tlEnd = cursor + dur;
    if (x < tlEnd || i === track.length - 1) {
      const local = Math.min(Math.max(0, x - tlStart), Math.max(0, dur));
      return {
        idx: i,
        clip,
        tlStart,
        tlEnd,
        sourceT: clip.in + local,
      };
    }
    cursor = tlEnd;
  }
  return null;
}

function clipTlStart(track: VideoClip[], idx: number): number {
  let cursor = 0;
  for (let i = 0; i < idx; i++)
    cursor += Math.max(0, track[i].out - track[i].in);
  return cursor;
}

/** 时间线片段胶片：按宽度铺满若干帧缩略图 */
function ClipFilmstrip({
  assetId,
  tin,
  tout,
  widthPx,
  label,
}: {
  assetId: string;
  tin: number;
  tout: number;
  widthPx: number;
  label?: string;
}) {
  const tile = 52;
  const count = Math.max(1, Math.min(24, Math.ceil(widthPx / tile)));
  const dur = Math.max(0.05, tout - tin);
  const frames = useMemo(() => {
    return Array.from({ length: count }, (_, i) => {
      const ratio = count === 1 ? 0.15 : (i + 0.5) / count;
      return tin + ratio * dur;
    });
  }, [count, tin, dur]);

  return (
    <span className="ve-filmstrip" aria-hidden={false}>
      <span className="ve-filmstrip-frames">
        {frames.map((t, i) => (
          <img
            key={`${assetId}-${i}-${Math.round(t * 5)}`}
            src={videoEditApi.frameUrl(assetId, t, 120)}
            alt=""
            draggable={false}
            loading="lazy"
          />
        ))}
      </span>
      {label ? <span className="ve-filmstrip-label">{label}</span> : null}
    </span>
  );
}

export default function VideoEditPage() {
  const navigate = useNavigate();
  const { projectId: routeProjectId = "" } = useParams<{ projectId: string }>();
  const [ffmpegOk, setFfmpegOk] = useState(false);
  const [tab, setTab] = useState<TabId>("media");
  const [project, setProject] = useState<VideoEditProject | null>(null);
  const [assets, setAssets] = useState<VideoEditAsset[]>([]);
  const [videoTrack, setVideoTrack] = useState<VideoClip[]>([]);
  const [audioTrack, setAudioTrack] = useState<AudioClip[]>([]);
  const [textTrack, setTextTrack] = useState<TextItem[]>([]);
  const [title, setTitle] = useState("未命名工程");
  const [captionText, setCaptionText] = useState("");
  const [captionStart, setCaptionStart] = useState("0");
  const [captionEnd, setCaptionEnd] = useState("3");
  const [selectedAssetId, setSelectedAssetId] = useState("");
  const [selectedClipIdx, setSelectedClipIdx] = useState<number | null>(null);
  const [selectedTextIdx, setSelectedTextIdx] = useState<number | null>(null);
  const [selectedAudio, setSelectedAudio] = useState(false);
  const [canUndo, setCanUndo] = useState(false);
  const [trimIn, setTrimIn] = useState(0);
  const [trimOut, setTrimOut] = useState(10);
  const [bgmVolume, setBgmVolume] = useState(0.3);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [summary, setSummary] = useState("");
  const [toolbarTip, setToolbarTip] = useState("");
  const toolbarTipTimer = useRef<number | null>(null);
  const [job, setJob] = useState<VideoEditJob | null>(null);
  const [exportLibrary, setExportLibrary] = useState<VideoEditJob[]>([]);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [libraryPreviewId, setLibraryPreviewId] = useState("");
  const [dramaImportOpen, setDramaImportOpen] = useState(false);
  const [dramaSources, setDramaSources] = useState<DramaSourceProject[]>([]);
  const [dramaSourceId, setDramaSourceId] = useState(0);
  const [dramaSelected, setDramaSelected] = useState<string[]>([]);
  const [draftsOpen, setDraftsOpen] = useState(false);
  const draftsOpenRef = useRef(false);
  draftsOpenRef.current = draftsOpen;
  const [projects, setProjects] = useState<VideoEditProject[]>([]);
  const [playing, setPlaying] = useState(false);
  const [playhead, setPlayhead] = useState(0); // 源素材时间（预览窗）
  const [tlTime, setTlTime] = useState(0); // 成片时间指针
  const [zoom, setZoom] = useState(1);
  const [layout, setLayout] = useState(loadLayout);
  const [previewMode, setPreviewMode] = useState<"source" | "export">("source");
  const videoRef = useRef<HTMLVideoElement>(null);
  const bgmAudioRef = useRef<HTMLAudioElement>(null);
  const exportVideoRef = useRef<HTMLVideoElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const persistTimer = useRef<number | null>(null);
  const bootRef = useRef("");
  const tlCanvasRef = useRef<HTMLDivElement>(null);
  const playheadElRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<HTMLDivElement>(null);
  const mainRef = useRef<HTMLDivElement>(null);
  const layoutRef = useRef(layout);
  layoutRef.current = layout;
  const resizeKindRef = useRef<"left" | "right" | "timeline" | null>(null);
  const scrubbingRef = useRef(false);
  const tlTimeRef = useRef(0);
  const pxPerSecRef = useRef(56);
  const seekBusyRef = useRef(false);
  const pendingSourceRef = useRef<number | null>(null);
  const scrubAssetRef = useRef("");
  const playRafRef = useRef(0);
  const selectedClipRef = useRef<VideoClip | null>(null);
  const selectedClipIdxRef = useRef<number | null>(null);
  const projectRef = useRef<VideoEditProject | null>(null);
  const videoTrackRef = useRef(videoTrack);
  videoTrackRef.current = videoTrack;
  const audioTrackRef = useRef(audioTrack);
  audioTrackRef.current = audioTrack;
  const textTrackRef = useRef(textTrack);
  textTrackRef.current = textTrack;
  const undoStackRef = useRef<TimelineSnapshot[]>([]);
  const playIdxRef = useRef(0);
  const tlScrollRef = useRef<HTMLDivElement>(null);
  const edgeDragRef = useRef<null | {
    kind: "video" | "audio" | "text";
    edge: "in" | "out";
    idx: number;
    startX: number;
    origIn: number;
    origOut: number;
  }>(null);
  const propsUndoArmedRef = useRef(false);

  const mediaAssets = useMemo(
    () => assets.filter((a) => a.kind === "video"),
    [assets],
  );
  const audioAssets = useMemo(
    () => assets.filter((a) => a.kind === "audio"),
    [assets],
  );
  const libraryAssets = tab === "audio" ? audioAssets : mediaAssets;

  const selectedClip =
    selectedClipIdx != null ? videoTrack[selectedClipIdx] : null;
  selectedClipRef.current = selectedClip;
  selectedClipIdxRef.current = selectedClipIdx;
  const selectedText =
    selectedTextIdx != null ? textTrack[selectedTextIdx] : null;
  const selectedAudioClip = selectedAudio ? audioTrack[0] || null : null;
  const selectionKind: "none" | "video" | "audio" | "text" =
    selectedClipIdx != null
      ? "video"
      : selectedAudio
        ? "audio"
        : selectedTextIdx != null
          ? "text"
          : "none";
  const selectionKindRef = useRef(selectionKind);
  selectionKindRef.current = selectionKind;

  function clearTlSelection() {
    setSelectedClipIdx(null);
    setSelectedTextIdx(null);
    setSelectedAudio(false);
    disarmPropsUndo();
  }

  function selectVideoClip(idx: number, assetId: string) {
    setSelectedClipIdx(idx);
    setSelectedTextIdx(null);
    setSelectedAudio(false);
    setSelectedAssetId(assetId);
    setPlaying(false);
    setPreviewMode("source");
    setTab("media");
  }

  function selectAudioClip() {
    if (!audioTrack[0]) return;
    setSelectedAudio(true);
    setSelectedClipIdx(null);
    setSelectedTextIdx(null);
    setSelectedAssetId(audioTrack[0].asset_id);
    setPlaying(false);
    setTab("audio");
  }

  function selectTextClip(idx: number) {
    setSelectedTextIdx(idx);
    setSelectedClipIdx(null);
    setSelectedAudio(false);
    setTab("text");
  }

  const previewAsset = useMemo(() => {
    if (selectedClip)
      return assets.find((a) => a.asset_id === selectedClip.asset_id);
    return assets.find((a) => a.asset_id === selectedAssetId) || mediaAssets[0];
  }, [assets, selectedAssetId, selectedClip, mediaAssets]);

  const timelineTotal = useMemo(
    () => videoTrack.reduce((sum, c) => sum + Math.max(0, c.out - c.in), 0),
    [videoTrack],
  );
  const pxPerSec = 56 * zoom;
  pxPerSecRef.current = pxPerSec;
  const tlWidth = Math.max(640, TL_GUTTER + timelineTotal * pxPerSec + 160);
  const tlHit = useMemo(
    () => hitTimeline(videoTrack, tlTime),
    [videoTrack, tlTime],
  );

  useEffect(() => {
    if (timelineTotal <= 0) {
      if (tlTime !== 0) setTlTime(0);
      return;
    }
    if (tlTime > timelineTotal) setTlTime(timelineTotal);
  }, [timelineTotal, tlTime]);

  const paintPlayhead = useCallback((t: number) => {
    tlTimeRef.current = t;
    const el = playheadElRef.current;
    if (el)
      el.style.transform = `translate3d(${TL_GUTTER + t * pxPerSecRef.current}px,0,0)`;
    const scroll = tlScrollRef.current;
    if (scroll) {
      const x = TL_GUTTER + t * pxPerSecRef.current;
      const left = scroll.scrollLeft;
      const right = left + scroll.clientWidth;
      const margin = 56;
      if (x < left + margin) scroll.scrollLeft = Math.max(0, x - margin);
      else if (x > right - margin)
        scroll.scrollLeft = x - scroll.clientWidth + margin;
    }
  }, []);

  function snapTlTime(t: number) {
    const track = videoTrackRef.current;
    if (!track.length) return Math.max(0, t);
    const threshold = 8 / Math.max(1, pxPerSecRef.current);
    const bounds: number[] = [0];
    let cursor = 0;
    for (const clip of track) {
      cursor += Math.max(0, clip.out - clip.in);
      bounds.push(cursor);
    }
    let best = t;
    let bestDist = threshold + 1;
    for (const b of bounds) {
      const d = Math.abs(t - b);
      if (d <= threshold && d < bestDist) {
        best = b;
        bestDist = d;
      }
    }
    return Math.max(0, best);
  }

  function armPropsUndo() {
    if (propsUndoArmedRef.current) return;
    propsUndoArmedRef.current = true;
    pushUndo();
  }

  function disarmPropsUndo() {
    propsUndoArmedRef.current = false;
  }

  useEffect(() => {
    if (scrubbingRef.current) return;
    paintPlayhead(tlTime);
  }, [tlTime, pxPerSec, paintPlayhead]);

  /** 合并 seek：一次只跟最新目标，等 seeked 再追下一次，避免连发解码卡顿 */
  const flushVideoSeek = useCallback(() => {
    const el = videoRef.current;
    if (!el || seekBusyRef.current) return;
    const target = pendingSourceRef.current;
    if (target == null || Number.isNaN(target)) return;
    pendingSourceRef.current = null;

    if (Math.abs(el.currentTime - target) < 0.03) {
      if (!scrubbingRef.current) setPlayhead(target);
      return;
    }

    seekBusyRef.current = true;
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      el.removeEventListener("seeked", finish);
      window.clearTimeout(timer);
      seekBusyRef.current = false;
      if (!scrubbingRef.current) setPlayhead(el.currentTime);
      if (pendingSourceRef.current != null) flushVideoSeek();
    };
    const timer = window.setTimeout(finish, 180);
    el.addEventListener("seeked", finish);
    try {
      el.pause();
    } catch {
      /* ignore */
    }
    try {
      el.currentTime = target;
    } catch {
      finish();
    }
  }, []);

  const queueVideoSeek = useCallback(
    (sourceT: number) => {
      pendingSourceRef.current = sourceT;
      flushVideoSeek();
    },
    [flushVideoSeek],
  );

  const syncSelectionFromHit = useCallback((hit: TimelineHit) => {
    // 选中音频/字幕时，不要因跟帧把选中抢回视频
    const kind = selectionKindRef.current;
    if (kind === "audio" || kind === "text") return;
    setSelectedClipIdx(hit.idx);
    setSelectedTextIdx(null);
    setSelectedAudio(false);
    setSelectedAssetId(hit.clip.asset_id);
    setTrimIn(hit.clip.in);
    setTrimOut(hit.clip.out);
    setPlayhead(hit.sourceT);
  }, []);

  const seekPreviewToHit = useCallback(
    (hit: TimelineHit | null, opts?: { syncSelection?: boolean }) => {
      if (!hit) return;
      scrubAssetRef.current = hit.clip.asset_id;
      if (opts?.syncSelection !== false) syncSelectionFromHit(hit);
      else setPlayhead(hit.sourceT);
      queueVideoSeek(hit.sourceT);
    },
    [syncSelectionFromHit, queueVideoSeek],
  );

  const scrubLiveToTime = useCallback(
    (t: number) => {
      const snapped = snapTlTime(t);
      paintPlayhead(snapped);
      const hit = hitTimeline(videoTrackRef.current, snapped);
      if (!hit) return;

      const kind = selectionKindRef.current;
      // 跨片段才切素材；同素材只合并 seek，不触发 React 重渲染
      if (hit.clip.asset_id !== scrubAssetRef.current) {
        scrubAssetRef.current = hit.clip.asset_id;
        if (kind !== "audio" && kind !== "text") {
          setSelectedClipIdx(hit.idx);
          setSelectedAssetId(hit.clip.asset_id);
          setTrimIn(hit.clip.in);
          setTrimOut(hit.clip.out);
        }
      }
      queueVideoSeek(hit.sourceT);
    },
    [paintPlayhead, queueVideoSeek],
  );

  const setTimelineTime = useCallback(
    (
      t: number,
      opts?: { seek?: boolean; scrub?: boolean; syncSelection?: boolean },
    ) => {
      const maxT = Math.max(0, timelineTotal);
      const next = Math.min(Math.max(0, t), maxT > 0 ? maxT : 0);

      if (opts?.scrub) {
        scrubLiveToTime(next);
        return;
      }

      paintPlayhead(next);
      setTlTime(next);
      if (opts?.seek !== false) {
        seekPreviewToHit(hitTimeline(videoTrackRef.current, next), {
          syncSelection: opts?.syncSelection,
        });
      }
    },
    [timelineTotal, paintPlayhead, scrubLiveToTime, seekPreviewToHit],
  );

  // 预览视频：不改 key，按需换 src，避免拖动切片段时整段 remount 卡顿
  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    if (!previewAsset?.asset_id || previewAsset.kind === "audio") return;
    const id = previewAsset.asset_id;
    if (el.dataset.assetId === id) return;
    const url = videoEditApi.assetUrl(id);
    el.dataset.assetId = id;
    const want = pendingSourceRef.current;
    seekBusyRef.current = false;
    el.src = url;
    el.load();
    const onReady = () => {
      el.removeEventListener("loadeddata", onReady);
      if (want != null) pendingSourceRef.current = want;
      flushVideoSeek();
    };
    el.addEventListener("loadeddata", onReady);
    return () => el.removeEventListener("loadeddata", onReady);
  }, [previewAsset?.asset_id, previewAsset?.kind, flushVideoSeek]);

  const applyProject = useCallback((p: VideoEditProject) => {
    setProject(p);
    projectRef.current = p;
    setTitle(p.title || "未命名工程");
    setVideoTrack([...(p.video_track || [])]);
    setAudioTrack([...(p.audio_track || [])]);
    setTextTrack([...(p.text_track || [])]);
    setAssets([...(p.assets || [])]);
    if (p.audio_track?.[0]?.volume != null)
      setBgmVolume(Number(p.audio_track[0].volume));
  }, []);

  async function refreshMeta() {
    const m = await videoEditApi.meta();
    setFfmpegOk(Boolean(m.ffmpeg_available));
    setProjects((m.projects || []) as VideoEditProject[]);
    return m;
  }

  function showToolbarTip(msg: string) {
    setToolbarTip(msg);
    if (toolbarTipTimer.current) window.clearTimeout(toolbarTipTimer.current);
    toolbarTipTimer.current = window.setTimeout(() => setToolbarTip(""), 2500);
  }

  async function refreshExportLibrary() {
    const res = await videoEditApi.jobs(80);
    const items = (res.items || []).filter(
      (j) => j.status === "success" && j.job_id && j.export_path,
    );
    setExportLibrary(items);
    return items;
  }

  async function openExportLibrary() {
    setLibraryOpen(true);
    try {
      const items = await refreshExportLibrary();
      if (!libraryPreviewId && items[0]?.job_id)
        setLibraryPreviewId(items[0].job_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载成片库失败");
    }
  }

  async function loadProject(projectId: string) {
    const p = await videoEditApi.getProject(projectId);
    undoStackRef.current = [];
    setCanUndo(false);
    applyProject(p);
    const first =
      p.video_track?.[0]?.asset_id ||
      p.assets?.find((a) => a.kind === "video")?.asset_id ||
      "";
    setSelectedAssetId(first);
    setSelectedClipIdx(p.video_track?.length ? 0 : null);
    if (p.video_track?.[0]) {
      setTrimIn(p.video_track[0].in);
      setTrimOut(p.video_track[0].out);
    }
    setPreviewMode("source");
    return p;
  }

  async function ensureProjectId() {
    if (projectRef.current?.project_id) return projectRef.current.project_id;
    if (project?.project_id) return project.project_id;
    if (routeProjectId.trim()) return routeProjectId.trim();
    const p = await videoEditApi.createProject({
      title: title || "未命名工程",
    });
    applyProject(p);
    await refreshMeta();
    navigate(`/tools/video-edit/${encodeURIComponent(p.project_id)}`, {
      replace: true,
    });
    return p.project_id;
  }

  useEffect(() => {
    const pid = routeProjectId.trim();
    if (!pid) {
      navigate("/tools/video-edit", { replace: true });
      return;
    }
    if (bootRef.current === pid && projectRef.current?.project_id === pid)
      return;
    bootRef.current = pid;
    let cancelled = false;
    (async () => {
      try {
        setError("");
        await refreshMeta();
        void refreshExportLibrary().catch(() => undefined);
        if (cancelled) return;
        await loadProject(pid);
      } catch (e) {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : "工程加载失败");
        navigate("/tools/video-edit", { replace: true });
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- boot by route project id only
  }, [routeProjectId, navigate]);

  const persistNow = useCallback(
    async (opts?: {
      video?: VideoClip[];
      audio?: AudioClip[];
      text?: TextItem[];
      title?: string;
      projectId?: string;
    }) => {
      const pid =
        opts?.projectId ||
        projectRef.current?.project_id ||
        project?.project_id ||
        (await ensureProjectId());
      setSaving(true);
      try {
        const cur = projectRef.current || project;
        const body = {
          video_track: opts?.video ?? videoTrack,
          audio_track: opts?.audio ?? audioTrack,
          text_track: opts?.text ?? textTrack,
          width: cur?.width || 1080,
          height: cur?.height || 1920,
          fps: cur?.fps || 25,
        };
        let p = await videoEditApi.setTimeline(pid, body);
        const nextTitle = opts?.title ?? title;
        if (nextTitle && nextTitle !== p.title) {
          p = await videoEditApi.updateProject(pid, { title: nextTitle });
        }
        applyProject(p);
        setTitle(p.title || nextTitle || "未命名工程");
        return p;
      } finally {
        setSaving(false);
      }
    },
    [project, videoTrack, audioTrack, textTrack, title, applyProject],
  );

  function schedulePersist(next?: {
    video?: VideoClip[];
    audio?: AudioClip[];
    text?: TextItem[];
  }) {
    if (persistTimer.current) window.clearTimeout(persistTimer.current);
    persistTimer.current = window.setTimeout(() => {
      void persistNow(next).catch((e: Error) => setError(e.message));
    }, 500);
  }

  useEffect(() => {
    if (previewMode === "export") setPlaying(false);
  }, [previewMode]);

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    if (playing && previewMode === "source") {
      el.muted = false;
      void el.play().catch((err: unknown) => {
        // play/pause 竞态属正常打断，不当作失败
        const name = err instanceof DOMException ? err.name : "";
        if (name === "AbortError") return;
        setPlaying(false);
      });
    } else {
      el.pause();
    }
  }, [playing, previewAsset?.asset_id, previewMode]);

  /** 剪映式：成片连续播放，跨片段自动切源；选中不被播放抢走 */
  useEffect(() => {
    if (playRafRef.current) {
      cancelAnimationFrame(playRafRef.current);
      playRafRef.current = 0;
    }
    if (!playing || previewMode !== "source") return;

    let lastUi = 0;
    const tick = (now: number) => {
      playRafRef.current = requestAnimationFrame(tick);
      if (scrubbingRef.current) return;
      const el = videoRef.current;
      if (!el || el.paused) return;

      const track = videoTrackRef.current;
      if (!track.length) return;

      let idx = playIdxRef.current;
      if (idx < 0 || idx >= track.length) idx = 0;
      const clip = track[idx];
      if (!clip) return;

      const sourceT = el.currentTime;
      const start = clipTlStart(track, idx);
      const dur = Math.max(0, clip.out - clip.in);
      const local = Math.min(Math.max(0, sourceT - clip.in), dur);
      const tl = start + local;
      paintPlayhead(tl);

      if (sourceT >= clip.out - 0.05 || (el.ended && idx < track.length - 1)) {
        const nextIdx = idx + 1;
        if (nextIdx >= track.length) {
          el.pause();
          pauseBgm();
          setPlaying(false);
          paintPlayhead(start + dur);
          setTlTime(start + dur);
          setPlayhead(clip.out);
          return;
        }
        const next = track[nextIdx];
        playIdxRef.current = nextIdx;
        const switchSrc = el.dataset.assetId !== next.asset_id;
        const go = () => {
          try {
            el.currentTime = next.in;
            el.muted = false;
            void el.play().catch((err: unknown) => {
              const name = err instanceof DOMException ? err.name : "";
              if (name === "AbortError") return;
            });
          } catch {
            /* ignore */
          }
        };
        if (switchSrc) {
          el.dataset.assetId = next.asset_id;
          el.src = videoEditApi.assetUrl(next.asset_id);
          el.load();
          el.addEventListener("loadeddata", go, { once: true });
        } else {
          go();
        }
        const nextStart = clipTlStart(track, nextIdx);
        paintPlayhead(nextStart);
        if (now - lastUi > 80) {
          lastUi = now;
          setTlTime(nextStart);
          setPlayhead(next.in);
        }
        return;
      }

      if (now - lastUi > 80) {
        lastUi = now;
        setTlTime(tl);
        setPlayhead(sourceT);
      }
      syncBgmToTimeline(tl, { play: true });
    };

    playRafRef.current = requestAnimationFrame(tick);
    return () => {
      if (playRafRef.current) {
        cancelAnimationFrame(playRafRef.current);
        playRafRef.current = 0;
      }
      pauseBgm();
      const el = videoRef.current;
      if (!el || scrubbingRef.current) return;
      const t = tlTimeRef.current;
      paintPlayhead(t);
      setTlTime(t);
    };
  }, [playing, paintPlayhead, previewMode]);

  async function togglePlay() {
    if (previewMode !== "source") return;
    const el = videoRef.current;
    if (!el || !videoTrack.length) return;

    if (playing) {
      el.pause();
      pauseBgm();
      setPlaying(false);
      return;
    }

    const hit =
      hitTimeline(videoTrack, tlTimeRef.current) || hitTimeline(videoTrack, 0);
    if (!hit) return;
    playIdxRef.current = hit.idx;
    try {
      el.muted = false;
      if (el.dataset.assetId !== hit.clip.asset_id) {
        el.dataset.assetId = hit.clip.asset_id;
        el.src = videoEditApi.assetUrl(hit.clip.asset_id);
        el.load();
        await new Promise<void>((resolve, reject) => {
          const onReady = () => {
            cleanup();
            resolve();
          };
          const onFail = () => {
            cleanup();
            reject(new Error("视频加载失败"));
          };
          const cleanup = () => {
            el.removeEventListener("loadeddata", onReady);
            el.removeEventListener("error", onFail);
          };
          el.addEventListener("loadeddata", onReady, { once: true });
          el.addEventListener("error", onFail, { once: true });
        });
      }
      el.currentTime = hit.sourceT;
      syncBgmToTimeline(hit.tlStart + Math.max(0, hit.sourceT - hit.clip.in), {
        play: true,
      });
      setPlaying(true);
      await el.play();
      setSelectedAssetId(hit.clip.asset_id);
    } catch (e) {
      pauseBgm();
      setPlaying(false);
      // 快速点播放/暂停、切片段时 play 被 pause 打断，属正常，不弹红字
      if (e instanceof DOMException && e.name === "AbortError") return;
      const msg = e instanceof Error ? e.message : "无法播放";
      if (/play\(\) request was interrupted/i.test(msg)) return;
      setError(msg);
    }
  }

  useEffect(() => {
    const el = videoRef.current;
    if (!el || scrubbingRef.current) return;
    if (selectedClip) {
      setTrimIn(roundSec(selectedClip.in));
      setTrimOut(roundSec(selectedClip.out));
    }
  }, [
    selectedClipIdx,
    selectedClip?.asset_id,
    selectedClip?.in,
    selectedClip?.out,
  ]);

  function syncBgmToTimeline(t: number, opts?: { play?: boolean }) {
    const el = bgmAudioRef.current;
    const bgm = audioTrackRef.current[0];
    if (!el) return;
    if (!bgm?.asset_id) {
      try {
        el.pause();
      } catch {
        /* ignore */
      }
      return;
    }
    if (el.dataset.assetId !== bgm.asset_id) {
      el.dataset.assetId = bgm.asset_id;
      el.src = videoEditApi.assetUrl(bgm.asset_id);
      el.load();
    }
    const span = Math.max(0, bgm.out - bgm.in);
    const total = Math.max(
      0,
      videoTrackRef.current.reduce((s, c) => s + Math.max(0, c.out - c.in), 0),
    );
    const active = t >= 0 && t < span && (total <= 0 || t < total);
    el.volume = Math.min(1, Math.max(0, Number(bgm.volume ?? bgmVolume)));
    if (!active) {
      try {
        el.pause();
      } catch {
        /* ignore */
      }
      return;
    }
    const sourceT = bgm.in + t;
    if (Math.abs(el.currentTime - sourceT) > 0.15) {
      try {
        el.currentTime = sourceT;
      } catch {
        /* ignore */
      }
    }
    if (opts?.play) {
      if (el.paused) void el.play().catch(() => undefined);
    } else {
      try {
        el.pause();
      } catch {
        /* ignore */
      }
    }
  }

  function pauseBgm() {
    const el = bgmAudioRef.current;
    if (!el) return;
    try {
      el.pause();
    } catch {
      /* ignore */
    }
  }

  function clientXToTlTime(clientX: number) {
    const canvas = tlCanvasRef.current;
    if (!canvas) return 0;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left - TL_GUTTER;
    return x / pxPerSec;
  }

  function beginTlScrub(e: PointerEvent<HTMLElement>) {
    scrubbingRef.current = true;
    scrubAssetRef.current = selectedAssetId || previewAsset?.asset_id || "";
    setPlaying(false);
    pauseBgm();
    const el = videoRef.current;
    if (el) {
      try {
        el.pause();
        el.muted = true; // 拖动跟帧时静音，减轻解码压力
      } catch {
        /* ignore */
      }
    }
    const t = clientXToTlTime(e.clientX);
    setTimelineTime(t, { scrub: true });
    syncBgmToTimeline(snapTlTime(t), { play: false });
    tlCanvasRef.current?.setPointerCapture(e.pointerId);
  }

  function onTlPointerDown(e: PointerEvent<HTMLDivElement>) {
    // 剪映：空白处拖动指针不取消选中（Esc 才取消）
    beginTlScrub(e);
  }

  function onTlPointerMove(e: PointerEvent<HTMLDivElement>) {
    if (edgeDragRef.current) {
      const drag = edgeDragRef.current;
      const dx = e.clientX - drag.startX;
      const dt = dx / pxPerSecRef.current;
      if (drag.kind === "video") {
        const track = videoTrackRef.current;
        const clip = track[drag.idx];
        if (!clip) return;
        const asset = assets.find((a) => a.asset_id === clip.asset_id);
        const durMax = Math.max(
          0.1,
          Number(asset?.duration_sec || drag.origOut),
        );
        if (drag.edge === "in") {
          const nextIn = roundSec(
            clamp(drag.origIn + dt, 0, drag.origOut - 0.1),
          );
          const next = track.map((c, i) =>
            i === drag.idx ? { ...c, in: nextIn } : c,
          );
          setVideoTrack(next);
          setTrimIn(nextIn);
          schedulePersist({ video: next });
        } else {
          const nextOut = roundSec(
            clamp(drag.origOut + dt, drag.origIn + 0.1, durMax),
          );
          const next = track.map((c, i) =>
            i === drag.idx ? { ...c, out: nextOut } : c,
          );
          setVideoTrack(next);
          setTrimOut(nextOut);
          schedulePersist({ video: next });
        }
      } else if (drag.kind === "audio") {
        const cur = audioTrackRef.current[0];
        if (!cur) return;
        const asset = assets.find((a) => a.asset_id === cur.asset_id);
        const durMax = Math.max(
          0.1,
          Number(asset?.duration_sec || drag.origOut),
        );
        if (drag.edge === "in") {
          const nextIn = roundSec(
            clamp(drag.origIn + dt, 0, drag.origOut - 0.1),
          );
          const next = [{ ...cur, in: nextIn }];
          setAudioTrack(next);
          schedulePersist({ audio: next });
        } else {
          const nextOut = roundSec(
            clamp(drag.origOut + dt, drag.origIn + 0.1, durMax),
          );
          const next = [{ ...cur, out: nextOut }];
          setAudioTrack(next);
          schedulePersist({ audio: next });
        }
      } else if (drag.kind === "text") {
        const track = textTrackRef.current;
        const item = track[drag.idx];
        if (!item) return;
        if (drag.edge === "in") {
          const nextStart = roundSec(
            clamp(drag.origIn + dt, 0, drag.origOut - 0.1),
          );
          const next = track.map((t, i) =>
            i === drag.idx ? { ...t, start: nextStart } : t,
          );
          setTextTrack(next);
          schedulePersist({ text: next });
        } else {
          const nextEnd = roundSec(
            Math.max(drag.origIn + 0.1, drag.origOut + dt),
          );
          const next = track.map((t, i) =>
            i === drag.idx ? { ...t, end: nextEnd } : t,
          );
          setTextTrack(next);
          schedulePersist({ text: next });
        }
      }
      return;
    }
    if (!scrubbingRef.current) return;
    setTimelineTime(clientXToTlTime(e.clientX), { scrub: true });
    syncBgmToTimeline(tlTimeRef.current, { play: false });
  }

  function onTlPointerUp(e: PointerEvent<HTMLDivElement>) {
    if (edgeDragRef.current) {
      edgeDragRef.current = null;
      disarmPropsUndo();
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
      return;
    }
    if (!scrubbingRef.current) return;
    scrubbingRef.current = false;
    const t = tlTimeRef.current;
    setTlTime(t);
    paintPlayhead(t);
    const hit = hitTimeline(videoTrackRef.current, t);
    if (hit) {
      const kind = selectionKindRef.current;
      if (kind !== "audio" && kind !== "text") syncSelectionFromHit(hit);
      scrubAssetRef.current = hit.clip.asset_id;
      queueVideoSeek(hit.sourceT);
    }
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      try {
        tlCanvasRef.current?.releasePointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
  }

  function beginEdgeDrag(
    e: PointerEvent<HTMLElement>,
    kind: "video" | "audio" | "text",
    edge: "in" | "out",
    idx: number,
    origIn: number,
    origOut: number,
  ) {
    e.stopPropagation();
    e.preventDefault();
    setPlaying(false);
    armPropsUndo();
    edgeDragRef.current = {
      kind,
      edge,
      idx,
      startX: e.clientX,
      origIn,
      origOut,
    };
    tlCanvasRef.current?.setPointerCapture(e.pointerId);
  }

  async function onUploadFiles(
    files: FileList | File[] | null,
    kind: "video" | "audio",
  ) {
    const list = Array.from(files || []);
    if (!list.length) return;
    setUploading(true);
    setError("");
    setPreviewMode("source");
    try {
      const pid = await ensureProjectId();
      let last: VideoEditAsset | null = null;
      for (const file of list) {
        last = await videoEditApi.upload(file, { projectId: pid, kind });
      }
      const p = await loadProject(pid);
      if (last) {
        setSelectedAssetId(last.asset_id);
        setSelectedClipIdx(null);
        setTrimIn(0);
        setTrimOut(Math.max(0.1, Number(last.duration_sec || 10)));
        if (kind === "video") {
          const clip: VideoClip = {
            asset_id: last.asset_id,
            in: 0,
            out: Math.max(0.1, Number(last.duration_sec || 10)),
          };
          const next = [...(p.video_track || []), clip];
          setVideoTrack(next);
          setSelectedClipIdx(next.length - 1);
          await persistNow({ video: next, projectId: pid });
        } else if (kind === "audio") {
          const next = [
            {
              asset_id: last.asset_id,
              in: 0,
              out: Math.max(0.1, Number(last.duration_sec || 10)),
              volume: bgmVolume,
            },
          ];
          setAudioTrack(next);
          setSelectedAudio(true);
          setSelectedClipIdx(null);
          setSelectedTextIdx(null);
          await persistNow({ audio: next, projectId: pid });
          setSummary("已导入并设为 BGM，播放预览可听到");
        }
      }
      setTab(kind === "audio" ? "audio" : "media");
      setSummary(`已导入 ${list.length} 个文件`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }

  async function openDramaImport(preferredId = 0) {
    setDramaImportOpen(true);
    setError("");
    try {
      const result = await videoEditApi.dramaProjects();
      setDramaSources(result.items);
      const nextId = preferredId || result.items[0]?.project_id || 0;
      setDramaSourceId(nextId);
      setDramaSelected([]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载短剧项目资源失败");
    }
  }

  async function confirmDramaImport() {
    if (!dramaSourceId || !dramaSelected.length) return;
    setUploading(true);
    setError("");
    try {
      const pid = await ensureProjectId();
      const result = await videoEditApi.importDramaResources(
        pid,
        dramaSourceId,
        dramaSelected,
      );
      applyProject(result.project);
      setDramaImportOpen(false);
      setSummary(`已从短剧项目导入 ${result.items.length} 个视频`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "导入项目素材失败");
    } finally {
      setUploading(false);
    }
  }

  useEffect(() => {
    if (!routeProjectId) return;
    const preferred = Number(
      new URLSearchParams(window.location.search).get("dramaProject") || 0,
    );
    if (preferred) void openDramaImport(preferred);
    // 只在从短剧管理首次进入工程时打开一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeProjectId]);

  async function removeAsset(assetId: string) {
    if (!assetId) return;
    if (!window.confirm("确定删除该素材？时间线上的引用也会移除。")) return;
    setError("");
    try {
      const pid = projectRef.current?.project_id || project?.project_id || "";
      await videoEditApi.deleteAsset(assetId, pid || undefined);
      if (pid) await loadProject(pid);
      else {
        setAssets((prev) => prev.filter((a) => a.asset_id !== assetId));
        setVideoTrack((prev) => prev.filter((c) => c.asset_id !== assetId));
        setAudioTrack((prev) => prev.filter((c) => c.asset_id !== assetId));
      }
      if (selectedAssetId === assetId) setSelectedAssetId("");
      setSummary("已删除素材");
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除失败");
    }
  }

  function selectAsset(a: VideoEditAsset) {
    setSelectedAssetId(a.asset_id);
    setSelectedClipIdx(null);
    setTrimIn(0);
    setTrimOut(Math.max(0.1, Number(a.duration_sec || 10)));
    setPlaying(false);
    setPreviewMode("source");
  }

  function addVideoClip(assetId: string, tin: number, tout: number) {
    if (!(tout > tin)) {
      setError("出点必须大于入点");
      return;
    }
    const asset = assets.find((a) => a.asset_id === assetId);
    if (!asset || asset.kind !== "video") {
      setError("请选择视频素材");
      return;
    }
    const clip = { asset_id: assetId, in: tin, out: tout };
    pushUndo();
    const next = [...videoTrack, clip];
    setVideoTrack(next);
    setSelectedClipIdx(next.length - 1);
    setError("");
    setSummary("已添加到视频轨");
    schedulePersist({ video: next });
  }

  function setBgm(
    assetId: string,
    tin: number,
    tout: number,
    volume = bgmVolume,
  ) {
    const asset = assets.find((a) => a.asset_id === assetId);
    if (!asset || asset.kind !== "audio") {
      setError("请选择音频素材");
      return;
    }
    if (!(tout > tin)) {
      setError("BGM 出点必须大于入点");
      return;
    }
    pushUndo();
    const next = [{ asset_id: assetId, in: tin, out: tout, volume }];
    setAudioTrack(next);
    setSelectedAudio(true);
    setSelectedClipIdx(null);
    setSelectedTextIdx(null);
    setTab("audio");
    setSummary("已设置 BGM，按空格预览可听到");
    setError("");
    schedulePersist({ audio: next });
    // 预加载预览音频
    const el = bgmAudioRef.current;
    if (el) {
      el.dataset.assetId = assetId;
      el.src = videoEditApi.assetUrl(assetId);
      el.load();
      el.volume = Math.min(1, Math.max(0, volume));
    }
  }

  function addCaption() {
    const text = captionText.trim();
    const start = Number(captionStart);
    const end = Number(captionEnd);
    if (!text) {
      setError("请输入字幕文案");
      return;
    }
    if (!(end > start)) {
      setError("字幕结束时间须大于开始时间");
      return;
    }
    pushUndo();
    const next = [...textTrack, { text, start, end, x: 0.5, y: 0.85 }];
    setTextTrack(next);
    setCaptionText("");
    setSummary("已添加字幕");
    setError("");
    schedulePersist({ text: next });
  }

  function pushUndo() {
    undoStackRef.current.push({
      video: cloneTrack(videoTrackRef.current),
      audio: cloneTrack(audioTrackRef.current),
      text: cloneTrack(textTrackRef.current),
    });
    if (undoStackRef.current.length > UNDO_LIMIT) undoStackRef.current.shift();
    setCanUndo(true);
  }

  function undoTimeline() {
    const snap = undoStackRef.current.pop();
    if (!snap) {
      setCanUndo(false);
      return;
    }
    setCanUndo(undoStackRef.current.length > 0);
    setVideoTrack(snap.video);
    setAudioTrack(snap.audio);
    setTextTrack(snap.text);
    setSelectedClipIdx(null);
    setSelectedTextIdx(null);
    setSelectedAudio(false);
    setSummary("已撤回上一步");
    setError("");
    schedulePersist({ video: snap.video, audio: snap.audio, text: snap.text });
  }

  function updateSelectedClip(patch: Partial<VideoClip>) {
    if (selectedClipIdx == null) return;
    armPropsUndo();
    const next = videoTrack.map((c, i) =>
      i === selectedClipIdx ? { ...c, ...patch } : c,
    );
    setVideoTrack(next);
    if (patch.in != null) setTrimIn(patch.in);
    if (patch.out != null) setTrimOut(patch.out);
    schedulePersist({ video: next });
  }

  function updateSelectedAudio(patch: Partial<AudioClip>) {
    if (!audioTrack[0]) return;
    armPropsUndo();
    const next = [{ ...audioTrack[0], ...patch }];
    setAudioTrack(next);
    if (patch.volume != null) {
      const v = Number(patch.volume);
      setBgmVolume(v);
      if (bgmAudioRef.current)
        bgmAudioRef.current.volume = Math.min(1, Math.max(0, v));
    }
    schedulePersist({ audio: next });
  }

  function updateSelectedText(patch: Partial<TextItem>) {
    if (selectedTextIdx == null) return;
    armPropsUndo();
    const next = textTrack.map((t, i) =>
      i === selectedTextIdx ? { ...t, ...patch } : t,
    );
    setTextTrack(next);
    schedulePersist({ text: next });
  }

  function removeSelectedClip() {
    if (selectedClipIdx == null && selectedTextIdx == null && !selectedAudio)
      return;
    pushUndo();
    if (selectedClipIdx != null) {
      const next = videoTrack.filter((_, i) => i !== selectedClipIdx);
      setVideoTrack(next);
      clearTlSelection();
      void persistNow({ video: next });
      return;
    }
    if (selectedAudio) {
      setAudioTrack([]);
      clearTlSelection();
      void persistNow({ audio: [] });
      return;
    }
    if (selectedTextIdx != null) {
      const next = textTrack.filter((_, i) => i !== selectedTextIdx);
      setTextTrack(next);
      clearTlSelection();
      void persistNow({ text: next });
    }
  }

  /** 在时间指针处拆分当前命中片段 */
  function splitAtPlayhead() {
    const hit = hitTimeline(videoTrack, tlTime);
    if (!hit) {
      setError("请先添加视频片段，并移动时间指针");
      return;
    }
    const { idx, clip, sourceT } = hit;
    if (!(sourceT > clip.in + 0.04 && sourceT < clip.out - 0.04)) {
      setError("请将时间指针移到片段内部再拆分");
      return;
    }
    pushUndo();
    const next = [...videoTrack];
    next.splice(idx, 1, { ...clip, out: sourceT }, { ...clip, in: sourceT });
    setVideoTrack(next);
    setSelectedClipIdx(idx + 1);
    setTrimIn(sourceT);
    setTrimOut(clip.out);
    setSummary(`已在 ${fmtTimecode(tlTime)} 拆分`);
    setError("");
    schedulePersist({ video: next });
  }

  /** 裁掉指针左侧（新入点 = 指针源时间） */
  function trimLeftAtPlayhead() {
    const hit = hitTimeline(videoTrack, tlTime);
    if (!hit) {
      setError("请将时间指针放在要裁剪的片段上");
      return;
    }
    const { idx, clip, sourceT } = hit;
    if (!(sourceT > clip.in + 0.04 && sourceT < clip.out - 0.04)) {
      setError("请将时间指针移到片段内部再裁剪左侧");
      return;
    }
    pushUndo();
    const next = videoTrack.map((c, i) =>
      i === idx ? { ...c, in: sourceT } : c,
    );
    setVideoTrack(next);
    setSelectedClipIdx(idx);
    setTrimIn(sourceT);
    setTrimOut(clip.out);
    setTlTime(hit.tlStart);
    setPlayhead(sourceT);
    setSummary("已裁掉指针左侧");
    setError("");
    schedulePersist({ video: next });
  }

  /** 裁掉指针右侧（新出点 = 指针源时间） */
  function trimRightAtPlayhead() {
    const hit = hitTimeline(videoTrack, tlTime);
    if (!hit) {
      setError("请将时间指针放在要裁剪的片段上");
      return;
    }
    const { idx, clip, sourceT } = hit;
    if (!(sourceT > clip.in + 0.04 && sourceT < clip.out - 0.04)) {
      setError("请将时间指针移到片段内部再裁剪右侧");
      return;
    }
    pushUndo();
    const next = videoTrack.map((c, i) =>
      i === idx ? { ...c, out: sourceT } : c,
    );
    setVideoTrack(next);
    setSelectedClipIdx(idx);
    setTrimIn(clip.in);
    setTrimOut(sourceT);
    setSummary("已裁掉指针右侧");
    setError("");
    schedulePersist({ video: next });
  }

  function moveSelected(dir: -1 | 1) {
    if (selectedClipIdx == null) return;
    const j = selectedClipIdx + dir;
    if (j < 0 || j >= videoTrack.length) return;
    pushUndo();
    const next = [...videoTrack];
    [next[selectedClipIdx], next[j]] = [next[j], next[selectedClipIdx]];
    setVideoTrack(next);
    setSelectedClipIdx(j);
    setTlTime(clipTlStart(next, j));
    schedulePersist({ video: next });
  }

  const undoTimelineRef = useRef(undoTimeline);
  undoTimelineRef.current = undoTimeline;
  const hotkeysRef = useRef({
    togglePlay,
    removeSelectedClip,
    splitAtPlayhead,
    clearTlSelection,
    setTimelineTime,
  });
  hotkeysRef.current = {
    togglePlay,
    removeSelectedClip,
    splitAtPlayhead,
    clearTlSelection,
    setTimelineTime,
  };

  useEffect(() => {
    if (selectedAudio && !audioTrack[0]) setSelectedAudio(false);
    if (selectedTextIdx != null && !textTrack[selectedTextIdx])
      setSelectedTextIdx(null);
    if (selectedClipIdx != null && !videoTrack[selectedClipIdx])
      setSelectedClipIdx(null);
  }, [
    audioTrack,
    textTrack,
    videoTrack,
    selectedAudio,
    selectedTextIdx,
    selectedClipIdx,
  ]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || target?.isContentEditable)
        return;
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();
      const api = hotkeysRef.current;

      if (mod && key === "z" && !e.shiftKey) {
        e.preventDefault();
        undoTimelineRef.current();
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        if (draftsOpenRef.current) {
          setDraftsOpen(false);
          return;
        }
        api.clearTlSelection();
        disarmPropsUndo();
        return;
      }
      if (e.key === " " || e.code === "Space") {
        e.preventDefault();
        void api.togglePlay();
        return;
      }
      if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        api.removeSelectedClip();
        return;
      }
      if (mod && key === "b") {
        e.preventDefault();
        api.splitAtPlayhead();
        return;
      }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        const fps = Math.max(
          1,
          Number((projectRef.current?.fps as number) || 25),
        );
        const step = (e.key === "ArrowLeft" ? -1 : 1) / fps;
        api.setTimelineTime(tlTimeRef.current + step, {
          syncSelection:
            selectionKindRef.current === "video" ||
            selectionKindRef.current === "none",
        });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  async function onExport() {
    if (!videoTrack.length) {
      setError("请先把视频放到时间线");
      return;
    }
    if (!ffmpegOk) {
      setError("ffmpeg 不可用，无法导出");
      return;
    }
    setLoading(true);
    setError("");
    try {
      const p = await persistNow();
      const r = await videoEditApi.render(p.project_id);
      if (!r.job_id) throw new Error("未返回任务 ID");
      setJob({ job_id: r.job_id, status: "running" });
      for (let i = 0; i < 900; i++) {
        await sleep(1200);
        const j = await videoEditApi.getJob(r.job_id);
        setJob({
          job_id: j.job_id,
          status: j.status,
          export_path: j.export_path,
          error_summary: j.error_summary,
        });
        if (j.status === "success") {
          setSummary("");
          setPreviewMode("export");
          setPlaying(false);
          try {
            const items = await refreshExportLibrary();
            if (j.job_id) setLibraryPreviewId(j.job_id);
            else if (items[0]?.job_id) setLibraryPreviewId(items[0].job_id);
          } catch {
            /* ignore */
          }
          break;
        }
        if (j.status === "failed") {
          setError(j.error_summary || "导出失败");
          break;
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "导出失败");
    } finally {
      setLoading(false);
    }
  }

  function onLibraryDragStart(e: DragEvent, a: VideoEditAsset) {
    e.dataTransfer.setData(
      "application/x-ve-asset",
      JSON.stringify({ asset_id: a.asset_id, kind: a.kind }),
    );
    e.dataTransfer.effectAllowed = "copy";
  }

  function onTrackDrop(e: DragEvent) {
    e.preventDefault();
    const raw = e.dataTransfer.getData("application/x-ve-asset");
    if (raw) {
      try {
        const data = JSON.parse(raw) as { asset_id: string; kind?: string };
        const a = assets.find((x) => x.asset_id === data.asset_id);
        if (!a) return;
        if (a.kind === "video")
          addVideoClip(
            a.asset_id,
            0,
            Math.max(0.1, Number(a.duration_sec || 10)),
          );
        else setBgm(a.asset_id, 0, Math.max(0.1, Number(a.duration_sec || 10)));
      } catch {
        /* ignore */
      }
      return;
    }
    if (e.dataTransfer.files?.length) {
      void onUploadFiles(
        e.dataTransfer.files,
        tab === "audio" ? "audio" : "video",
      );
    }
  }

  function beginLayoutResize(
    kind: "left" | "right" | "timeline",
    e: PointerEvent<HTMLDivElement>,
  ) {
    e.preventDefault();
    e.stopPropagation();
    resizeKindRef.current = kind;
    document.body.classList.add(
      kind === "timeline" ? "ve-resizing-y" : "ve-resizing-x",
    );
    e.currentTarget.setPointerCapture(e.pointerId);
  }

  function onLayoutResizeMove(e: PointerEvent<HTMLDivElement>) {
    const kind = resizeKindRef.current;
    if (!kind) return;
    if (kind === "left") {
      const main = mainRef.current;
      if (!main) return;
      const rect = main.getBoundingClientRect();
      const maxLeft = Math.max(200, rect.width - layoutRef.current.right - 280);
      const next = clamp(e.clientX - rect.left, 200, maxLeft);
      setLayout((prev) =>
        prev.left === next ? prev : { ...prev, left: next },
      );
      return;
    }
    if (kind === "right") {
      const main = mainRef.current;
      if (!main) return;
      const rect = main.getBoundingClientRect();
      const maxRight = Math.max(200, rect.width - layoutRef.current.left - 280);
      const next = clamp(rect.right - e.clientX, 200, maxRight);
      setLayout((prev) =>
        prev.right === next ? prev : { ...prev, right: next },
      );
      return;
    }
    const editor = editorRef.current;
    if (!editor) return;
    const rect = editor.getBoundingClientRect();
    const next = clamp(
      rect.bottom - e.clientY,
      160,
      Math.max(160, rect.height - 200),
    );
    setLayout((prev) =>
      prev.timeline === next ? prev : { ...prev, timeline: next },
    );
  }

  function endLayoutResize(e: PointerEvent<HTMLDivElement>) {
    if (!resizeKindRef.current) return;
    resizeKindRef.current = null;
    document.body.classList.remove("ve-resizing-x", "ve-resizing-y");
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    try {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify(layoutRef.current));
    } catch {
      /* ignore */
    }
  }

  return (
    <div className="ve-page">
      <div className="ve-hero">
        <div className="ve-hero-toolbar" aria-label="工程与成片">
          <button
            type="button"
            className="ve-drafts-trigger"
            aria-haspopup="dialog"
            aria-expanded={draftsOpen}
            onClick={() => {
              setDraftsOpen(true);
              void refreshMeta().catch(() => undefined);
            }}
            title="工程草稿"
          >
            <span className="ve-drafts-trigger__label">工程</span>
            <span className="ve-drafts-trigger__value">
              {project?.title || "选择工程"}
            </span>
            <span className="ve-drafts-trigger__chev" aria-hidden>
              ▾
            </span>
          </button>
          {saving ? <span className="ve-chip">自动保存中…</span> : null}
          <div className="ve-hero-actions">
            <button
              type="button"
              className="ve-btn ghost"
              disabled={loading}
              onClick={() =>
                void refreshMeta()
                  .then(() => refreshExportLibrary())
                  .then(() => {
                    setSummary("");
                    showToolbarTip("列表已刷新");
                  })
                  .catch((e: Error) => setError(e.message))
              }
            >
              刷新列表
            </button>
            {toolbarTip ? (
              <span className="ve-toolbar-tip" role="status" aria-live="polite">
                {toolbarTip}
              </span>
            ) : null}
            <button
              type="button"
              className="ve-btn primary"
              disabled={loading || !videoTrack.length || !ffmpegOk}
              onClick={() => void onExport()}
            >
              {loading ? (
                <>
                  <span className="ve-export-spinner" aria-hidden />
                  导出中…
                </>
              ) : (
                "导出成片"
              )}
            </button>
            <button
              type="button"
              className="ve-btn ghost"
              onClick={() => void openExportLibrary()}
            >
              成片库{exportLibrary.length ? ` (${exportLibrary.length})` : ""}
            </button>
            <button
              type="button"
              className="ve-btn ghost"
              disabled={loading}
              onClick={() =>
                void videoEditApi
                  .createProject({
                    title: `工程 ${new Date().toLocaleString()}`,
                  })
                  .then((p) =>
                    navigate(
                      `/tools/video-edit/${encodeURIComponent(p.project_id)}`,
                    ),
                  )
                  .catch((e: Error) => setError(e.message))
              }
            >
              新建工程
            </button>
          </div>
        </div>
      </div>

      {draftsOpen ? (
        <div
          className="ve-drawer-backdrop"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setDraftsOpen(false);
          }}
        >
          <aside
            className="ve-drawer"
            role="dialog"
            aria-modal="true"
            aria-labelledby="ve-drafts-title"
          >
            <header className="ve-drawer__head">
              <div>
                <h2 id="ve-drafts-title">工程草稿</h2>
                <p className="ve-drawer__sub">
                  选择工程继续编辑，或新建 / 删除草稿
                </p>
              </div>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={() => setDraftsOpen(false)}
              >
                关闭
              </button>
            </header>
            <div className="ve-drawer__body">
              {!projects.length ? (
                <p className="ve-hint">暂无工程</p>
              ) : (
                projects.map((p) => {
                  const active = p.project_id === project?.project_id;
                  const stamp = p.updated_at || p.created_at || "";
                  return (
                    <div key={p.project_id} className="ve-draft-item-row">
                      <button
                        type="button"
                        className={`ve-draft-item${active ? " is-active" : ""}`}
                        onClick={() => {
                          setDraftsOpen(false);
                          if (p.project_id === routeProjectId) return;
                          navigate(
                            `/tools/video-edit/${encodeURIComponent(p.project_id)}`,
                          );
                        }}
                      >
                        <span className="ve-draft-item__check" aria-hidden>
                          {active ? "✓" : ""}
                        </span>
                        <span className="ve-draft-item__main">
                          <strong>{p.title || p.project_id}</strong>
                          <span>
                            {stamp || "未记录时间"}
                            {typeof p.clip_count === "number"
                              ? ` · ${p.clip_count} 段视频`
                              : ""}
                          </span>
                        </span>
                      </button>
                      <button
                        type="button"
                        className="ve-btn ghost"
                        title="删除工程"
                        onClick={(e) => {
                          e.stopPropagation();
                          const label = p.title || p.project_id;
                          if (
                            !window.confirm(
                              `确定删除工程「${label}」？素材也会一并删除。`,
                            )
                          )
                            return;
                          void videoEditApi
                            .deleteProject(p.project_id)
                            .then(async () => {
                              await refreshMeta();
                              if (
                                p.project_id === routeProjectId ||
                                p.project_id === project?.project_id
                              ) {
                                setDraftsOpen(false);
                                navigate("/tools/video-edit", {
                                  replace: true,
                                });
                              } else {
                                showToolbarTip("工程已删除");
                              }
                            })
                            .catch((err: Error) => setError(err.message));
                        }}
                      >
                        删除
                      </button>
                    </div>
                  );
                })
              )}
            </div>
            <footer className="ve-drawer__foot">
              <button
                type="button"
                className="ve-btn primary"
                disabled={loading}
                onClick={() =>
                  void videoEditApi
                    .createProject({
                      title: `工程 ${new Date().toLocaleString()}`,
                    })
                    .then((p) => {
                      setDraftsOpen(false);
                      navigate(
                        `/tools/video-edit/${encodeURIComponent(p.project_id)}`,
                      );
                    })
                    .catch((e: Error) => setError(e.message))
                }
              >
                新建工程
              </button>
            </footer>
          </aside>
        </div>
      ) : null}

      {libraryOpen ? (
        <div
          className="ve-modal-backdrop"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setLibraryOpen(false);
          }}
        >
          <section
            className="ve-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="ve-library-title"
          >
            <header className="ve-modal__head">
              <h2 id="ve-library-title">成片库</h2>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={() => setLibraryOpen(false)}
              >
                关闭
              </button>
            </header>
            <div className="ve-modal__body">
              <aside className="ve-export-list">
                {!exportLibrary.length ? (
                  <p className="ve-hint">暂无成片。导出后会自动保存在这里。</p>
                ) : (
                  exportLibrary.map((item) => (
                    <button
                      key={item.job_id}
                      type="button"
                      className={`ve-export-item ${libraryPreviewId === item.job_id ? "on" : ""}`}
                      onClick={() =>
                        item.job_id && setLibraryPreviewId(item.job_id)
                      }
                    >
                      <strong>
                        {item.project_title || item.project_id || "成片"}
                      </strong>
                      <span>
                        {item.finished_at || item.created_at || item.job_id}
                      </span>
                    </button>
                  ))
                )}
              </aside>
              <div className="ve-export-player">
                {libraryPreviewId ? (
                  <>
                    <video
                      key={libraryPreviewId}
                      src={videoEditApi.exportUrl(libraryPreviewId)}
                      controls
                      playsInline
                      preload="metadata"
                    />
                    <div className="ve-row">
                      <a
                        className="ve-btn primary"
                        href={videoEditApi.downloadUrl(libraryPreviewId)}
                        download
                      >
                        下载此成片
                      </a>
                      <button
                        type="button"
                        className="ve-btn ghost"
                        onClick={() => {
                          setJob({
                            job_id: libraryPreviewId,
                            status: "success",
                          });
                          setPreviewMode("export");
                          setLibraryOpen(false);
                        }}
                      >
                        在预览窗打开
                      </button>
                    </div>
                  </>
                ) : (
                  <p className="ve-hint">选择左侧成片进行观看</p>
                )}
              </div>
            </div>
          </section>
        </div>
      ) : null}

      {error ? <div className="ve-banner is-err">{error}</div> : null}

      <div
        ref={editorRef}
        className="ve-editor"
        style={
          {
            "--ve-left": `${layout.left}px`,
            "--ve-right": `${layout.right}px`,
            "--ve-timeline": `${layout.timeline}px`,
          } as CSSProperties
        }
      >
        <div ref={mainRef} className="ve-workspace">
          <aside className="ve-panel ve-library">
            <div className="ve-tabs">
              {(
                [
                  ["media", "媒体"],
                  ["audio", "音频"],
                  ["text", "文本"],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={tab === id ? "on" : ""}
                  onClick={() => setTab(id)}
                >
                  {label}
                </button>
              ))}
            </div>

            {tab === "text" ? (
              <div className="ve-text-form">
                <p className="ve-hint">字幕会在导出时烧录到画面底部。</p>
                <textarea
                  className="ve-textarea"
                  rows={3}
                  placeholder="输入字幕"
                  value={captionText}
                  onChange={(e) => setCaptionText(e.target.value)}
                />
                <div className="ve-row">
                  <label className="ve-field">
                    开始(秒)
                    <input
                      value={captionStart}
                      onChange={(e) => setCaptionStart(e.target.value)}
                    />
                  </label>
                  <label className="ve-field">
                    结束(秒)
                    <input
                      value={captionEnd}
                      onChange={(e) => setCaptionEnd(e.target.value)}
                    />
                  </label>
                </div>
                <button
                  type="button"
                  className="ve-btn primary"
                  onClick={addCaption}
                >
                  添加到文本轨
                </button>
                <ul className="ve-mini-list">
                  {textTrack.map((t, i) => (
                    <li
                      key={`${t.text}-${i}`}
                      className={selectedTextIdx === i ? "on" : ""}
                    >
                      <button
                        type="button"
                        className="ve-linkish ve-mini-list__pick"
                        onClick={() => {
                          selectTextClip(i);
                          setTimelineTime(t.start, { syncSelection: false });
                        }}
                      >
                        {fmtDur(t.start)}–{fmtDur(t.end)} {t.text}
                      </button>
                      <button
                        type="button"
                        className="ve-linkish"
                        onClick={() => {
                          pushUndo();
                          const next = textTrack.filter((_, j) => j !== i);
                          setTextTrack(next);
                          if (selectedTextIdx === i) clearTlSelection();
                          schedulePersist({ text: next });
                        }}
                      >
                        删除
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <>
                <div
                  className={`ve-import ${uploading ? "busy" : ""}`}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    void onUploadFiles(
                      e.dataTransfer.files,
                      tab === "audio" ? "audio" : "video",
                    );
                  }}
                >
                  <div className="ve-import-actions">
                    <button
                      type="button"
                      className="ve-btn primary"
                      disabled={uploading}
                      onClick={() => fileRef.current?.click()}
                    >
                      {uploading ? "导入中…" : "导入本地素材"}
                    </button>
                    {tab === "media" ? (
                      <button
                        type="button"
                        className="ve-btn"
                        disabled={uploading}
                        onClick={() => void openDramaImport()}
                      >
                        导入项目文件素材
                      </button>
                    ) : null}
                  </div>
                  <input
                    ref={fileRef}
                    type="file"
                    multiple
                    hidden
                    accept={
                      tab === "audio"
                        ? "audio/*,.mp3,.wav,.m4a,.aac"
                        : "video/*,.mp4,.mov,.mkv,.webm"
                    }
                    onChange={(e) => {
                      const files = e.target.files;
                      e.target.value = "";
                      void onUploadFiles(
                        files,
                        tab === "audio" ? "audio" : "video",
                      );
                    }}
                  />
                </div>
                <div className="ve-asset-grid">
                  {!libraryAssets.length ? (
                    <p className="ve-hint">
                      暂无{tab === "audio" ? "音频" : "视频"}素材
                    </p>
                  ) : (
                    libraryAssets.map((a) => (
                      <div
                        key={a.asset_id}
                        className={`ve-asset-wrap ${selectedAssetId === a.asset_id ? "on" : ""}`}
                      >
                        <button
                          type="button"
                          draggable
                          onDragStart={(e) => onLibraryDragStart(e, a)}
                          className={`ve-asset ${selectedAssetId === a.asset_id ? "on" : ""}`}
                          onClick={() => selectAsset(a)}
                          onDoubleClick={() => {
                            if (a.kind === "video")
                              addVideoClip(
                                a.asset_id,
                                0,
                                Math.max(0.1, Number(a.duration_sec || 10)),
                              );
                            else
                              setBgm(
                                a.asset_id,
                                0,
                                Math.max(0.1, Number(a.duration_sec || 10)),
                              );
                          }}
                        >
                          <div className="ve-asset-thumb">
                            {a.kind === "audio" ? (
                              "♪"
                            ) : (
                              <img
                                src={videoEditApi.frameUrl(
                                  a.asset_id,
                                  Math.min(
                                    0.5,
                                    Number(a.duration_sec || 1) * 0.1,
                                  ),
                                  160,
                                )}
                                alt=""
                                loading="lazy"
                              />
                            )}
                          </div>
                          <div className="ve-asset-meta">
                            <strong title={a.filename}>{a.filename}</strong>
                            <span>{fmtDur(a.duration_sec)}</span>
                          </div>
                        </button>
                        <button
                          type="button"
                          className="ve-asset-del"
                          title="删除素材"
                          onClick={(e) => {
                            e.stopPropagation();
                            void removeAsset(a.asset_id);
                          }}
                        >
                          ×
                        </button>
                      </div>
                    ))
                  )}
                </div>
                <div className="ve-library-actions">
                  {tab === "media" ? (
                    <button
                      type="button"
                      className="ve-btn primary"
                      onClick={() =>
                        addVideoClip(selectedAssetId, trimIn, trimOut)
                      }
                      disabled={!selectedAssetId}
                    >
                      添加到视频轨
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="ve-btn primary"
                      onClick={() =>
                        setBgm(selectedAssetId, trimIn, trimOut, bgmVolume)
                      }
                      disabled={!selectedAssetId}
                    >
                      设为 BGM
                    </button>
                  )}
                </div>
              </>
            )}
          </aside>

          <div
            className="ve-resizer ve-resizer-x ve-resizer-left"
            title="拖动调节素材栏宽度"
            onPointerDown={(e) => beginLayoutResize("left", e)}
            onPointerMove={onLayoutResizeMove}
            onPointerUp={endLayoutResize}
            onPointerCancel={endLayoutResize}
          />

          <section className="ve-panel ve-preview">
            <audio ref={bgmAudioRef} preload="auto" playsInline hidden />
            <div className="ve-stage">
              {previewMode === "export" &&
              job?.status === "success" &&
              job.job_id ? (
                <div className="ve-stage-frame">
                  <video
                    ref={exportVideoRef}
                    key={`export-${job.job_id}`}
                    src={videoEditApi.exportUrl(job.job_id)}
                    controls
                    playsInline
                    preload="metadata"
                  />
                </div>
              ) : previewAsset?.asset_id && previewAsset.kind !== "audio" ? (
                <div className="ve-stage-frame">
                  <video
                    ref={videoRef}
                    preload="auto"
                    playsInline
                    onEnded={() => {
                      const track = videoTrackRef.current;
                      if (playIdxRef.current < track.length - 1) return;
                      pauseBgm();
                      setPlaying(false);
                    }}
                  />
                  {textTrack
                    .filter(
                      (t) =>
                        tlTime >= t.start && tlTime < t.end && t.text.trim(),
                    )
                    .map((t, i) => (
                      <div
                        key={`ov-${i}-${t.text.slice(0, 8)}`}
                        className={`ve-caption-overlay ${selectedTextIdx != null && textTrack[selectedTextIdx] === t ? "on" : ""}`}
                        style={{
                          left: `${(t.x ?? 0.5) * 100}%`,
                          top: `${(t.y ?? 0.85) * 100}%`,
                        }}
                      >
                        {t.text}
                      </div>
                    ))}
                </div>
              ) : previewAsset?.kind === "audio" ? (
                <div className="ve-stage-empty">
                  音频已可设为 BGM；有视频轨时按空格即可听到混音预览
                </div>
              ) : (
                <div className="ve-stage-empty">预览窗口</div>
              )}
            </div>
            <div className="ve-transport">
              {previewMode === "export" ? (
                <>
                  <button
                    type="button"
                    className="ve-btn ghost"
                    onClick={() => {
                      setPreviewMode("source");
                      setPlaying(false);
                    }}
                  >
                    返回素材预览
                  </button>
                  <span className="ve-tc">成片预览</span>
                  {job?.job_id ? (
                    <a
                      className="ve-btn primary"
                      href={videoEditApi.downloadUrl(job.job_id)}
                      download
                    >
                      下载成片
                    </a>
                  ) : null}
                </>
              ) : (
                <>
                  <button
                    type="button"
                    className="ve-btn ghost"
                    disabled={!videoTrack.length}
                    onClick={() => void togglePlay()}
                    title="空格键播放/暂停"
                  >
                    {playing ? "暂停" : "播放"}
                  </button>
                  <span className="ve-tc">
                    指针 {fmtTimecode(tlTime)}
                    {playing ? "" : ` · 源 ${fmtTimecode(playhead)}`}
                  </span>
                  <span className="ve-tc muted">
                    成片 {fmtTimecode(timelineTotal)} · {project?.width || 1080}
                    ×{project?.height || 1920}
                  </span>
                  {job?.status === "success" && job.job_id ? (
                    <button
                      type="button"
                      className="ve-btn primary"
                      onClick={() => {
                        setPlaying(false);
                        setPreviewMode("export");
                      }}
                    >
                      预览成片
                    </button>
                  ) : null}
                </>
              )}
            </div>
          </section>

          <div
            className="ve-resizer ve-resizer-x ve-resizer-right"
            title="拖动调节参数栏宽度"
            onPointerDown={(e) => beginLayoutResize("right", e)}
            onPointerMove={onLayoutResizeMove}
            onPointerUp={endLayoutResize}
            onPointerCancel={endLayoutResize}
          />

          <aside
            className={`ve-panel ve-inspector ${selectionKind !== "none" ? "has-selection" : ""}`}
          >
            {selectionKind === "none" ? (
              <>
                <h2>项目</h2>
                <label className="ve-field">
                  名称
                  <input
                    value={title}
                    onChange={(e) => {
                      const v = e.target.value;
                      setTitle(v);
                      if (persistTimer.current)
                        window.clearTimeout(persistTimer.current);
                      persistTimer.current = window.setTimeout(() => {
                        void persistNow({ title: v })
                          .then(() => showToolbarTip("编辑已自动保存"))
                          .catch((err: Error) => setError(err.message));
                      }, 500);
                    }}
                  />
                </label>
                <dl className="ve-kv">
                  <div>
                    <dt>分辨率</dt>
                    <dd>
                      {project?.width || 1080}×{project?.height || 1920}
                    </dd>
                  </div>
                  <div>
                    <dt>帧率</dt>
                    <dd>{project?.fps || 25} fps</dd>
                  </div>
                </dl>
                <p className="ve-hint">
                  选中时间轴上的视频 / 音频 / 字幕后，右侧将显示对应属性面板。
                </p>
              </>
            ) : (
              <>
                <div className="ve-prop-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    className={selectionKind === "video" ? "on" : ""}
                    aria-selected={selectionKind === "video"}
                    disabled={!videoTrack.length}
                    onClick={() => {
                      const hit = hitTimeline(videoTrack, tlTimeRef.current);
                      const idx = hit?.idx ?? selectedClipIdx ?? 0;
                      const clip = videoTrack[idx];
                      if (!clip) return;
                      selectVideoClip(idx, clip.asset_id);
                      if (hit)
                        setTimelineTime(tlTimeRef.current, {
                          syncSelection: false,
                        });
                    }}
                  >
                    视频
                  </button>
                  <button
                    type="button"
                    role="tab"
                    className={selectionKind === "audio" ? "on" : ""}
                    aria-selected={selectionKind === "audio"}
                    disabled={!audioTrack[0]}
                    onClick={() => {
                      selectAudioClip();
                      setTimelineTime(tlTimeRef.current, {
                        syncSelection: false,
                      });
                    }}
                  >
                    音频
                  </button>
                  <button
                    type="button"
                    role="tab"
                    className={selectionKind === "text" ? "on" : ""}
                    aria-selected={selectionKind === "text"}
                    disabled={!textTrack.length}
                    onClick={() => {
                      const at = textTrack.findIndex(
                        (t) =>
                          tlTimeRef.current >= t.start &&
                          tlTimeRef.current < t.end,
                      );
                      const idx = at >= 0 ? at : (selectedTextIdx ?? 0);
                      selectTextClip(idx);
                      setTimelineTime(
                        textTrack[idx]?.start ?? tlTimeRef.current,
                        { syncSelection: false },
                      );
                    }}
                  >
                    文本
                  </button>
                </div>

                {selectionKind === "video" && selectedClip ? (
                  <div className="ve-prop-panels">
                    <p
                      className="ve-prop-file"
                      title={
                        assets.find((a) => a.asset_id === selectedClip.asset_id)
                          ?.filename
                      }
                    >
                      {assets.find((a) => a.asset_id === selectedClip.asset_id)
                        ?.filename || selectedClip.asset_id}
                    </p>
                    <details className="ve-prop-section" open>
                      <summary>裁剪</summary>
                      <div className="ve-prop-section__body">
                        {(() => {
                          const asset = assets.find(
                            (a) => a.asset_id === selectedClip.asset_id,
                          );
                          const durMax = Math.max(
                            0.1,
                            Number(asset?.duration_sec || trimOut || 10),
                          );
                          return (
                            <>
                              <PropRow
                                label="入点"
                                value={trimIn}
                                min={0}
                                max={Math.max(0, trimOut - 0.1)}
                                step={0.1}
                                suffix="s"
                                onChange={(v) => {
                                  const next = roundSec(v);
                                  setTrimIn(next);
                                  updateSelectedClip({ in: next });
                                }}
                              />
                              <PropRow
                                label="出点"
                                value={trimOut}
                                min={Math.min(trimIn + 0.1, durMax)}
                                max={durMax}
                                step={0.1}
                                suffix="s"
                                onChange={(v) => {
                                  const next = roundSec(v);
                                  setTrimOut(next);
                                  updateSelectedClip({ out: next });
                                }}
                              />
                              <div className="ve-prop-meta">
                                片段时长{" "}
                                {fmtTimecode(Math.max(0, trimOut - trimIn))}
                              </div>
                            </>
                          );
                        })()}
                      </div>
                    </details>
                  </div>
                ) : null}

                {selectionKind === "audio" && selectedAudioClip ? (
                  <div className="ve-prop-panels">
                    <p
                      className="ve-prop-file"
                      title={
                        assets.find(
                          (a) => a.asset_id === selectedAudioClip.asset_id,
                        )?.filename
                      }
                    >
                      {assets.find(
                        (a) => a.asset_id === selectedAudioClip.asset_id,
                      )?.filename || selectedAudioClip.asset_id}
                    </p>
                    <details className="ve-prop-section" open>
                      <summary>基础</summary>
                      <div className="ve-prop-section__body">
                        <PropRow
                          label="音量"
                          value={Number(selectedAudioClip.volume ?? bgmVolume)}
                          min={0}
                          max={1}
                          step={0.05}
                          onChange={(v) =>
                            updateSelectedAudio({ volume: roundSec(v, 2) })
                          }
                        />
                      </div>
                    </details>
                    <details className="ve-prop-section" open>
                      <summary>裁剪</summary>
                      <div className="ve-prop-section__body">
                        {(() => {
                          const asset = assets.find(
                            (a) => a.asset_id === selectedAudioClip.asset_id,
                          );
                          const durMax = Math.max(
                            0.1,
                            Number(
                              asset?.duration_sec ||
                                selectedAudioClip.out ||
                                10,
                            ),
                          );
                          return (
                            <>
                              <PropRow
                                label="入点"
                                value={selectedAudioClip.in}
                                min={0}
                                max={Math.max(0, selectedAudioClip.out - 0.1)}
                                step={0.1}
                                suffix="s"
                                onChange={(v) =>
                                  updateSelectedAudio({ in: roundSec(v) })
                                }
                              />
                              <PropRow
                                label="出点"
                                value={selectedAudioClip.out}
                                min={Math.min(
                                  selectedAudioClip.in + 0.1,
                                  durMax,
                                )}
                                max={durMax}
                                step={0.1}
                                suffix="s"
                                onChange={(v) =>
                                  updateSelectedAudio({ out: roundSec(v) })
                                }
                              />
                            </>
                          );
                        })()}
                      </div>
                    </details>
                  </div>
                ) : null}

                {selectionKind === "text" && selectedText ? (
                  <div className="ve-prop-panels">
                    <details className="ve-prop-section" open>
                      <summary>基础</summary>
                      <div className="ve-prop-section__body">
                        <label className="ve-field">
                          文案
                          <input
                            value={selectedText.text}
                            onChange={(e) =>
                              updateSelectedText({ text: e.target.value })
                            }
                          />
                        </label>
                      </div>
                    </details>
                    <details className="ve-prop-section" open>
                      <summary>位置</summary>
                      <div className="ve-prop-section__body">
                        <PropRow
                          label="水平"
                          value={Math.round((selectedText.x ?? 0.5) * 100)}
                          min={0}
                          max={100}
                          step={1}
                          suffix="%"
                          onChange={(v) =>
                            updateSelectedText({ x: clamp(v, 0, 100) / 100 })
                          }
                        />
                        <PropRow
                          label="垂直"
                          value={Math.round((selectedText.y ?? 0.85) * 100)}
                          min={0}
                          max={100}
                          step={1}
                          suffix="%"
                          onChange={(v) =>
                            updateSelectedText({ y: clamp(v, 0, 100) / 100 })
                          }
                        />
                      </div>
                    </details>
                    <details className="ve-prop-section" open>
                      <summary>时间</summary>
                      <div className="ve-prop-section__body">
                        <PropRow
                          label="开始"
                          value={selectedText.start}
                          min={0}
                          max={Math.max(0, selectedText.end - 0.1)}
                          step={0.1}
                          suffix="s"
                          onChange={(v) =>
                            updateSelectedText({ start: roundSec(v) })
                          }
                        />
                        <PropRow
                          label="结束"
                          value={selectedText.end}
                          min={selectedText.start + 0.1}
                          max={Math.max(
                            selectedText.start + 0.1,
                            timelineTotal || selectedText.end || 10,
                          )}
                          step={0.1}
                          suffix="s"
                          onChange={(v) =>
                            updateSelectedText({ end: roundSec(v) })
                          }
                        />
                      </div>
                    </details>
                  </div>
                ) : null}
              </>
            )}

            <div className="ve-inspector-actions">
              {selectionKind !== "none" ? (
                <button
                  type="button"
                  className="ve-btn ghost"
                  onClick={clearTlSelection}
                >
                  取消选中
                </button>
              ) : null}
              <button
                type="button"
                className="ve-btn ghost"
                onClick={() =>
                  void persistNow().then(() => showToolbarTip("编辑已保存"))
                }
              >
                保存工程
              </button>
              {job?.status === "success" && job.job_id ? (
                <a
                  className="ve-btn primary"
                  href={videoEditApi.downloadUrl(job.job_id)}
                  download
                >
                  下载成片
                </a>
              ) : null}
            </div>
          </aside>
        </div>

        <div
          className="ve-resizer ve-resizer-y"
          title="拖动调节时间线高度"
          onPointerDown={(e) => beginLayoutResize("timeline", e)}
          onPointerMove={onLayoutResizeMove}
          onPointerUp={endLayoutResize}
          onPointerCancel={endLayoutResize}
        />

        <section className="ve-panel ve-timeline">
          <div className="ve-tl-toolbar">
            <div className="ve-row">
              <button
                type="button"
                className="ve-btn ghost"
                onClick={undoTimeline}
                disabled={!canUndo}
                title="⌘Z / Ctrl+Z"
              >
                撤回
              </button>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={splitAtPlayhead}
                disabled={!videoTrack.length}
              >
                拆分
              </button>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={trimLeftAtPlayhead}
                disabled={!videoTrack.length}
              >
                裁掉左侧
              </button>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={trimRightAtPlayhead}
                disabled={!videoTrack.length}
              >
                裁掉右侧
              </button>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={removeSelectedClip}
                disabled={
                  selectedClipIdx == null &&
                  selectedTextIdx == null &&
                  !selectedAudio
                }
              >
                删除
              </button>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={() => moveSelected(-1)}
                disabled={selectedClipIdx == null}
              >
                左移
              </button>
              <button
                type="button"
                className="ve-btn ghost"
                onClick={() => moveSelected(1)}
                disabled={selectedClipIdx == null}
              >
                右移
              </button>
            </div>
            <div className="ve-tl-toolbar-meta">
              <span className="ve-chip">指针 {fmtTimecode(tlTime)}</span>
              {tlHit ? (
                <span className="ve-chip">源 {fmtTimecode(tlHit.sourceT)}</span>
              ) : null}
              <label className="ve-zoom">
                缩放
                <input
                  type="range"
                  min={0.5}
                  max={3}
                  step={0.1}
                  value={zoom}
                  onChange={(e) => setZoom(Number(e.target.value))}
                />
              </label>
            </div>
          </div>
          <p className="ve-hint ve-tl-hint">
            空格播放 · ⌘B 分割 · Delete 删除 · Esc 取消选中 · 拖片段边缘裁剪 ·
            ⌘Z 撤回
          </p>

          <div className="ve-tl-body">
            <div className="ve-tl-labels">
              <div aria-hidden="true" />
              <div>视频</div>
              <div>音频</div>
              <div>文本</div>
            </div>
            <div className="ve-tl-scroll" ref={tlScrollRef}>
              <div
                ref={tlCanvasRef}
                className="ve-tl-canvas"
                style={{ width: tlWidth }}
                onPointerDown={onTlPointerDown}
                onPointerMove={onTlPointerMove}
                onPointerUp={onTlPointerUp}
                onPointerCancel={onTlPointerUp}
              >
                <div className="ve-tl-ruler">
                  {Array.from({
                    length: Math.max(1, Math.ceil(timelineTotal) + 1),
                  }).map((_, i) => (
                    <span key={i} style={{ left: TL_GUTTER + i * pxPerSec }}>
                      {fmtDur(i)}
                    </span>
                  ))}
                </div>
                <div
                  className="ve-track"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={onTrackDrop}
                >
                  {!videoTrack.length ? (
                    <div className="ve-track-ph">
                      将左侧视频拖到这里，或导入后自动添加
                    </div>
                  ) : (
                    (() => {
                      let cursor = 0;
                      return videoTrack.map((c, idx) => {
                        const dur = Math.max(0.1, c.out - c.in);
                        const tlStart = cursor;
                        const left = TL_GUTTER + tlStart * pxPerSec;
                        cursor += dur;
                        const a = assets.find((x) => x.asset_id === c.asset_id);
                        return (
                          <div
                            key={`${c.asset_id}-${idx}`}
                            role="button"
                            tabIndex={0}
                            className={`ve-block is-video has-frames ${selectedClipIdx === idx ? "on" : ""}`}
                            style={{
                              left,
                              width: Math.max(40, dur * pxPerSec),
                            }}
                            title={a?.filename || c.asset_id}
                            onPointerDown={(ev) => ev.stopPropagation()}
                            onClick={(ev) => {
                              ev.stopPropagation();
                              selectVideoClip(idx, c.asset_id);
                              const localX = ev.nativeEvent.offsetX;
                              const localT = Math.min(
                                dur,
                                Math.max(0, localX / pxPerSec),
                              );
                              setTimelineTime(tlStart + localT);
                            }}
                            onKeyDown={(ev) => {
                              if (ev.key === "Enter" || ev.key === " ") {
                                ev.preventDefault();
                                selectVideoClip(idx, c.asset_id);
                              }
                            }}
                          >
                            <ClipFilmstrip
                              assetId={c.asset_id}
                              tin={c.in}
                              tout={c.out}
                              widthPx={Math.max(40, dur * pxPerSec)}
                              label={a?.filename || c.asset_id}
                            />
                            {selectedClipIdx === idx ? (
                              <>
                                <span
                                  className="ve-block-edge left"
                                  onPointerDown={(ev) =>
                                    beginEdgeDrag(
                                      ev,
                                      "video",
                                      "in",
                                      idx,
                                      c.in,
                                      c.out,
                                    )
                                  }
                                />
                                <span
                                  className="ve-block-edge right"
                                  onPointerDown={(ev) =>
                                    beginEdgeDrag(
                                      ev,
                                      "video",
                                      "out",
                                      idx,
                                      c.in,
                                      c.out,
                                    )
                                  }
                                />
                              </>
                            ) : null}
                          </div>
                        );
                      });
                    })()
                  )}
                </div>
                <div
                  className="ve-track is-audio"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={onTrackDrop}
                >
                  {audioTrack[0] ? (
                    <div
                      role="button"
                      tabIndex={0}
                      className={`ve-block is-audio ${selectedAudio ? "on" : ""}`}
                      style={{
                        left: TL_GUTTER,
                        width: Math.max(
                          28,
                          Math.max(0.1, audioTrack[0].out - audioTrack[0].in) *
                            pxPerSec,
                        ),
                      }}
                      onPointerDown={(ev) => ev.stopPropagation()}
                      onClick={(ev) => {
                        ev.stopPropagation();
                        selectAudioClip();
                        setTimelineTime(0, { syncSelection: false });
                      }}
                      onKeyDown={(ev) => {
                        if (ev.key === "Enter" || ev.key === " ") {
                          ev.preventDefault();
                          selectAudioClip();
                        }
                      }}
                    >
                      {assets.find((a) => a.asset_id === audioTrack[0].asset_id)
                        ?.filename || "BGM"}
                      {selectedAudio ? (
                        <>
                          <span
                            className="ve-block-edge left"
                            onPointerDown={(ev) =>
                              beginEdgeDrag(
                                ev,
                                "audio",
                                "in",
                                0,
                                audioTrack[0].in,
                                audioTrack[0].out,
                              )
                            }
                          />
                          <span
                            className="ve-block-edge right"
                            onPointerDown={(ev) =>
                              beginEdgeDrag(
                                ev,
                                "audio",
                                "out",
                                0,
                                audioTrack[0].in,
                                audioTrack[0].out,
                              )
                            }
                          />
                        </>
                      ) : null}
                    </div>
                  ) : (
                    <div className="ve-track-ph soft">拖入音频设为 BGM</div>
                  )}
                </div>
                <div className="ve-track is-text">
                  {textTrack.length ? (
                    textTrack.map((t, i) => (
                      <div
                        key={`${t.text}-${i}`}
                        role="button"
                        tabIndex={0}
                        className={`ve-block is-text ${selectedTextIdx === i ? "on" : ""}`}
                        style={{
                          left: TL_GUTTER + t.start * pxPerSec,
                          width: Math.max(
                            28,
                            Math.max(0.1, t.end - t.start) * pxPerSec,
                          ),
                        }}
                        title={t.text}
                        onPointerDown={(ev) => ev.stopPropagation()}
                        onClick={(ev) => {
                          ev.stopPropagation();
                          selectTextClip(i);
                          setTimelineTime(t.start, { syncSelection: false });
                        }}
                        onKeyDown={(ev) => {
                          if (ev.key === "Enter" || ev.key === " ") {
                            ev.preventDefault();
                            selectTextClip(i);
                            setTimelineTime(t.start, { syncSelection: false });
                          }
                        }}
                      >
                        {t.text}
                        {selectedTextIdx === i ? (
                          <>
                            <span
                              className="ve-block-edge left"
                              onPointerDown={(ev) =>
                                beginEdgeDrag(
                                  ev,
                                  "text",
                                  "in",
                                  i,
                                  t.start,
                                  t.end,
                                )
                              }
                            />
                            <span
                              className="ve-block-edge right"
                              onPointerDown={(ev) =>
                                beginEdgeDrag(
                                  ev,
                                  "text",
                                  "out",
                                  i,
                                  t.start,
                                  t.end,
                                )
                              }
                            />
                          </>
                        ) : null}
                      </div>
                    ))
                  ) : (
                    <div className="ve-track-ph soft">在「文本」页添加字幕</div>
                  )}
                </div>

                <div
                  ref={playheadElRef}
                  className="ve-playhead"
                  aria-hidden="true"
                >
                  <div
                    className="ve-playhead-head"
                    title="拖动时间指针"
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      beginTlScrub(e);
                    }}
                  />
                  <div className="ve-playhead-line" />
                </div>
              </div>
            </div>
          </div>
        </section>
        {dramaImportOpen ? (
          <div
            className="ve-modal-backdrop"
            onMouseDown={() => setDramaImportOpen(false)}
          >
            <section
              className="ve-modal ve-drama-import"
              onMouseDown={(e) => e.stopPropagation()}
            >
              <header className="ve-modal__head">
                <div><h2>导入项目文件素材</h2></div>
                <button
                  className="ve-btn"
                  onClick={() => setDramaImportOpen(false)}
                >
                  关闭
                </button>
              </header>
              <div className="ve-drama-projects">
                {dramaSources.map((source) => (
                  <button
                    key={source.project_id}
                    className={dramaSourceId === source.project_id ? "on" : ""}
                    onClick={() => {
                      setDramaSourceId(source.project_id);
                      setDramaSelected([]);
                    }}
                  >
                    <b>{source.project_name}</b>
                    <span>
                      {
                        source.resources.filter((r) => r.kind === "episode")
                          .length
                      }{" "}
                      个视频
                    </span>
                  </button>
                ))}
              </div>
              <div className="ve-drama-resources">
                {(() => {
                  const source = dramaSources.find(
                    (item) => item.project_id === dramaSourceId,
                  );
                  const videos =
                    source?.resources.filter(
                      (item) => item.kind === "episode",
                    ) || [];
                  return videos.length ? (
                    videos.map((item) => {
                      const checked = dramaSelected.includes(item.filename);
                      return (
                        <article
                          key={item.resource_id}
                          className={checked ? "on" : ""}
                        >
                          <video
                            src={videoEditApi.dramaResourceUrl(
                              dramaSourceId,
                              item.filename,
                            )}
                            controls
                            preload="metadata"
                          />
                          <button
                            className="ve-resource-check"
                            aria-label={`选择 ${item.filename}`}
                            onClick={() =>
                              setDramaSelected((old) =>
                                checked
                                  ? old.filter((name) => name !== item.filename)
                                  : [...old, item.filename],
                              )
                            }
                          >
                            {checked ? "✓" : ""}
                          </button>
                          <footer>
                            <b>{item.filename}</b>
                            <span>
                              {item.episode
                                ? `第 ${item.episode} 集`
                                : "视频素材"}
                            </span>
                          </footer>
                        </article>
                      );
                    })
                  ) : (
                    <p className="ve-hint">该项目还没有上传可用的视频资源</p>
                  );
                })()}
              </div>
              <footer className="ve-drama-confirm">
                <span>已选择 {dramaSelected.length} 个视频</span>
                <button
                  className="ve-btn primary"
                  disabled={!dramaSelected.length || uploading}
                  onClick={() => void confirmDramaImport()}
                >
                  {uploading ? "导入中…" : "确认导入"}
                </button>
              </footer>
            </section>
          </div>
        ) : null}
      </div>
    </div>
  );
}
