import { useEffect, useState } from 'react';
import { api } from '../../api/client';

interface FileGroup {
  folder: string;
  label?: string;
  run_no?: number;
  assignment_date?: string;
  count: number;
  files: string[];
  total_size_kb: number;
  meta?: {
    summary?: string;
    input_fingerprint?: string;
    strategy?: string;
    writeback?: unknown;
  };
}

interface AssignmentFilesPanelProps {
  refreshKey?: string | number;
}

export default function AssignmentFilesPanel({ refreshKey }: AssignmentFilesPanelProps) {
  const [sessions, setSessions] = useState<FileGroup[]>([]);
  const [message, setMessage] = useState<{ type: string; text: string } | null>(null);
  const [loading, setLoading] = useState(false);

  const load = () => {
    setLoading(true);
    api.files.listAssignments()
      .then(setSessions)
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load();
  }, [refreshKey]);

  const handleDelete = async (path: string) => {
    try {
      await api.files.delete(path);
      setMessage({ type: 'success', text: '已删除' });
      load();
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '删除失败' });
    }
  };

  const handleDeleteFolder = async (folder: string) => {
    try {
      await api.files.deleteFolder('assignment', folder);
      setMessage({ type: 'success', text: '已删除整个分配文件夹' });
      load();
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '删除失败' });
    }
  };

  return (
    <div>
      {message && <div className={`alert alert-${message.type}`}>{message.text}</div>}

      {loading && sessions.length === 0 ? (
        <p className="meta">加载中...</p>
      ) : sessions.length === 0 ? (
        <p className="meta">暂无分配记录，执行分析后自动生成。</p>
      ) : (
        sessions.map((group) => (
          <div key={group.folder} className="card" style={{ marginBottom: 12 }}>
            <h3 className="card-title" style={{ fontSize: 15 }}>
              {group.label || group.folder}
              <span className="file-meta">
                {' '}· {group.count} 个文件 · {group.total_size_kb} KB
              </span>
            </h3>
            {group.meta?.summary && (
              <p className="section-desc meta">{group.meta.summary}</p>
            )}
            {group.meta?.input_fingerprint && (
              <p className="section-desc meta">输入指纹：{group.meta.input_fingerprint}</p>
            )}
            <div className="btn-group" style={{ marginBottom: 12 }}>
              <button
                type="button"
                className="btn-danger"
                style={{ padding: '4px 12px', fontSize: 12 }}
                onClick={() => handleDeleteFolder(group.folder)}
              >
                删除本文件夹
              </button>
            </div>
            <div className="table-wrap">
              <table>
                <thead><tr><th>文件名</th><th>操作</th></tr></thead>
                <tbody>
                  {(group.files || []).map((f: string) => (
                    <tr key={f}>
                      <td>{f.split('/').pop()}</td>
                      <td>
                        <a href={api.files.downloadUrl(f)} download style={{ marginRight: 12, fontSize: 13 }}>下载</a>
                        <button
                          type="button"
                          className="btn-danger"
                          style={{ padding: '3px 10px', fontSize: 12 }}
                          onClick={() => handleDelete(f)}
                        >
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
