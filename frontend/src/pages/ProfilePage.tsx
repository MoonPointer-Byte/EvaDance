import { useState } from 'react';
import SectionHeader from '../components/SectionHeader';

export default function ProfilePage() {
  const [query, setQuery] = useState('');
  const q = query.trim().toLowerCase();

  const rows = [
    { label: '当前状态', value: '开放模式（auth disabled）' },
    { label: '显示名', value: '开放访客' },
    { label: '权限', value: '全部功能可用' },
    {
      label: '说明',
      value: '数据库中的用户 / 角色 / 权限表已设计，后续接入登录后再启用校验。',
    },
  ].filter(
    (row) =>
      !q ||
      row.label.toLowerCase().includes(q) ||
      row.value.toLowerCase().includes(q)
  );

  return (
    <>
      <SectionHeader
        title="个人中心"
        description="前期开放模式：暂不校验用户身份与权限"
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder="搜索个人中心信息…"
      />
      <div className="panel">
        {rows.map((row) => (
          <div className="meta" key={row.label} style={{ marginTop: row.label === '当前状态' ? 0 : 8 }}>
            {row.label}：{row.value}
          </div>
        ))}
        {rows.length === 0 && <div className="meta">没有匹配内容</div>}
      </div>
    </>
  );
}
