import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import {
  dramaWorkbenchApi as api,
  type DramaProject,
  type Output,
  type RuleLibrary,
} from "../../api/dramaWorkbench";
import { videoEditApi } from "../../api/videoEdit";
import "./drama-workbench.css";

type Tab = "projects" | "configuration" | "rules" | "outputs";
const STATUS: Record<string, string> = {
  material_pending: "待上传物料",
  episodes_uploaded: "剧集已上传",
  materials_ready: "物料已就绪",
  editing: "等待剪辑",
  completed: "已完成",
  failed: "处理失败",
};
const fmtSize = (n = 0) =>
  n < 1024 * 1024
    ? `${(n / 1024).toFixed(1)} KB`
    : `${(n / 1024 / 1024).toFixed(1)} MB`;

function GlassSelect({
  value,
  placeholder,
  options,
  onChange,
}: {
  value: string | number;
  placeholder: string;
  options: Array<{ value: string | number; label: string; meta?: string }>;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const selected = options.find(
    (option) => String(option.value) === String(value),
  );
  return (
    <div className={`dw-select ${open ? "is-open" : ""}`}>
      <button
        type="button"
        className="dw-select-trigger"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span>{selected?.label || placeholder}</span>
        <i>⌄</i>
      </button>
      {open && (
        <div className="dw-select-menu" role="listbox">
          {!value && (
            <button
              type="button"
              className="is-placeholder"
              onClick={() => {
                onChange("");
                setOpen(false);
              }}
            >
              {placeholder}
            </button>
          )}
          {options.map((option) => (
            <button
              type="button"
              role="option"
              aria-selected={String(option.value) === String(value)}
              key={option.value}
              onClick={() => {
                onChange(String(option.value));
                setOpen(false);
              }}
            >
              <span>{option.label}</span>
              {option.meta && <small>{option.meta}</small>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function DramaWorkbenchPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<Tab>("projects");
  const [projects, setProjects] = useState<DramaProject[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selected, setSelected] = useState<DramaProject | null>(null);
  const [libraries, setLibraries] = useState<RuleLibrary[]>([]);
  const [editingLibrary, setEditingLibrary] = useState<RuleLibrary | null>(
    null,
  );
  const [outputs, setOutputs] = useState<Output[]>([]);
  const [query, setQuery] = useState("");
  const [projectPage, setProjectPage] = useState(1);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({
    drama_id: "",
    drama_name: "",
    asset_code: "",
  });
  const [clip, setClip] = useState({
    material_size: "9:16",
    rule_library_id: 0,
    material_count: 30,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadProjects = async () =>
    setProjects((await api.projects(query)).items);
  const loadLibraries = async () => {
    const items = (await api.libraries()).items;
    setLibraries(items);
    setClip((old) => ({
      ...old,
      rule_library_id: old.rule_library_id || items[0]?.id || 0,
    }));
  };
  const loadOutputs = async () => setOutputs((await api.outputs()).items);
  const loadProject = async (id: number) => {
    setSelectedId(id);
    setSelected((await api.project(id)).project);
  };

  useEffect(() => {
    void Promise.all([loadProjects(), loadLibraries(), loadOutputs()]).catch(
      (e) => setError(e.message),
    );
  }, []);
  useEffect(() => {
    if (selectedId && tab === "configuration")
      void loadProject(selectedId).catch((e) => setError(e.message));
  }, [selectedId, tab]);

  const filtered = useMemo(
    () =>
      projects.filter(
        (p) =>
          !query.trim() ||
          p.project_name.toLowerCase().includes(query.toLowerCase()),
      ),
    [projects, query],
  );
  const projectPageCount = Math.max(1, Math.ceil(filtered.length / 10));
  const visibleProjects = filtered.slice((projectPage - 1) * 10, projectPage * 10);
  useEffect(() => { setProjectPage(1); }, [query]);
  useEffect(() => { if (projectPage > projectPageCount) setProjectPage(projectPageCount); }, [projectPage, projectPageCount]);

  async function createProject(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const project = (await api.createProject(form)).project;
      setShowCreate(false);
      setForm({ drama_id: "", drama_name: "", asset_code: "" });
      await loadProjects();
      await openConfig(project.id);
      setNotice("项目创建成功，请继续上传物料");
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  }
  async function openConfig(id: number) {
    await loadProject(id);
    setTab("configuration");
  }
  function openOutputs(id: number) {
    setSelectedId(id);
    setTab("outputs");
  }
  async function upload(kind: "episodes" | "subtitles", file?: File) {
    if (!selectedId || !file) return;
    setBusy(true);
    setError("");
    try {
      setSelected((await api.upload(selectedId, kind, file)).project);
      await loadProjects();
      setNotice(
        kind === "episodes" ? "剧集 ZIP 已校验并上传" : "字幕 ZIP 已校验并上传",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setBusy(false);
    }
  }
  async function generateSubtitles() {
    if (!selectedId) return;
    setBusy(true);
    try {
      setSelected((await api.generateSubtitles(selectedId)).project);
      await loadProjects();
      setNotice("字幕生成任务已登记，等待字幕执行器处理");
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }
  async function openVideoEditor() {
    if (!selected) return;
    setBusy(true);
    setError("");
    try {
      const [w, h] = clip.material_size.split(":").map(Number);
      const landscape = w > h;
      const project = await videoEditApi.openDramaProject(selected.id, {
        title: selected.project_name,
        width: landscape ? 1920 : 1080,
        height: landscape ? 1080 : 1920,
      });
      navigate(
        `/tools/video-edit/${encodeURIComponent(project.project_id)}?dramaProject=${selected.id}`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建剪辑工程失败");
    } finally {
      setBusy(false);
    }
  }
  async function saveRules() {
    if (!editingLibrary) return;
    setBusy(true);
    try {
      const saved = (await api.saveLibrary(editingLibrary)).library;
      setEditingLibrary(saved);
      await loadLibraries();
      setNotice("规则库已保存，匹配顺序为强度 5 → 1");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dw-shell">
      <header className="dw-header">
        <div>
          <h1>短剧管理平台</h1>
        </div>
        <div className="dw-summary">
          <b>{projects.length}</b>
          <span>项目总数</span>
        </div>
      </header>
      <nav className="dw-tabs">
        {(
          [
            ["projects", "项目管理"],
            ["configuration", "剧集配置"],
            ["rules", "规则库管理"],
            ["outputs", "成片管理"],
          ] as [Tab, string][]
        ).map(([key, label], index) => (
          <button
            key={key}
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
          >
            <i>0{index + 1}</i>
            {label}
          </button>
        ))}
      </nav>
      {(error || notice) && (
        <div className={`dw-alert ${error ? "error" : "success"}`}>
          {error || notice}
          <button
            onClick={() => {
              setError("");
              setNotice("");
            }}
          >
            ×
          </button>
        </div>
      )}

      {tab === "projects" && (
        <section className="dw-panel">
          <div className="dw-toolbar">
            <div>
              <h2>项目管理</h2>
            </div>
            <div className="dw-toolbar-actions">
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索项目…"
              />
              <button
                className="dw-primary"
                onClick={() => setShowCreate(true)}
              >
                ＋ 新建项目
              </button>
            </div>
          </div>
          <div className="dw-table-viewport">
            <div className="dw-table-wrap">
              <table>
              <thead>
                <tr>
                  <th>项目名称</th>
                  <th>创建人</th>
                  <th>创建日期</th>
                  <th>完成进度</th>
                  <th>剧集配置</th>
                  <th>成片</th>
                </tr>
              </thead>
              <tbody>
                {visibleProjects.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <strong>{p.project_name}</strong>
                      <small>{STATUS[p.status] || p.status}</small>
                    </td>
                    <td>{p.creator_name}</td>
                    <td>{new Date(p.created_at).toLocaleDateString()}</td>
                    <td>
                      <div className="dw-progress">
                        <span style={{ width: `${p.progress}%` }} />
                      </div>
                      <small>{p.progress}%</small>
                    </td>
                    <td>
                      <button
                        className="dw-link"
                        onClick={() => void openConfig(p.id)}
                      >
                        进入配置 →
                      </button>
                    </td>
                    <td>
                      <button
                        className="dw-link"
                        onClick={() => openOutputs(p.id)}
                      >
                        查看成片 →
                      </button>
                    </td>
                  </tr>
                ))}
                {!filtered.length && (
                  <tr>
                    <td colSpan={6} className="dw-empty">
                      还没有项目，点击“新建项目”开始
                    </td>
                  </tr>
                )}
              </tbody>
              </table>
            </div>
          </div>
          {projectPageCount > 1 && <div className="dw-pagination"><button aria-label="上一页" disabled={projectPage === 1} onClick={() => setProjectPage((page) => page - 1)}>‹</button><button aria-label="下一页" disabled={projectPage === projectPageCount} onClick={() => setProjectPage((page) => page + 1)}>›</button></div>}
        </section>
      )}

      {tab === "configuration" && (
        <section className="dw-config-grid">
          <div className="dw-panel dw-project-picker">
            <h2>选择项目</h2>
            <GlassSelect
              value={selectedId || ""}
              placeholder="请选择项目"
              options={projects.map((p) => ({
                value: p.id,
                label: p.project_name,
                meta: STATUS[p.status] || p.status,
              }))}
              onChange={(value) => {
                if (value) void loadProject(Number(value));
              }}
            />
            {selected && (
              <div className="dw-project-facts">
                <span>
                  剧集 <b>{selected.episode_count || 0}</b>
                </span>
                <span>
                  进度 <b>{selected.progress}%</b>
                </span>
                <span>
                  状态 <b>{STATUS[selected.status] || selected.status}</b>
                </span>
              </div>
            )}
          </div>
          <div className="dw-panel">
            <div className="dw-step-title">
              <span>01</span>
              <div>
                <h2>物料准备</h2>
              </div>
            </div>
            <div className="dw-upload-grid">
              <label className="dw-drop">
                <b>剧集文件 ZIP</b>
                <span>
                  {selected?.uploads?.find((u) => u.kind === "episodes")
                    ?.original_name || "选择包含视频剧集的 ZIP"}
                </span>
                <input
                  type="file"
                  accept=".zip"
                  disabled={!selectedId || busy}
                  onChange={(e) => void upload("episodes", e.target.files?.[0])}
                />
                <em>
                  {selected?.episode_count
                    ? `剧集已上传 · ${selected.episode_count} 集`
                    : "点击选择文件"}
                </em>
              </label>
              <label className="dw-drop">
                <b>SRT 字幕 ZIP</b>
                <span>
                  {selected?.uploads?.find((u) => u.kind === "subtitles")
                    ?.original_name || "可选；未上传时自动生成"}
                </span>
                <input
                  type="file"
                  accept=".zip"
                  disabled={!selectedId || busy}
                  onChange={(e) =>
                    void upload("subtitles", e.target.files?.[0])
                  }
                />
                <em>
                  {selected?.subtitle_status === "uploaded"
                    ? "字幕已上传"
                    : selected?.subtitle_status === "generated"
                      ? "字幕已生成"
                      : selected?.subtitle_status === "generating"
                        ? "字幕生成中"
                        : "点击选择文件"}
                </em>
              </label>
            </div>
          </div>
          <div className="dw-panel">
            <div className="dw-step-title">
              <span>02</span>
              <div>
                <h2>剪辑配置</h2>
              </div>
            </div>
            <div className="dw-form-grid">
              <label>
                素材尺寸
                <GlassSelect
                  value={clip.material_size}
                  placeholder="选择尺寸"
                  options={["9:16", "16:9", "1:1", "4:5"].map((v) => ({
                    value: v,
                    label: v,
                  }))}
                  onChange={(value) =>
                    setClip({ ...clip, material_size: value })
                  }
                />
              </label>
              <label>
                规则库
                <GlassSelect
                  value={clip.rule_library_id}
                  placeholder="选择规则库"
                  options={libraries.map((l) => ({
                    value: l.id,
                    label: `规则库${l.slot_no} · ${l.name}`,
                    meta: "强度 5 → 1",
                  }))}
                  onChange={(value) =>
                    setClip({ ...clip, rule_library_id: Number(value) })
                  }
                />
              </label>
              <label>
                素材数量
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={clip.material_count}
                  onChange={(e) =>
                    setClip({ ...clip, material_count: Number(e.target.value) })
                  }
                />
              </label>
            </div>
            {selected?.latest_job && (
              <p className="dw-job">
                最新任务 #{selected.latest_job.id} ·{" "}
                {selected.latest_job.message}
              </p>
            )}
          </div>
          <div className="dw-auto-edit">
            <h3>选择剪辑工具</h3>
            <div className="dw-flow-tools">
              <button
                className="dw-flow-tool"
                disabled={!selectedId || busy}
                onClick={() => void openVideoEditor()}
              >
                <b>视频剪辑工具</b>
                <span>新建对应工程并进入剪辑</span>
              </button>
              <button
                className="dw-flow-tool"
                disabled={!selectedId}
                onClick={() => navigate("/automation/promo-highlight")}
              >
                <b>宣传片精彩集锦剪辑工具</b>
                <span>进入精彩集锦剪辑模块</span>
              </button>
            </div>
          </div>
        </section>
      )}

      {tab === "rules" && (
        <section className="dw-rule-layout">
          <aside className="dw-panel">
            <h2>规则库</h2>
            {libraries.map((l) => (
              <button
                key={l.id}
                className={editingLibrary?.id === l.id ? "active" : ""}
                onClick={() => setEditingLibrary(structuredClone(l))}
              >
                <i>0{l.slot_no}</i>
                <span>
                  规则库{l.slot_no}
                  <small>{l.name}</small>
                </span>
              </button>
            ))}
          </aside>
          <div className="dw-panel">
            {!editingLibrary ? (
              <div className="dw-empty">请从左侧选择一个规则库</div>
            ) : (
              <>
                <div className="dw-toolbar">
                  <div>
                    <h2>规则库配置</h2>
                    <p>越高强度越优先匹配</p>
                  </div>
                  <input
                    className="dw-name-input"
                    value={editingLibrary.name}
                    onChange={(e) =>
                      setEditingLibrary({
                        ...editingLibrary,
                        name: e.target.value,
                      })
                    }
                  />
                </div>
                <div className="dw-levels">
                  {editingLibrary.rules
                    .sort((a, b) => b.intensity - a.intensity)
                    .map((rule) => (
                      <article key={rule.intensity}>
                        <header>
                          <b>强度 {rule.intensity}</b>
                          <span>优先级 {6 - rule.intensity}</span>
                        </header>
                        <div>
                          <label>
                            Hook 开头规则关键词
                            <textarea
                              value={rule.hook_keywords}
                              placeholder="每行或逗号分隔一个关键词"
                              onChange={(e) =>
                                setEditingLibrary({
                                  ...editingLibrary,
                                  rules: editingLibrary.rules.map((r) =>
                                    r.intensity === rule.intensity
                                      ? { ...r, hook_keywords: e.target.value }
                                      : r,
                                  ),
                                })
                              }
                            />
                          </label>
                          <label>
                            断点结尾规则关键词
                            <textarea
                              value={rule.breakpoint_keywords}
                              placeholder="每行或逗号分隔一个关键词"
                              onChange={(e) =>
                                setEditingLibrary({
                                  ...editingLibrary,
                                  rules: editingLibrary.rules.map((r) =>
                                    r.intensity === rule.intensity
                                      ? {
                                          ...r,
                                          breakpoint_keywords: e.target.value,
                                        }
                                      : r,
                                  ),
                                })
                              }
                            />
                          </label>
                        </div>
                      </article>
                    ))}
                </div>
                <button
                  className="dw-primary"
                  disabled={busy}
                  onClick={() => void saveRules()}
                >
                  保存规则库
                </button>
              </>
            )}
          </div>
        </section>
      )}

      {tab === "outputs" && (
        <section className="dw-panel">
          <div className="dw-toolbar">
            <div>
              <h2>成片管理</h2>
              <p>
                {selectedId
                  ? `当前项目：${projects.find((p) => p.id === selectedId)?.project_name || ""}`
                  : "全部项目成片"}
              </p>
            </div>
            <button
              className="dw-secondary"
              onClick={() => {
                setSelectedId(null);
                void loadOutputs();
              }}
            >
              查看全部
            </button>
          </div>
          <div className="dw-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>成片文件</th>
                  <th>所属项目</th>
                  <th>文件大小</th>
                  <th>时长</th>
                  <th>审核状态</th>
                  <th>生成日期</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {outputs
                  .filter((o) => !selectedId || o.project_id === selectedId)
                  .map((o) => (
                    <tr key={o.id}>
                      <td>
                        <strong>{o.filename}</strong>
                      </td>
                      <td>{o.project_name}</td>
                      <td>{fmtSize(o.file_size)}</td>
                      <td>
                        {o.duration_seconds ? `${o.duration_seconds}s` : "-"}
                      </td>
                      <td>
                        <span className="dw-badge">
                          {o.review_status === "approved" ? "已通过" : "待审核"}
                        </span>
                      </td>
                      <td>{new Date(o.created_at).toLocaleString()}</td>
                      <td>
                        <button className="dw-link">预览</button>{" "}
                        <button className="dw-link">下载</button>
                      </td>
                    </tr>
                  ))}
                {!outputs.filter(
                  (o) => !selectedId || o.project_id === selectedId,
                ).length && (
                  <tr>
                    <td colSpan={7} className="dw-empty" aria-label="暂无成片" />
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {showCreate && (
        <div
          className="dw-modal-backdrop"
          onMouseDown={() => setShowCreate(false)}
        >
          <form
            className="dw-modal"
            onSubmit={createProject}
            onMouseDown={(e) => e.stopPropagation()}
          >
            <header>
              <div>
                <span>NEW PROJECT</span>
                <h2>新建短剧项目</h2>
              </div>
              <button type="button" onClick={() => setShowCreate(false)}>
                ×
              </button>
            </header>
            <label>
              剧目 ID
              <input
                required
                maxLength={64}
                value={form.drama_id}
                onChange={(e) => setForm({ ...form, drama_id: e.target.value })}
                placeholder="例如 UI20260909001"
              />
            </label>
            <label>
              剧目名称
              <input
                required
                value={form.drama_name}
                onChange={(e) =>
                  setForm({ ...form, drama_name: e.target.value })
                }
                placeholder="输入短剧名称"
              />
            </label>
            <label>
              资产 Code
              <input
                required
                maxLength={64}
                value={form.asset_code}
                onChange={(e) =>
                  setForm({ ...form, asset_code: e.target.value })
                }
                placeholder="例如 AC001"
              />
            </label>
            <div className="dw-preview">
              <span>项目名称预览</span>
              <b>
                {form.drama_id || "剧目ID"}-{form.drama_name || "剧目名称"}-
                {form.asset_code || "资产Code"}
              </b>
            </div>
            <footer>
              <button
                type="button"
                className="dw-secondary"
                onClick={() => setShowCreate(false)}
              >
                取消
              </button>
              <button className="dw-primary" disabled={busy}>
                {busy ? "创建中…" : "创建项目"}
              </button>
            </footer>
          </form>
        </div>
      )}
    </div>
  );
}
