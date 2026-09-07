import { useEffect, useMemo, useState } from 'react';
import ModuleCard from '../components/ModuleCard';
import SectionHeader from '../components/SectionHeader';
import { useCatalogModules } from '../hooks/useCatalogModules';
import { getModuleLabel, subscribeModuleLabels } from '../utils/moduleLabels';

export default function AutomationPage() {
  const { modules, loading, error, reload } = useCatalogModules('automation');
  const [query, setQuery] = useState('');
  const [labelTick, setLabelTick] = useState(0);

  useEffect(() => subscribeModuleLabels(() => setLabelTick((n) => n + 1)), []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return modules;
    return modules.filter((m) => {
      const name = (getModuleLabel(m.code) || m.name).toLowerCase();
      return (
        name.includes(q) ||
        m.description.toLowerCase().includes(q) ||
        m.code.toLowerCase().includes(q)
      );
    });
  }, [modules, query, labelTick]);

  return (
    <>
      <SectionHeader
        title="自动化"
        description="定时任务、数据流水线与规则引擎"
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder="搜索自动化功能…"
      />
      <div className="card-grid">
        {filtered.map((m) => (
          <ModuleCard key={m.code} item={m} />
        ))}
      </div>
      {loading && modules.length === 0 && <p className="meta">正在加载自动化目录…</p>}
      {error && (
        <div className="alert alert-error">
          {error}{' '}
          <button className="btn btn-primary" type="button" onClick={() => void reload()}>
            重新加载
          </button>
        </div>
      )}
      {!loading && !error && filtered.length === 0 && <p className="meta">没有匹配的自动化模块</p>}
    </>
  );
}
