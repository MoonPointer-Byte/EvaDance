import { useCallback, useEffect, useMemo, useState, type MouseEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { videoEditApi, type VideoEditProject } from '../../api/videoEdit';
import SectionHeader from '../../components/SectionHeader';
import './video-edit.css';

function statusBadge(status?: string) {
  const s = (status || 'draft').toLowerCase();
  if (s === 'exported' || s === 'success') return { cls: 'ready', label: '已导出' };
  if (s === 'failed') return { cls: 'error', label: '失败' };
  return { cls: 'new', label: '草稿' };
}

function formatStamp(p: VideoEditProject) {
  return p.updated_at || p.created_at || '未记录时间';
}

export default function VideoEditProjectsPage() {
  const navigate = useNavigate();
  const [items, setItems] = useState<VideoEditProject[]>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await videoEditApi.listProjects(100);
      setItems(res.items || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载工程列表失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter((p) => {
      const title = (p.title || '').toLowerCase();
      const id = (p.project_id || '').toLowerCase();
      return title.includes(q) || id.includes(q);
    });
  }, [items, query]);

  async function onCreate() {
    setBusyId('create');
    setError('');
    try {
      const p = await videoEditApi.createProject({ title: `工程 ${new Date().toLocaleString()}` });
      navigate(`/tools/video-edit/${encodeURIComponent(p.project_id)}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建工程失败');
      setBusyId('');
    }
  }

  async function onDelete(e: MouseEvent, projectId: string, title?: string) {
    e.preventDefault();
    e.stopPropagation();
    const label = title || projectId;
    if (!window.confirm(`确定删除工程「${label}」？素材也会一并删除，且不可恢复。`)) return;
    setBusyId(projectId);
    setError('');
    try {
      await videoEditApi.deleteProject(projectId);
      setItems((prev) => prev.filter((p) => p.project_id !== projectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : '删除失败');
    } finally {
      setBusyId('');
    }
  }

  return (
    <>
      <SectionHeader
        title="视频剪辑"
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder="搜索工程…"
      />

      {error ? (
        <div className="alert alert-error">
          {error}{' '}
          <button className="btn btn-primary" type="button" onClick={() => void load()}>
            重新加载
          </button>
        </div>
      ) : null}

      <div className="card-grid">
        <button
          type="button"
          className="module-card ve-hub-create"
          disabled={Boolean(busyId)}
          onClick={() => void onCreate()}
        >
          <div className="module-card__top">
            <div className="module-card__icon" aria-hidden>
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
              </svg>
            </div>
            <span className="module-card__badge new">新建</span>
          </div>
          <div className="module-card__title">{busyId === 'create' ? '创建中…' : '新建工程'}</div>
          <div className="module-card__desc">从空白时间线开始，导入素材后即可剪辑导出。</div>
          <div className="module-card__action">开始 →</div>
        </button>

        {filtered.map((p) => {
          const badge = statusBadge(p.status);
          const deleting = busyId === p.project_id;
          const clips = typeof p.clip_count === 'number' ? p.clip_count : 0;
          return (
            <button
              key={p.project_id}
              type="button"
              className="module-card"
              disabled={Boolean(busyId)}
              onClick={() => navigate(`/tools/video-edit/${encodeURIComponent(p.project_id)}`)}
            >
              <div className="module-card__top">
                <div className="module-card__icon" aria-hidden>
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                    <rect x="3" y="5" width="18" height="14" rx="2.5" stroke="currentColor" strokeWidth="1.8" />
                    <path d="M10 9.5v5l4.5-2.5L10 9.5z" fill="currentColor" />
                  </svg>
                </div>
                <span className={`module-card__badge ${badge.cls}`}>{badge.label}</span>
              </div>

              <div className="module-card__title-row">
                <div className="module-card__title">{p.title || p.project_id}</div>
                <span
                  className="module-card__edit"
                  role="button"
                  tabIndex={0}
                  title="删除工程"
                  onClick={(e) => void onDelete(e, p.project_id, p.title)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      void onDelete(e as unknown as MouseEvent, p.project_id, p.title);
                    }
                  }}
                >
                  {deleting ? '删除中…' : '删除'}
                </span>
              </div>

              <div className="module-card__desc">
                {formatStamp(p)}
                <br />
                {clips} 段视频 · 点开继续时间线编辑
              </div>
              <div className="module-card__action">进入剪辑 →</div>
            </button>
          );
        })}
      </div>

      {loading && items.length === 0 ? <p className="meta">正在加载工程列表…</p> : null}
      {!loading && !error && !filtered.length && query.trim() ? <p className="meta">没有匹配的工程</p> : null}
    </>
  );
}
