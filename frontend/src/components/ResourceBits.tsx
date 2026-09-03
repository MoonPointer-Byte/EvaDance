import { Link } from 'react-router-dom';
import SectionHeader from './SectionHeader';

export function ResourceBreadcrumb({ items }: { items: Array<{ label: string; to?: string }> }) {
  return (
    <nav className="resource-breadcrumb" aria-label="面包屑">
      {items.map((item, index) => (
        <span key={`${item.label}-${index}`} className="resource-breadcrumb__item">
          {index > 0 && <span className="resource-breadcrumb__sep">/</span>}
          {item.to ? <Link to={item.to}>{item.label}</Link> : <span>{item.label}</span>}
        </span>
      ))}
    </nav>
  );
}

export function ResourceFileList({
  files,
}: {
  files: Array<{ name: string; path: string; size_kb?: number; mtime?: string | null }>;
}) {
  if (!files.length) {
    return <p className="meta">暂无文件</p>;
  }
  return (
    <div className="resource-file-list">
      {files.map((file) => (
        <div className="resource-file-item" key={file.path}>
          <div>
            <div className="resource-item__title">{file.name}</div>
            <div className="resource-item__desc">
              {file.size_kb != null ? `${file.size_kb} KB` : ''}
              {file.mtime ? ` · ${file.mtime}` : ''}
            </div>
          </div>
          <a className="btn btn-ghost" href={`/api/files/download/${encodeURIComponent(file.path)}`}>
            下载
          </a>
        </div>
      ))}
    </div>
  );
}

export { SectionHeader };
