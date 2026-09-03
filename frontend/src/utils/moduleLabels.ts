const STORAGE_KEY = 'evadance.moduleLabels';

type LabelMap = Record<string, string>;

function readLabels(): LabelMap {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as LabelMap;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function writeLabels(map: LabelMap) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
}

/** 读取某模块的自定义显示名；无则返回 null */
export function getModuleLabel(code: string): string | null {
  const v = readLabels()[code];
  return typeof v === 'string' && v.trim() ? v.trim() : null;
}

/** 保存自定义显示名；空字符串则恢复默认 */
export function setModuleLabel(code: string, name: string) {
  const map = readLabels();
  const trimmed = name.trim();
  if (!trimmed) delete map[code];
  else map[code] = trimmed;
  writeLabels(map);
  window.dispatchEvent(new CustomEvent('evadance:module-labels'));
}

export function subscribeModuleLabels(onChange: () => void) {
  const handler = () => onChange();
  window.addEventListener('evadance:module-labels', handler);
  window.addEventListener('storage', handler);
  return () => {
    window.removeEventListener('evadance:module-labels', handler);
    window.removeEventListener('storage', handler);
  };
}

