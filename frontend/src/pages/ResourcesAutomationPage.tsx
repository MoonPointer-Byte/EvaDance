import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api/client';
import CategoryIcon from '../components/CategoryIcon';
import SectionHeader from '../components/SectionHeader';
import { ResourceBreadcrumb } from '../components/ResourceBits';

interface AutomationModule {
  code: string;
  name: string;
  description: string;
  route_path: string;
  date_count: number;
  dates: Array<{ date: string; session_count: number; file_count: number }>;
}

export default function ResourcesAutomationPage() {
  const navigate = useNavigate();
  const [modules, setModules] = useState<AutomationModule[]>([]);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    api.resources
      .automation()
      .then((res) => setModules(res.modules || []))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return modules;
    return modules.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        m.description.toLowerCase().includes(q) ||
        m.code.toLowerCase().includes(q)
    );
  }, [modules, query]);

  return (
    <>
      <ResourceBreadcrumb
        items={[
          { label: '资源', to: '/resources' },
          { label: '自动化执行资源' },
        ]}
      />
      <SectionHeader
        title="自动化执行资源"
        description="按自动化模块查看留痕，例如优化师分配"
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder="搜索自动化模块…"
      />
      {error && <div className="alert alert-error">{error}</div>}
      <div className="card-grid">
        {filtered.map((m) => (
          <button
            key={m.code}
            type="button"
            className="module-card"
            onClick={() => navigate(m.route_path)}
          >
            <div className="module-card__top">
              <div className="module-card__icon">
                <CategoryIcon category="automation" />
              </div>
              <span className="module-card__badge ready">{m.date_count} 天</span>
            </div>
            <div className="module-card__title">{m.name}</div>
            <div className="module-card__desc">{m.description}</div>
            <div className="module-card__action">按日期查看 →</div>
          </button>
        ))}
      </div>
      {!error && filtered.length === 0 && <p className="meta">暂无自动化留痕</p>}
    </>
  );
}
