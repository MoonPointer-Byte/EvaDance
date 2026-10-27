import { useState } from 'react';
import { Link } from 'react-router-dom';
import XmpCentralCatalogPage from './XmpCentralCatalogPage';
import XmpManualSyncPage from './XmpManualSyncPage';
import './xmp-central.css';

/** One approved XMP module with three visible functions; no admin-only UI. */
export default function XmpCreativePage() {
  const [tab, setTab] = useState<'catalog' | 'sync'>('catalog');
  return (
    <main className="xmp-module">
      <header className="xmp-module-head">
        <div><h1>XMP 创意视频</h1><p className="xmp-module-intro">公司中央素材查询、按需同步和模块配置</p></div>
      </header>
      <nav className="xmp-module-tabs" aria-label="XMP功能导航">
        <button type="button" aria-selected={tab === 'catalog'} onClick={() => setTab('catalog')}>中央素材查询</button>
        <button type="button" aria-selected={tab === 'sync'} onClick={() => setTab('sync')}>手动补同步</button>
        <Link to="/tools/xmp-creative/settings">模块配置</Link>
      </nav>
      {tab === 'catalog' ? <XmpCentralCatalogPage /> :
        <section aria-label="手动补同步"><p className="xmp-central-note">仅在新上传素材尚未出现在中央索引时使用。此功能调用 XMP 官方 API，可能需要较长时间。</p><XmpManualSyncPage /></section>}
    </main>
  );
}
