import { useEffect, useState, type KeyboardEvent, type MouseEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ModuleItem } from '../api/client';
import {
  getModuleLabel,
  setModuleLabel,
  subscribeModuleLabels,
} from '../utils/moduleLabels';
import CategoryIcon from './CategoryIcon';

const STATUS_LABEL: Record<string, string> = {
  ready: '稳定',
  beta: 'Beta',
  new: 'New',
  test: '测试',
};

export default function ModuleCard({ item }: { item: ModuleItem }) {
  const navigate = useNavigate();
  const [customName, setCustomName] = useState<string | null>(() => getModuleLabel(item.code));
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(item.name);

  useEffect(() => {
    return subscribeModuleLabels(() => setCustomName(getModuleLabel(item.code)));
  }, [item.code]);

  const displayName = customName || item.name;

  function startEdit(e: MouseEvent) {
    e.preventDefault();
    e.stopPropagation();
    setDraft(displayName);
    setEditing(true);
  }

  function commit() {
    const next = draft.trim();
    if (next && next !== item.name) setModuleLabel(item.code, next);
    else setModuleLabel(item.code, '');
    setCustomName(getModuleLabel(item.code));
    setEditing(false);
  }

  function cancel() {
    setDraft(displayName);
    setEditing(false);
  }

  return (
    <button
      type="button"
      className="module-card"
      onClick={() => {
        if (!editing) navigate(item.allowed ? item.route_path : `/access/request?permission=${encodeURIComponent(item.permission_code)}&module=${encodeURIComponent(displayName)}&return=${encodeURIComponent(item.route_path)}`);
      }}
    >
      <div className="module-card__top">
        <div className="module-card__icon">
          <CategoryIcon category={item.category} />
        </div>
        <span className={`module-card__badge ${item.allowed ? item.status : 'locked'}`}>
          {item.allowed ? STATUS_LABEL[item.status] || item.status : '需申请权限'}
        </span>
      </div>

      {editing ? (
        <input
          className="module-card__title-input"
          value={draft}
          autoFocus
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commit();
            }
            if (e.key === 'Escape') {
              e.preventDefault();
              cancel();
            }
          }}
          aria-label="编辑模块名称"
        />
      ) : (
        <div className="module-card__title-row">
          <div className="module-card__title">{displayName}</div>
          <span
            className="module-card__edit"
            role="button"
            tabIndex={0}
            title="编辑名称"
            onClick={startEdit}
            onKeyDown={(e: KeyboardEvent) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                startEdit(e as unknown as MouseEvent);
              }
            }}
          >
            编辑
          </span>
        </div>
      )}

      <div className="module-card__desc">{item.description}</div>
      <div className="module-card__action">{item.allowed ? '进入 →' : '申请权限 →'}</div>
    </button>
  );
}
