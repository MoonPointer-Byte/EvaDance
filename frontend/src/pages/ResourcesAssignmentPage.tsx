import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import SectionHeader from '../components/SectionHeader';
import { ResourceBreadcrumb, ResourceFileList } from '../components/ResourceBits';

interface SessionItem {
  folder: string;
  label?: string;
  run_no?: number;
  count?: number;
  total_size_kb?: number;
  meta?: { summary?: string };
  files: Array<{ name: string; path: string; size_kb?: number; mtime?: string | null }>;
}

interface DateBucket {
  date: string;
  session_count: number;
  file_count: number;
  sessions: SessionItem[];
}

export default function ResourcesAssignmentPage() {
  const { date } = useParams();
  const navigate = useNavigate();
  const [dates, setDates] = useState<DateBucket[]>([]);
  const [detail, setDetail] = useState<DateBucket | null>(null);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    setError('');
    if (date) {
      api.resources
        .assignmentByDate(date)
        .then((res) => {
          setDetail(res as DateBucket);
          setDates([]);
        })
        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
        .finally(() => setLoading(false));
    } else {
      api.resources
        .assignment()
        .then((res) => {
          setDates(res.dates || []);
          setDetail(null);
        })
        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
        .finally(() => setLoading(false));
    }
  }, [date]);

  const filteredDates = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return dates;
    return dates.filter((d) => d.date.includes(q));
  }, [dates, query]);

  const filteredSessions = useMemo(() => {
    if (!detail) return [];
    const q = query.trim().toLowerCase();
    if (!q) return detail.sessions || [];
    return (detail.sessions || []).filter(
      (s) =>
        (s.folder || '').toLowerCase().includes(q) ||
        (s.label || '').toLowerCase().includes(q) ||
        (s.meta?.summary || '').toLowerCase().includes(q)
    );
  }, [detail, query]);

  return (
    <>
      <ResourceBreadcrumb
        items={[
          { label: '资源', to: '/resources' },
          { label: '自动化执行资源', to: '/resources/automation' },
          { label: '优化师分配', to: date ? '/resources/automation/assignment' : undefined },
          ...(date ? [{ label: date }] : []),
        ]}
      />
      <SectionHeader
        title={date ? `优化师分配 · ${date}` : '优化师分配'}
        description={
          date
            ? '该日期下的分配会话与留痕文件'
            : '按分配日期查看历次执行留痕'
        }
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder={date ? '搜索会话…' : '搜索日期…'}
      />
      {error && <div className="alert alert-error">{error}</div>}
      {loading && <p className="meta">加载中…</p>}

      {!loading && !date && (
        <div className="resource-list">
          {filteredDates.map((item) => (
            <button
              key={item.date}
              type="button"
              className="resource-item resource-item--clickable"
              onClick={() => navigate(`/resources/automation/assignment/${item.date}`)}
            >
              <div>
                <div className="resource-item__title">{item.date}</div>
                <div className="resource-item__desc">
                  {item.session_count} 次分配 · {item.file_count} 个文件
                </div>
              </div>
              <span className="meta">进入 →</span>
            </button>
          ))}
          {filteredDates.length === 0 && <p className="meta">暂无分配留痕</p>}
        </div>
      )}

      {!loading && date && detail && (
        <div className="resource-session-stack">
          {filteredSessions.map((session) => (
            <div className="panel" key={session.folder} style={{ marginBottom: 14 }}>
              <div className="resource-item__title">
                {session.label || session.folder}
                {session.run_no != null ? `（第 ${session.run_no} 次）` : ''}
              </div>
              {session.meta?.summary && (
                <div className="resource-item__desc" style={{ marginTop: 6 }}>
                  {session.meta.summary}
                </div>
              )}
              <div className="meta" style={{ margin: '10px 0' }}>
                {session.count ?? session.files.length} 个文件
                {session.total_size_kb != null ? ` · ${session.total_size_kb} KB` : ''}
              </div>
              <ResourceFileList files={session.files || []} />
            </div>
          ))}
          {filteredSessions.length === 0 && <p className="meta">该日期下暂无会话</p>}
        </div>
      )}
    </>
  );
}
