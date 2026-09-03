import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, type ModuleItem } from '../api/client';
import ModuleCard from '../components/ModuleCard';
import SectionHeader from '../components/SectionHeader';
import { getModuleLabel, subscribeModuleLabels } from '../utils/moduleLabels';

export default function AutomationPage() {
  const [modules, setModules] = useState<ModuleItem[]>([]);
  const [query, setQuery] = useState('');
  const [labelTick, setLabelTick] = useState(0);
  const [catalogError, setCatalogError] = useState('');

  const loadModules = useCallback(() => {
    setCatalogError('');
    api.catalog
      .modules('automation')
      .then((res) => setModules(res.items))
      .catch(() => {
        setModules([]);
        setCatalogError('功能目录加载失败，请确认 EvaDance 后端已启动。');
      });
  }, []);

  useEffect(() => {
    loadModules();
  }, [loadModules]);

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
      {catalogError && (
        <div className="alert alert-error">
          {catalogError}{' '}
          <button className="btn btn-primary" type="button" onClick={loadModules}>
            重新加载
          </button>
        </div>
      )}
      {!catalogError && filtered.length === 0 && <p className="meta">没有匹配的自动化模块</p>}
    </>
  );
}
