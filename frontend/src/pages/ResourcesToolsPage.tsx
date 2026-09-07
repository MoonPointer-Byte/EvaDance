import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import CategoryIcon from '../components/CategoryIcon';
import SectionHeader from '../components/SectionHeader';
import { ResourceBreadcrumb, ResourceFileList } from '../components/ResourceBits';

interface ToolSource {
  code: string;
  name: string;
  description: string;
  route_path: string;
  file_count: number;
  dates: Array<{ date: string; file_count: number; files?: Array<{ name: string; path: string; size_kb?: number; mtime?: string | null }> }>;
}

export default function ResourcesToolsPage() {
  const { source, date } = useParams();
  const navigate = useNavigate();
  const [sources, setSources] = useState<ToolSource[]>([]);
  const [current, setCurrent] = useState<ToolSource | null>(null);
  const [dayFiles, setDayFiles] = useState<Array<{ name: string; path: string; size_kb?: number; mtime?: string | null }>>([]);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    setError('');
    if (source && date) {
      api.resources
        .toolBySourceDate(source, date)
        .then((res) => {
          setDayFiles(res.files || []);
          setCurrent({
            code: res.source,
            name: res.name,
            description: '',
            route_path: `/resources/tools/${res.source}`,
            file_count: res.file_count || (res.files || []).length,
            dates: [],
          });
          setSources([]);
        })
        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
        .finally(() => setLoading(false));
    } else if (source) {
      api.resources
        .toolBySource(source)
        .then((res) => {
          setCurrent(res);
          setDayFiles([]);
          setSources([]);
        })
        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
        .finally(() => setLoading(false));
    } else {
      api.resources
        .tools()
        .then((res) => {
          setSources(res.sources || []);
          setCurrent(null);
          setDayFiles([]);
        })
        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
        .finally(() => setLoading(false));
    }
  }, [source, date]);

  const filteredSources = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return sources;
    return sources.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.code.toLowerCase().includes(q)
    );
  }, [sources, query]);

  const filteredDates = useMemo(() => {
    const dates = current?.dates || [];
    const q = query.trim().toLowerCase();
    if (!q) return dates;
    return dates.filter((d) => d.date.includes(q));
  }, [current, query]);

  const filteredFiles = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return dayFiles;
    return dayFiles.filter((f) => f.name.toLowerCase().includes(q));
  }, [dayFiles, query]);

  const title = date
    ? `${current?.name || source} · ${date}`
    : source
      ? current?.name || source
      : '工具执行资源';

  return (
    <>
      <ResourceBreadcrumb
        items={[
          { label: '资源', to: '/resources' },
          { label: '工具执行资源', to: source ? '/resources/tools' : undefined },
          ...(source
            ? [{ label: current?.name || source, to: date ? `/resources/tools/${source}` : undefined }]
            : []),
          ...(date ? [{ label: date }] : []),
        ]}
      />
      <SectionHeader
        title={title}
        description={
          date
            ? '该日期下的工具落盘文件'
            : source
              ? '按日期查看该工具的执行留痕'
              : 'BI / 飞书等工具抓取后的资源归档'
        }
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder="搜索…"
      />
      {error && <div className="alert alert-error">{error}</div>}
      {loading && <p className="meta">加载中…</p>}

      {!loading && !source && (
        <div className="card-grid">
          {filteredSources.map((s) => (
            <button
              key={s.code}
              type="button"
              className="module-card"
              onClick={() => navigate(s.route_path)}
            >
              <div className="module-card__top">
              <div className="module-card__icon">
                <CategoryIcon category="tools" />
              </div>
                <span className="module-card__badge ready">{s.file_count} 文件</span>
              </div>
              <div className="module-card__title">{s.name}</div>
              <div className="module-card__desc">{s.description}</div>
              <div className="module-card__action">按日期查看 →</div>
            </button>
          ))}
          {filteredSources.length === 0 && <p className="meta">暂无工具留痕</p>}
        </div>
      )}

      {!loading && source && !date && current && (
        <div className="resource-list">
          {filteredDates.map((item) => (
            <button
              key={item.date}
              type="button"
              className="resource-item resource-item--clickable"
              onClick={() => navigate(`/resources/tools/${source}/${item.date}`)}
            >
              <div>
                <div className="resource-item__title">{item.date}</div>
                <div className="resource-item__desc">{item.file_count} 个文件</div>
              </div>
              <span className="meta">进入 →</span>
            </button>
          ))}
          {filteredDates.length === 0 && <p className="meta">暂无日期归档</p>}
        </div>
      )}

      {!loading && source && date && (
        <div className="panel">
          <ResourceFileList files={filteredFiles} />
        </div>
      )}
    </>
  );
}
