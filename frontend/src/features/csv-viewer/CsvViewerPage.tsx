import { useEffect, useState } from 'react';
import {
  csvViewerApi,
  type CsvFileItem,
  type CsvPreviewResult,
} from '../../api/csvViewer';
import SettingsNavLink from '../module-settings/SettingsNavLink';
import '../module-settings/module-settings.css';
import './csv-viewer.css';

export default function CsvViewerPage() {
  const [files, setFiles] = useState<CsvFileItem[]>([]);
  const [preview, setPreview] = useState<CsvPreviewResult | null>(null);
  const [selectedPath, setSelectedPath] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState('');
  const [maxRows, setMaxRows] = useState(200);

  async function refresh() {
    const m = await csvViewerApi.meta();
    setFiles(m.files || []);
    setMaxRows(Number(m.max_preview_rows || 200));
  }

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
  }, []);

  async function onUpload(file: File | null) {
    if (!file) return;
    setLoading(true);
    setError('');
    setSummary('');
    try {
      const r = await csvViewerApi.previewUpload(file, { max_rows: maxRows });
      setPreview(r);
      setSelectedPath('');
      setSummary(
        `${r.filename || file.name} · 共 ${r.row_count ?? 0} 行，预览 ${r.preview_count ?? 0} 行`,
      );
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : '预览失败');
    } finally {
      setLoading(false);
    }
  }

  async function openPath(path: string) {
    setLoading(true);
    setError('');
    setSummary('');
    setSelectedPath(path);
    try {
      const r = await csvViewerApi.previewPath({ path, max_rows: maxRows });
      setPreview(r);
      setSummary(`${path} · 共 ${r.row_count ?? 0} 行，预览 ${r.preview_count ?? 0} 行`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '预览失败');
    } finally {
      setLoading(false);
    }
  }

  const columns = preview?.columns || [];
  const rows = preview?.rows || [];

  return (
    <main className="cv-page">
      <header className="cv-hero">
        <div>
          <div className="ap-title-row">
            <h1>CSV 预览器</h1>
            <SettingsNavLink to="/tools/csv-viewer/settings" />
          </div>
          <p className="cv-sub">上传或选择 data/ 下的 CSV / TSV，在线查看表头与行数据</p>
        </div>
      </header>

      {(error || summary) && (
        <div className={`cv-flash ${error ? 'is-err' : 'is-ok'}`}>{error || summary}</div>
      )}

      <section className="cv-block">
        <div className="cv-block-top">
          <div>
            <h2>打开文件</h2>
            <p>上传会写入资源中心留痕；从列表打开仅预览不复制</p>
          </div>
          <label className="cv-upload">
            <input
              type="file"
              accept=".csv,.tsv,.txt,text/csv"
              disabled={loading}
              onChange={(e) => onUpload(e.target.files?.[0] || null)}
            />
            {loading ? '解析中…' : '上传 CSV'}
          </label>
        </div>

        <div className="cv-file-list">
          {files.map((f) => (
            <button
              key={f.path}
              type="button"
              className={`cv-file${selectedPath === f.path ? ' is-on' : ''}`}
              onClick={() => openPath(f.path)}
              disabled={loading}
            >
              <strong>{f.name || f.path}</strong>
              <span>
                {f.path}
                {f.mtime ? ` · ${f.mtime}` : ''}
                {f.size != null ? ` · ${(f.size / 1024).toFixed(1)} KB` : ''}
              </span>
            </button>
          ))}
          {!files.length && <p className="cv-empty">data/ 下暂无 CSV，可先上传一份</p>}
        </div>
      </section>

      <section className="cv-block">
        <div className="cv-block-top">
          <div>
            <h2>预览</h2>
            <p>
              {preview
                ? `${preview.filename || '—'} · 分隔符 ${JSON.stringify(preview.delimiter || ',')}${
                    preview.truncated ? ' · 已截断' : ''
                  }`
                : '选择或上传后显示表格'}
            </p>
          </div>
        </div>
        {columns.length ? (
          <div className="cv-table-wrap">
            <table>
              <thead>
                <tr>
                  {columns.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, i) => (
                  <tr key={i}>
                    {columns.map((c) => (
                      <td key={c}>{row[c] ?? ''}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="cv-empty">还没有预览内容</p>
        )}
      </section>
    </main>
  );
}
