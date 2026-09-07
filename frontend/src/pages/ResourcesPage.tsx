import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import CategoryIcon from '../components/CategoryIcon';
import SectionHeader from '../components/SectionHeader';

const HUB = [
  {
    code: 'automation',
    title: '自动化执行资源',
    desc: '分配、推送、调度等自动化流程产生的会话留痕，按模块与日期归档',
    path: '/resources/automation',
  },
  {
    code: 'tools',
    title: '工具执行资源',
    desc: 'BI / 飞书 / 数据分析 / CSV 等工具运行后的落盘文件，按工具与日期查看',
    path: '/resources/tools',
  },
];

export default function ResourcesPage() {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return HUB;
    return HUB.filter(
      (item) =>
        item.title.toLowerCase().includes(q) || item.desc.toLowerCase().includes(q),
    );
  }, [query]);

  return (
    <>
      <SectionHeader
        title="资源"
        description="执行留痕归档：自动化与工具产出文件"
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder="搜索资源分类…"
      />
      <div className="card-grid">
        {items.map((item) => (
          <button
            key={item.code}
            type="button"
            className="module-card"
            onClick={() => navigate(item.path)}
          >
            <div className="module-card__top">
              <div className="module-card__icon">
                <CategoryIcon category={item.code} />
              </div>
              <span className="module-card__badge ready">归档</span>
            </div>
            <div className="module-card__title">{item.title}</div>
            <div className="module-card__desc">{item.desc}</div>
            <div className="module-card__action">进入 →</div>
          </button>
        ))}
      </div>
    </>
  );
}
