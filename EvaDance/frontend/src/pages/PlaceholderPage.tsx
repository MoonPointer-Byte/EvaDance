import { Link } from 'react-router-dom';

export default function PlaceholderPage({
  title,
}: {
  title: string;
  description?: string;
}) {
  return (
    <>
      <div className="section-header">
        <h2 className="section-header__title">{title}</h2>
      </div>
      <div className="panel">
        <p className="meta">该模块已在平台目录中预留，后续迭代接入。</p>
        <div className="btn-row" style={{ marginTop: 16 }}>
          <Link className="btn btn-ghost" to="/">
            返回介绍
          </Link>
        </div>
      </div>
    </>
  );
}
