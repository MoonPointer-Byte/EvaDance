import { useEffect, useRef, useState } from 'react';
import './report-output-folder.css';

type OutputInfo = {
  directory: string;
  configured: boolean;
  available: boolean;
  date_folder: string;
};

async function localReportRequest<T>(path: string, method = 'GET', data?: object): Promise<T> {
  const response = await fetch(`/api/tools/video-review/local-report-output${path}`, {
    method,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    ...(data ? { body: JSON.stringify(data) } : {}),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof result.detail === 'string' ? result.detail : `请求失败（HTTP ${response.status}）`);
  }
  return result as T;
}

/** Compact, local-only setting in the XMP catalog action bar. */
export default function ReportOutputFolderSetting() {
  const [info, setInfo] = useState<OutputInfo | null>(null);
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const helpContainer = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    void localReportRequest<OutputInfo>('')
      .then((value) => {
        if (!alive) return;
        setInfo(value);
        setSelected(value.directory);
      })
      .catch((err: Error) => {
        if (alive) setError(err.message);
      });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!helpOpen) return;
    const handleOutside = (event: PointerEvent) => {
      if (!helpContainer.current?.contains(event.target as Node)) setHelpOpen(false);
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setHelpOpen(false);
    };
    document.addEventListener('pointerdown', handleOutside);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('pointerdown', handleOutside);
      document.removeEventListener('keydown', handleKey);
    };
  }, [helpOpen]);

  async function choose() {
    setBusy(true);
    setMessage('');
    setError('');
    try {
      const data = await localReportRequest<{ cancelled: boolean; directory?: string }>('/choose', 'POST');
      if (!data.cancelled && data.directory) setSelected(data.directory);
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法打开系统文件夹选择窗口');
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!selected.trim()) { setError('请先选择一个文件夹'); return; }
    setBusy(true);
    setMessage('');
    setError('');
    try {
      const updated = await localReportRequest<OutputInfo>('', 'PUT', { directory: selected.trim() });
      setInfo(updated);
      setSelected(updated.directory);
      setMessage('已保存，后续勾选自动归档的新报告将按日期存入此目录');
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败');
    } finally {
      setBusy(false);
    }
  }

  const dirty = Boolean(selected && selected !== info?.directory);
  const pieces = selected.replace(/\/$/, '').split('/').filter(Boolean);
  const display = selected ? (pieces[pieces.length - 1] || selected) : '未设置';

  return (
    <section className="report-output-config" aria-label="审核报告输出位置">
      <div className="report-output-config__inline">
        <div className="report-output-config__label">
          <span>审核报告输出位置</span>
          <div className="report-output-config__help-anchor" ref={helpContainer}>
            <button
              type="button"
              className="report-output-config__help-button"
              aria-label="查看报告输出位置说明"
              aria-haspopup="dialog"
              aria-expanded={helpOpen}
              aria-controls="report-output-help-panel"
              onClick={() => setHelpOpen((current) => !current)}
            >?</button>
            {helpOpen && (
              <div className="report-output-config__popover" id="report-output-help-panel" role="dialog" aria-label="报告输出位置说明">
                <strong>报告输出说明</strong>
                <p>这里设置的是当前 EVA 后端所在电脑的本地目录，不受 Edge 下载位置或“每次下载询问”设置影响。</p>
                <p>选择文件夹后点击「保存」。在审核插件中勾选「审核完成后自动保存到 EVA 指定目录」，新审核任务结束时会自动复制报告至日期子文件夹，如 <code>2026-10-28/</code>。</p>
                <p>EVA 内部原始报告始终保留。目录不可用时不会删除原件；远程访问其他电脑的 EVA 时，不能修改该电脑的本地目录。</p>
                <span className="report-output-config__dismiss">点击空白处或按 Esc 关闭</span>
              </div>
            )}
          </div>
        </div>
        <span className="report-output-config__path" title={selected || '尚未选择报告输出目录'}>
          {display}{dirty ? ' · 待保存' : ''}
        </span>
        <button type="button" className="report-output-config__action" disabled={busy} onClick={() => void choose()}>
          {busy ? '处理中…' : '选择'}
        </button>
        <button type="button" className="report-output-config__action report-output-config__save" disabled={busy || !dirty} onClick={() => void save()}>
          保存
        </button>
      </div>
      {info?.configured && !info.available && !error && (
        <p className="report-output-config__feedback is-error" role="alert">目录不可访问，请重新选择</p>
      )}
      {message && <p className="report-output-config__feedback is-ok" role="status">{message}</p>}
      {error && <p className="report-output-config__feedback is-error" role="alert">{error}</p>}
    </section>
  );
}
