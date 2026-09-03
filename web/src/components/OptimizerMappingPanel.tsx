import { useEffect, useState } from 'react';
import { api } from '../api/client';

interface MappingRow {
  bi_code: string;
  display_name: string;
  open_id: string;
}

interface FeishuUser {
  open_id: string;
  name: string;
  email?: string;
  department?: string;
}

export default function OptimizerMappingPanel() {
  const [rows, setRows] = useState<MappingRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ type: string; text: string } | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<FeishuUser[]>([]);
  const [activeRow, setActiveRow] = useState<number | null>(null);
  const [searching, setSearching] = useState(false);

  const loadMappings = async () => {
    setLoading(true);
    try {
      const [mappingRes, codesRes] = await Promise.all([
        api.assignment.optimizerMappings.list(),
        api.assignment.optimizerMappings.listBiCodes(),
      ]);
      const mappings = mappingRes.mappings || {};
      const codes = new Set([
        ...Object.keys(mappings),
        ...(codesRes.codes || []),
      ]);
      setRows(
        Array.from(codes)
          .sort()
          .map((code) => ({
            bi_code: code,
            display_name: mappings[code]?.display_name || '',
            open_id: mappings[code]?.open_id || '',
          }))
      );
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '加载失败' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadMappings();
  }, []);

  const updateRow = (index: number, patch: Partial<MappingRow>) => {
    setRows((prev) =>
      prev.map((row, i) => (i === index ? { ...row, ...patch } : row))
    );
  };

  const addRow = () => {
    setRows((prev) => [...prev, { bi_code: '', display_name: '', open_id: '' }]);
  };

  const removeRow = (index: number) => {
    setRows((prev) => prev.filter((_, i) => i !== index));
  };

  const handleSave = async () => {
    setSaving(true);
    setMessage(null);
    try {
      const mappings: Record<string, { display_name: string; open_id: string }> = {};
      for (const row of rows) {
        const code = row.bi_code.trim();
        if (!code) continue;
        mappings[code] = {
          display_name: row.display_name.trim() || code,
          open_id: row.open_id.trim(),
        };
      }
      await api.assignment.optimizerMappings.save(mappings);
      setMessage({ type: 'success', text: '映射已保存，回填飞书时将按 open_id @ 对应人员' });
      await loadMappings();
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '保存失败' });
    } finally {
      setSaving(false);
    }
  };

  const handleSearchUsers = async (rowIndex: number) => {
    const query = searchQuery.trim();
    if (!query) {
      setMessage({ type: 'error', text: '请输入姓名或邮箱搜索飞书用户' });
      return;
    }
    setSearching(true);
    setActiveRow(rowIndex);
    setMessage(null);
    try {
      const result = await api.assignment.optimizerMappings.searchUsers(query);
      setSearchResults(result.users || []);
      if (!result.users?.length) {
        setMessage({ type: 'info', text: '未找到匹配用户，请更换关键词' });
      }
    } catch (e: unknown) {
      setMessage({ type: 'error', text: e instanceof Error ? e.message : '搜索失败' });
    } finally {
      setSearching(false);
    }
  };

  const pickUser = (rowIndex: number, user: FeishuUser) => {
    updateRow(rowIndex, {
      display_name: user.name,
      open_id: user.open_id,
    });
    setSearchResults([]);
    setActiveRow(null);
    setSearchQuery('');
  };

  return (
    <div>
      {message && <div className={`alert alert-${message.type}`}>{message.text}</div>}

      <div className="btn-group" style={{ marginBottom: 12 }}>
        <button type="button" className="btn-secondary" onClick={addRow}>添加映射</button>
        <button type="button" className="btn-primary" onClick={handleSave} disabled={saving || loading}>
          {saving ? '保存中...' : '保存映射'}
        </button>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>BI 缩写</th>
              <th>显示姓名</th>
              <th>飞书 open_id</th>
              <th>搜索绑定</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={`${row.bi_code}-${index}`}>
                <td>
                  <input
                    value={row.bi_code}
                    onChange={(e) => updateRow(index, { bi_code: e.target.value })}
                    placeholder="如 SXW"
                  />
                </td>
                <td>
                  <input
                    value={row.display_name}
                    onChange={(e) => updateRow(index, { display_name: e.target.value })}
                    placeholder="真实姓名"
                  />
                </td>
                <td>
                  <input
                    value={row.open_id}
                    onChange={(e) => updateRow(index, { open_id: e.target.value })}
                    placeholder="ou_xxx"
                    className="meta"
                  />
                </td>
                <td>
                  <div className="form-row" style={{ gap: 8, alignItems: 'center' }}>
                    <input
                      value={activeRow === index ? searchQuery : ''}
                      onChange={(e) => {
                        setActiveRow(index);
                        setSearchQuery(e.target.value);
                      }}
                      placeholder="搜索飞书用户"
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') handleSearchUsers(index);
                      }}
                    />
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => handleSearchUsers(index)}
                      disabled={searching}
                    >
                      搜索
                    </button>
                  </div>
                  {activeRow === index && searchResults.length > 0 && (
                    <div className="search-results">
                      {searchResults.map((user) => (
                        <button
                          key={user.open_id}
                          type="button"
                          className="search-result-item"
                          onClick={() => pickUser(index, user)}
                        >
                          <div>{user.name}</div>
                          <div className="meta">{user.email || user.department || user.open_id}</div>
                        </button>
                      ))}
                    </div>
                  )}
                </td>
                <td>
                  <button type="button" className="link-btn" onClick={() => removeRow(index)}>
                    删除
                  </button>
                </td>
              </tr>
            ))}
            {!loading && rows.length === 0 && (
              <tr>
                <td colSpan={5} className="meta">暂无映射，点击「添加映射」或执行分析后补充 BI 缩写</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
