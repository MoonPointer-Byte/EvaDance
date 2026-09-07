import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { csvViewerApi } from '../../api/csvViewer';
import ModuleSettingsLayout from '../module-settings/ModuleSettingsLayout';

export default function CsvViewerSettingsPage() {
  const [maxRows, setMaxRows] = useState(200);
  const [encoding, setEncoding] = useState('utf-8-sig');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  async function refresh() {
    const s = await csvViewerApi.getSettings();
    setMaxRows(Number(s.max_preview_rows || 200));
    setEncoding(s.default_encoding || 'utf-8-sig');
  }

  useEffect(() => {
    refresh().catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, []);

  async function save() {
    setLoading(true);
    setBanner(null);
    try {
      await csvViewerApi.updateSettings({
        max_preview_rows: maxRows,
        default_encoding: encoding.trim(),
      });
      await refresh();
      setBanner({ type: 'ok', text: '模块配置已保存' });
    } catch (e) {
      setBanner({ type: 'err', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setLoading(false);
    }
  }

  return (
    <ModuleSettingsLayout
      areaLabel="Tools · Settings"
      title="CSV 预览器 · 配置"
      description="默认预览行数与编码。操作页上传 / 打开文件时会沿用这些默认值。"
      backTo="/tools/csv-viewer"
      backLabel="返回 CSV 预览"
      banner={banner}
      footer={
        <>
          <Link className="ms-btn ms-btn--ghost" to="/tools/csv-viewer">
            取消
          </Link>
          <button type="button" className="ms-btn" onClick={save} disabled={loading}>
            {loading ? '保存中…' : '保存配置'}
          </button>
        </>
      }
    >
      <div className="ms-grid">
        <div className="ms-row">
          <label htmlFor="cv-max-rows">默认预览行数</label>
          <input
            id="cv-max-rows"
            type="number"
            min={10}
            max={2000}
            value={maxRows}
            onChange={(e) => setMaxRows(Number(e.target.value))}
          />
        </div>
        <div className="ms-row">
          <label htmlFor="cv-encoding">默认编码</label>
          <select
            id="cv-encoding"
            value={encoding}
            onChange={(e) => setEncoding(e.target.value)}
          >
            <option value="utf-8-sig">utf-8-sig（Excel 常用）</option>
            <option value="utf-8">utf-8</option>
            <option value="gb18030">gb18030</option>
            <option value="gbk">gbk</option>
          </select>
        </div>
      </div>
    </ModuleSettingsLayout>
  );
}
