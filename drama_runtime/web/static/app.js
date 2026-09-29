document.documentElement.dataset.theme = new URLSearchParams(window.location.search).get("theme") || "dark";
window.addEventListener("message", (event) => {
  if (event.origin !== window.location.origin) return;
  if (event.data?.type !== "eva-theme" || !["light", "dark"].includes(event.data?.theme)) return;
  document.documentElement.dataset.theme = event.data.theme;
});

const state = {
  projects: [],
  selectedProject: null,
  activeModule: "project",
  clips: [],
  reviewItems: [],
  reviewCounts: {},
  reviewFacets: {},
  reviewFilter: "all",
  riskFilter: "all",
  hookFilter: "all",
  breakpointFilter: "all",
  selectedClip: null,
  statusTimer: null,
  rules: null,
  ruleLibraries: [],
  selectedRuleLibraryId: "rule_1",
  pairing: null,
  settings: null,
  currentTask: null,
  taskHistory: [],
  projectSearch: "",
  authenticated: false,
  currentUser: null,
  users: [],
  appStarted: false,
  uploading: false,
  subtitleWorkspace: null,
  subtitleReview: null,
  subtitlePollTimer: null,
  batchImportPreview: null,
  batchImportTimer: null,
  batchImportPolling: false,
  batchImportPollFailures: 0,
  batchImportProjectCount: 0,
};

const MODULE_ROUTES = new Set(["project", "episode", "subtitles", "clips", "users"]);

const els = {
  appShell: document.querySelector("#app-shell"),
  loginScreen: document.querySelector("#login-screen"),
  loginForm: document.querySelector("#login-form"),
  loginUsername: document.querySelector("#login-username"),
  loginPassword: document.querySelector("#login-password"),
  loginMessage: document.querySelector("#login-message"),
  authUserLabel: document.querySelector("#auth-user-label"),
  logoutButton: document.querySelector("#logout-button"),
  userForm: document.querySelector("#create-user-form"),
  newUserUsername: document.querySelector("#new-user-username"),
  newUserPassword: document.querySelector("#new-user-password"),
  newUserRole: document.querySelector("#new-user-role"),
  refreshUsers: document.querySelector("#refresh-users"),
  usersStatus: document.querySelector("#users-status"),
  usersTable: document.querySelector("#users-table"),
  apiStatus: document.querySelector("#api-status"),
  moduleButtons: document.querySelectorAll("[data-module-target]"),
  moduleViews: document.querySelectorAll(".module-view"),
  createProjectForm: document.querySelector("#create-project-form"),
  projectName: document.querySelector("#project-name"),
  projectDramaId: document.querySelector("#project-drama-id"),
  projectDramaName: document.querySelector("#project-drama-name"),
  projectAssetCode: document.querySelector("#project-asset-code"),
  batchDramaIds: document.querySelector("#batch-drama-ids"),
  batchImportPreview: document.querySelector("#batch-import-preview"),
  batchImportRefreshIndex: document.querySelector("#batch-import-refresh-index"),
  batchImportStart: document.querySelector("#batch-import-start"),
  batchImportResult: document.querySelector("#batch-import-result"),
  projectList: document.querySelector("#project-list"),
  projectSearch: document.querySelector("#project-search"),
  projectTable: document.querySelector("#project-table"),
  projectTotal: document.querySelector("#project-total"),
  refreshProjects: document.querySelector("#refresh-projects"),
  uploadForm: document.querySelector("#upload-form"),
  uploadFiles: document.querySelector("#upload-files"),
  uploadSubmit: document.querySelector("#upload-form button[type='submit']"),
  startPreprocess: document.querySelector("#start-preprocess"),
  startSubtitle: document.querySelector("#start-subtitle"),
  startFull: document.querySelector("#start-full"),
  refreshPairing: document.querySelector("#refresh-pairing"),
  pairingList: document.querySelector("#pairing-list"),
  pauseTask: document.querySelector("#pause-task"),
  refreshTasks: document.querySelector("#refresh-tasks"),
  downloadDiagnostics: document.querySelector("#download-diagnostics"),
  taskSummary: document.querySelector("#task-summary"),
  taskList: document.querySelector("#task-list"),
  llmSettingsForm: document.querySelector("#llm-settings-form"),
  refreshSettings: document.querySelector("#refresh-settings"),
  saveSettings: document.querySelector("#save-settings"),
  settingsStatus: document.querySelector("#settings-status"),
  llmApiKey: document.querySelector("#llm-api-key"),
  llmBaseUrl: document.querySelector("#llm-base-url"),
  llmModel: document.querySelector("#llm-model"),
  renderPreset: document.querySelector("#render-preset"),
  clearLlmKey: document.querySelector("#clear-llm-key"),
  envChecks: document.querySelector("#env-checks"),
  refreshRules: document.querySelector("#refresh-rules"),
  addRuleLibrary: document.querySelector("#add-rule-library"),
  deleteRuleLibrary: document.querySelector("#delete-rule-library"),
  saveRules: document.querySelector("#save-rules"),
  refreshClips: document.querySelector("#refresh-clips"),
  uploadManagement: document.querySelector("#upload-management"),
  clipRuleLibrary: document.querySelector("#clip-rule-library"),
  targetClipCount: document.querySelector("#target-clip-count"),
  minClipDurationSec: document.querySelector("#min-clip-duration-sec"),
  hookUsageStar5: document.querySelector("#hook-usage-star-5"),
  hookUsageStar4: document.querySelector("#hook-usage-star-4"),
  hookUsageStar3: document.querySelector("#hook-usage-star-3"),
  hookUsageStar2: document.querySelector("#hook-usage-star-2"),
  hookUsageStar1: document.querySelector("#hook-usage-star-1"),
  breakpointUsageLimit: document.querySelector("#breakpoint-usage-limit"),
  ruleLibraryList: document.querySelector("#rule-library-list"),
  rulesStatus: document.querySelector("#rules-status"),
  rulesEditor: document.querySelector("#rules-editor"),
  projectTitle: document.querySelector("#project-title"),
  projectMessage: document.querySelector("#project-message"),
  progressFill: document.querySelector("#progress-fill"),
  progressLabel: document.querySelector("#progress-label"),
  clipCount: document.querySelector("#clip-count"),
  clipTable: document.querySelector("#clip-table"),
  reviewSummary: document.querySelector("#review-summary"),
  filterButtons: document.querySelectorAll("[data-review-filter]"),
  riskFilter: document.querySelector("#risk-filter"),
  hookFilter: document.querySelector("#hook-filter"),
  breakpointFilter: document.querySelector("#breakpoint-filter"),
  clearReviewFilters: document.querySelector("#clear-review-filters"),
  exportReviewList: document.querySelector("#export-review-list"),
  batchApprove: document.querySelector("#batch-approve"),
  exportApproved: document.querySelector("#export-approved"),
  video: document.querySelector("#clip-video"),
  downloadLink: document.querySelector("#download-link"),
  approveClip: document.querySelector("#approve-clip"),
  rejectClip: document.querySelector("#reject-clip"),
  adjustButtons: document.querySelectorAll("[data-adjust-start], [data-adjust-end]"),
  adjustStartRange: document.querySelector("#adjust-start-range"),
  adjustEndRange: document.querySelector("#adjust-end-range"),
  adjustStartValue: document.querySelector("#adjust-start-value"),
  adjustEndValue: document.querySelector("#adjust-end-value"),
  applyTimelineAdjust: document.querySelector("#apply-timeline-adjust"),
  resetTimelineAdjust: document.querySelector("#reset-timeline-adjust"),
  clipMeta: document.querySelector("#clip-meta"),
  recipeMeta: document.querySelector("#recipe-meta"),
  subtitleRefresh: document.querySelector("#subtitle-refresh"),
  subtitleTools: document.querySelector("#subtitle-tools"),
  subtitleEpisode: document.querySelector("#subtitle-episode"),
  subtitleLanguage: document.querySelector("#subtitle-language"),
  subtitleForce: document.querySelector("#subtitle-force"),
  subtitleRunAsr: document.querySelector("#subtitle-run-asr"),
  subtitleRunCorrect: document.querySelector("#subtitle-run-correct"),
  subtitleStatus: document.querySelector("#subtitle-status"),
  subtitleReference: document.querySelector("#subtitle-reference"),
  subtitleReferenceFile: document.querySelector("#subtitle-reference-file"),
  subtitleSaveReference: document.querySelector("#subtitle-save-reference"),
  subtitleSaveCues: document.querySelector("#subtitle-save-cues"),
  subtitleCues: document.querySelector("#subtitle-cues"),
  subtitleFont: document.querySelector("#subtitle-font"),
  subtitleFontSize: document.querySelector("#subtitle-font-size"),
  subtitleStyle: document.querySelector("#subtitle-style"),
  subtitleOutline: document.querySelector("#subtitle-outline"),
  subtitleMarginV: document.querySelector("#subtitle-margin-v"),
  subtitlePreviewButton: document.querySelector("#subtitle-preview-button"),
  subtitleBurnButton: document.querySelector("#subtitle-burn-button"),
  subtitlePreviewImage: document.querySelector("#subtitle-preview-image"),
  subtitleArtifacts: document.querySelector("#subtitle-artifacts"),
};

els.refreshProjects?.addEventListener("click", () => loadProjects());
els.projectSearch?.addEventListener("input", () => {
  state.projectSearch = els.projectSearch.value || "";
  renderProjects();
});
els.moduleButtons.forEach((button) => {
  button.addEventListener("click", () => navigateModule(button.dataset.moduleTarget || "project"));
});
els.createProjectForm.addEventListener("submit", (event) => createProject(event));
els.batchImportPreview?.addEventListener("click", () => previewBatchImport());
els.batchImportRefreshIndex?.addEventListener("click", () => refreshBatchImportResourceIndex());
els.batchImportStart?.addEventListener("click", () => startBatchImport());
els.batchImportResult?.addEventListener("click", (event) => {
  const button = event.target.closest("[data-use-share-count]");
  if (button) useShareEpisodeCount(button.dataset.useShareCount || "");
});
els.uploadForm.addEventListener("submit", (event) => uploadFiles(event));
els.startPreprocess.addEventListener("click", () => startPreprocess());
els.startSubtitle.addEventListener("click", () => startSubtitleGeneration());
els.startFull.addEventListener("click", () => startFullPipeline());
els.refreshPairing.addEventListener("click", () => loadPairing());
els.pauseTask?.addEventListener("click", () => pauseCurrentTask());
els.refreshTasks.addEventListener("click", () => loadTasks());
els.downloadDiagnostics.addEventListener("click", () => downloadDiagnostics());
els.llmSettingsForm.addEventListener("submit", (event) => {
  event.preventDefault();
  saveSettings();
});
els.refreshSettings.addEventListener("click", () => loadSettings());
els.saveSettings.addEventListener("click", () => saveSettings());
els.refreshRules?.addEventListener("click", () => loadRules());
els.addRuleLibrary?.addEventListener("click", () => addRuleLibrary());
els.deleteRuleLibrary?.addEventListener("click", () => deleteSelectedRuleLibrary());
els.saveRules?.addEventListener("click", () => saveRules());
els.refreshClips?.addEventListener("click", () => refreshClipsFromRules());
els.clipRuleLibrary.addEventListener("change", () => {
  state.selectedRuleLibraryId = els.clipRuleLibrary.value || "rule_1";
  renderRuleLibraries();
});
els.filterButtons.forEach((button) => {
  button.addEventListener("click", () => {
    state.reviewFilter = button.dataset.reviewFilter || "all";
    renderReviewControls();
    renderClips();
  });
});
els.riskFilter.addEventListener("change", () => {
  state.riskFilter = els.riskFilter.value || "all";
  renderReviewControls();
  renderClips();
});
els.hookFilter.addEventListener("change", () => {
  state.hookFilter = els.hookFilter.value || "all";
  renderReviewControls();
  renderClips();
});
els.breakpointFilter.addEventListener("change", () => {
  state.breakpointFilter = els.breakpointFilter.value || "all";
  renderReviewControls();
  renderClips();
});
els.clearReviewFilters.addEventListener("click", () => {
  state.reviewFilter = "all";
  state.riskFilter = "all";
  state.hookFilter = "all";
  state.breakpointFilter = "all";
  renderReviewControls();
  renderClips();
});
els.approveClip.addEventListener("click", () => reviewSelectedClip("approved"));
els.rejectClip.addEventListener("click", () => reviewSelectedClip("rejected"));
els.adjustButtons.forEach((button) => {
  button.addEventListener("click", () => {
    adjustSelectedClip(Number(button.dataset.adjustStart || 0), Number(button.dataset.adjustEnd || 0));
  });
});
els.adjustStartRange.addEventListener("input", () => renderTimelineAdjustValues());
els.adjustEndRange.addEventListener("input", () => renderTimelineAdjustValues());
els.applyTimelineAdjust.addEventListener("click", () => applyTimelineAdjust());
els.resetTimelineAdjust.addEventListener("click", () => {
  els.adjustStartRange.value = "0";
  els.adjustEndRange.value = "0";
  renderTimelineAdjustValues();
});
els.batchApprove.addEventListener("click", () => batchApproveFiltered());
els.exportReviewList.addEventListener("click", () => exportReviewList());
els.exportApproved.addEventListener("click", () => exportApprovedClips());
els.loginForm?.addEventListener("submit", (event) => login(event));
els.logoutButton?.addEventListener("click", () => logout());
els.userForm?.addEventListener("submit", (event) => createUser(event));
els.refreshUsers?.addEventListener("click", () => loadUsers());
els.subtitleRefresh?.addEventListener("click", () => loadSubtitleWorkspace());
els.subtitleEpisode?.addEventListener("change", () => loadSubtitleReview());
els.subtitleRunAsr?.addEventListener("click", () => startSubtitleStudioTask("asr"));
els.subtitleRunCorrect?.addEventListener("click", () => startSubtitleStudioTask("correct"));
els.subtitlePreviewButton?.addEventListener("click", () => startSubtitleStudioTask("preview"));
els.subtitleBurnButton?.addEventListener("click", () => startSubtitleStudioTask("burn"));
els.subtitleSaveReference?.addEventListener("click", () => saveSubtitleReference());
els.subtitleReferenceFile?.addEventListener("change", () => uploadSubtitleReference());
els.subtitleSaveCues?.addEventListener("click", () => saveSubtitleCues());
window.addEventListener("hashchange", () => switchModule(moduleFromHash()));

bootstrapAuth();

async function bootstrapAuth() {
  try {
    const payload = await fetchJson("/api/auth/me");
    if (payload.authenticated) {
      showApp(payload.user || payload);
      startApp();
      return;
    }
  } catch (_error) {
    // Fall through to the login screen.
  }
  showLogin();
}

function startApp() {
  if (state.appStarted) return;
  state.appStarted = true;
  switchModule(moduleFromHash());
  loadProjects();
  loadSettings();
  loadRuleOptions();
  const activeBatchJob = window.localStorage.getItem("activeBatchImportJob");
  if (activeBatchJob) pollBatchImport(activeBatchJob);
  else resumeActiveBatchImport();
  if (isAdmin()) loadUsers();
}

async function resumeActiveBatchImport() {
  try {
    const payload = await fetchJson("/api/jobs");
    const active = (payload.jobs || []).find(
      (job) => job.job_type === "batch_import" && ["queued", "running", "retry_wait", "interrupted"].includes(job.status),
    );
    if (!active?.id) return;
    window.localStorage.setItem("activeBatchImportJob", active.id);
    pollBatchImport(active.id);
  } catch (_error) {
    // Normal page data can still load; a later refresh will retry recovery.
  }
}

async function login(event) {
  event.preventDefault();
  const username = els.loginUsername?.value.trim() || "";
  const password = els.loginPassword?.value || "";
  setLoginMessage("正在登录...", "muted");
  try {
    const payload = await fetchJson("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    els.loginPassword.value = "";
    showApp(payload.user || payload);
    startApp();
  } catch (error) {
    setLoginMessage(translateApiError(error.message || String(error)), "bad");
  }
}

async function logout() {
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "include" });
  } catch (_error) {
    // Still clear the local UI state if the session is already gone.
  }
  window.top.location.href = "/";
}

function showApp(userPayload) {
  const user =
    typeof userPayload === "string"
      ? { username: userPayload, role: "user" }
      : {
          username: userPayload?.username || "",
          role: userPayload?.role || "user",
        };
  state.authenticated = true;
  state.currentUser = user;
  document.body.classList.remove("auth-pending");
  document.body.classList.add("is-authenticated");
  els.loginScreen.hidden = true;
  els.appShell.hidden = false;
  if (els.authUserLabel) {
    els.authUserLabel.textContent = user.username ? `当前账号：${user.username} · ${translateUserRole(user.role)}` : "已登录";
  }
  renderAdminNavigation();
}

function showLogin(message = "") {
  state.authenticated = false;
  state.currentUser = null;
  state.users = [];
  state.appStarted = false;
  stopStatusPolling();
  document.body.classList.add("auth-pending");
  document.body.classList.remove("is-authenticated");
  els.appShell.hidden = true;
  els.loginScreen.hidden = false;
  setLoginMessage(message || "请输入账户密码登录", message ? "muted" : "");
  els.loginPassword.value = "";
  els.loginUsername?.focus();
  renderAdminNavigation();
}

function setLoginMessage(message, tone = "") {
  if (!els.loginMessage) return;
  els.loginMessage.textContent = message;
  els.loginMessage.className = `login-message ${tone || ""}`.trim();
}

async function loadUsers() {
  if (!els.usersTable) return;
  if (!isAdmin()) {
    state.users = [];
    renderUsers();
    return;
  }
  els.usersStatus.textContent = "正在加载用户...";
  try {
    const payload = await fetchJson("/api/users");
    state.users = payload.users || [];
    renderUsers();
    els.usersStatus.textContent = `已加载 ${state.users.length} 个用户`;
  } catch (error) {
    els.usersStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function createUser(event) {
  event.preventDefault();
  if (!isAdmin()) return;
  const username = els.newUserUsername.value.trim();
  const password = els.newUserPassword.value;
  const role = els.newUserRole.value || "user";
  if (!username || !password) {
    els.usersStatus.textContent = "请填写账号和初始密码";
    return;
  }
  els.usersStatus.textContent = "正在新增用户...";
  try {
    await fetchJson("/api/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, role }),
    });
    els.newUserUsername.value = "";
    els.newUserPassword.value = "";
    els.newUserRole.value = "user";
    await loadUsers();
    els.usersStatus.textContent = "用户已新增";
  } catch (error) {
    els.usersStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function updateUserPassword(username) {
  if (!isAdmin()) return;
  const input = userPasswordInput(username);
  const password = input?.value || "";
  if (!password) {
    els.usersStatus.textContent = "请输入新密码";
    return;
  }
  els.usersStatus.textContent = "正在修改密码...";
  try {
    await fetchJson(`/api/users/${encodeURIComponent(username)}/password`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    });
    input.value = "";
    await loadUsers();
    els.usersStatus.textContent = "密码已修改";
  } catch (error) {
    els.usersStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function deleteUser(username) {
  if (!isAdmin()) return;
  if (!window.confirm(`确认删除账号「${username}」？`)) return;
  els.usersStatus.textContent = "正在删除用户...";
  try {
    await fetchJson(`/api/users/${encodeURIComponent(username)}`, { method: "DELETE" });
    await loadUsers();
    els.usersStatus.textContent = "用户已删除";
  } catch (error) {
    els.usersStatus.textContent = translateApiError(error.message || String(error));
  }
}

function renderUsers() {
  if (!els.usersTable) return;
  if (!isAdmin()) {
    els.usersStatus.textContent = "普通用户无权管理账号";
    els.usersTable.replaceChildren(emptyRow(5, "仅管理员可管理账号"));
    return;
  }
  if (!state.users.length) {
    els.usersTable.replaceChildren(emptyRow(5, "暂无用户"));
    return;
  }
  els.usersTable.replaceChildren(...state.users.map((user) => userRow(user)));
}

function userRow(user) {
  const row = document.createElement("tr");
  row.append(
    cell(user.username, "clip-name"),
    roleCell(user.role),
    cell(formatDate(user.created_at)),
    userPasswordCell(user.username),
    userActionsCell(user.username)
  );
  return row;
}

function roleCell(role) {
  const tableCell = document.createElement("td");
  const badge = document.createElement("span");
  badge.className = `role-badge ${role === "admin" ? "admin" : ""}`;
  badge.textContent = translateUserRole(role);
  tableCell.append(badge);
  return tableCell;
}

function userPasswordCell(username) {
  const tableCell = document.createElement("td");
  const wrapper = document.createElement("div");
  wrapper.className = "user-password-action";
  const input = document.createElement("input");
  input.type = "password";
  input.autocomplete = "new-password";
  input.placeholder = "新密码";
  input.dataset.passwordFor = username;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "small-button";
  button.textContent = "改密码";
  button.addEventListener("click", () => updateUserPassword(username));
  wrapper.append(input, button);
  tableCell.append(wrapper);
  return tableCell;
}

function userActionsCell(username) {
  const tableCell = document.createElement("td");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "small-button danger-button";
  button.textContent = "删除";
  button.disabled = username === state.currentUser?.username;
  button.addEventListener("click", () => deleteUser(username));
  tableCell.append(button);
  return tableCell;
}

function userPasswordInput(username) {
  return [...els.usersTable.querySelectorAll("[data-password-for]")].find((input) => input.dataset.passwordFor === username);
}

function emptyRow(colSpan, text) {
  const row = document.createElement("tr");
  const tableCell = document.createElement("td");
  tableCell.colSpan = colSpan;
  tableCell.className = "empty-table-cell";
  tableCell.textContent = text;
  row.append(tableCell);
  return row;
}

function navigateModule(moduleName) {
  const target = normalizeModule(moduleName);
  const nextHash = `#/${target}`;
  if (window.location.hash === nextHash) {
    switchModule(target);
    return;
  }
  window.location.hash = nextHash;
}

function switchModule(moduleName) {
  let target = normalizeModule(moduleName);
  if (target === "users" && !isAdmin()) {
    target = "project";
    if (window.location.hash !== "#/project") {
      window.location.hash = "#/project";
      return;
    }
  }
  state.activeModule = target;
  els.moduleButtons.forEach((button) => {
    const isActive = (button.dataset.moduleTarget || "") === target;
    button.classList.toggle("active", isActive);
    button.setAttribute("aria-pressed", String(isActive));
  });
  els.moduleViews.forEach((view) => {
    view.classList.toggle("active", view.id === `module-${target}`);
  });
  if (target === "users") loadUsers();
  if (target === "subtitles") loadSubtitleWorkspace();
}

function moduleFromHash(hash = window.location.hash) {
  const match = String(hash || "").match(/^#\/([^/?#]+)/);
  return normalizeModule(match?.[1] || "project");
}

function normalizeModule(moduleName) {
  const target = String(moduleName || "").trim();
  return MODULE_ROUTES.has(target) ? target : "project";
}

function isAdmin() {
  return state.currentUser?.role === "admin";
}

function renderAdminNavigation() {
  els.moduleButtons.forEach((button) => {
    if ((button.dataset.moduleTarget || "") === "users") {
      button.hidden = !isAdmin();
    }
  });
}

async function loadProjects() {
  setApiStatus("加载中", "muted");
  try {
    const data = await fetchJson("/api/projects");
    state.projects = data.projects || [];
    setApiStatus("接口在线", "ok");
    renderProjects();
    const currentId = state.selectedProject?.id;
    const preferred =
      state.projects.find((project) => project.id === currentId) ||
      state.projects.find((project) => project.clip_count > 0) ||
      state.projects[0] ||
      null;
    if (preferred) {
      await selectProject(preferred.id);
    } else {
      renderEmptyProject();
    }
  } catch (error) {
    setApiStatus("接口不可用", "bad");
    renderError(error);
  }
}

async function selectProject(projectId) {
  stopStatusPolling();
  state.selectedProject = state.projects.find((project) => project.id === projectId) || null;
  renderProjects();
  if (!state.selectedProject) return;

  const [status, clipPayload, reviewPayload, taskPayload] = await Promise.all([
    fetchJson(`/api/projects/${encodeURIComponent(projectId)}/status`),
    fetchJson(`/api/projects/${encodeURIComponent(projectId)}/clips`),
    fetchJson(`/api/projects/${encodeURIComponent(projectId)}/review`),
    fetchJson(`/api/projects/${encodeURIComponent(projectId)}/tasks`),
  ]);
  state.selectedProject = {
    ...state.selectedProject,
    ...status,
    id: projectId,
  };
  applyReviewPayload(reviewPayload, clipPayload.clips || []);
  applyTaskPayload(taskPayload);
  state.selectedClip = state.clips[0] || null;
  renderProjectDetail();
  renderTaskHistory();
  renderReviewControls();
  renderClips();
  renderPreview();
  await loadPairing();
  if (state.activeModule === "subtitles") await loadSubtitleWorkspace();
  if (["running", "queued", "retry_wait", "interrupted"].includes(state.selectedProject.status)) {
    startStatusPolling();
  }
}

async function createProject(event) {
  event.preventDefault();
  const dramaId = els.projectDramaId.value.trim();
  const dramaName = els.projectDramaName.value.trim();
  const assetCode = els.projectAssetCode.value.trim();
  if (!dramaId || !dramaName || !assetCode) {
    setApiStatus("请填写完整项目信息", "bad");
    return;
  }
  const name = `${dramaId}-${dramaName}-${assetCode}`;
  const payload = await fetchJson("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, drama_id: dramaId, drama_name: dramaName, asset_code: assetCode }),
  });
  els.projectDramaId.value = "";
  els.projectDramaName.value = "";
  els.projectAssetCode.value = "";
  await loadProjects();
  if (payload.project?.id) {
    await selectProject(payload.project.id);
    navigateModule("episode");
  }
}

async function previewBatchImport() {
  const dramaIds = els.batchDramaIds?.value.trim() || "";
  if (!dramaIds) {
    setApiStatus("请输入至少一个剧目 ID", "bad");
    return;
  }
  els.batchImportPreview.disabled = true;
  els.batchImportStart.disabled = true;
  els.batchImportResult.textContent = "正在从飞书匹配并检查共享盘资源…";
  try {
    const payload = await fetchJson("/api/projects/batch-import/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ drama_ids: dramaIds, episode_count_overrides: [] }),
    });
    state.batchImportPreview = payload;
    renderBatchImport(payload);
    els.batchImportStart.disabled = !payload.summary?.ready;
    setApiStatus(`检查完成：可导入 ${payload.summary?.ready || 0} 个`, payload.summary?.error ? "bad" : "ok");
  } catch (error) {
    state.batchImportPreview = null;
    els.batchImportResult.textContent = `检查失败：${translateApiError(error.message || String(error))}`;
    setApiStatus("批量检查失败", "bad");
  } finally {
    els.batchImportPreview.disabled = false;
  }
}

async function refreshBatchImportResourceIndex() {
  els.batchImportRefreshIndex.disabled = true;
  setApiStatus("正在刷新共享盘索引…", "muted");
  try {
    const payload = await fetchJson("/api/projects/batch-import/refresh-resource-index", { method: "POST" });
    setApiStatus(`共享盘索引已刷新，共发现 ${payload.directory_count || 0} 个目录`, "ok");
    if (els.batchDramaIds?.value.trim()) await previewBatchImport();
  } catch (error) {
    setApiStatus(`刷新共享盘索引失败：${translateBatchImportError(error.message || String(error))}`, "bad");
  } finally {
    els.batchImportRefreshIndex.disabled = false;
  }
}

async function startBatchImport() {
  const dramaIds = els.batchDramaIds?.value.trim() || "";
  if (!dramaIds || !state.batchImportPreview) return;
  els.batchImportPreview.disabled = true;
  els.batchImportStart.disabled = true;
  try {
    const payload = await fetchJson("/api/projects/batch-import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        drama_ids: dramaIds,
        episode_count_overrides: (state.batchImportPreview.items || [])
          .filter((item) => item.episode_count_overridden)
          .map((item) => item.drama_id),
      }),
    });
    renderBatchImportJob(payload.job);
    window.localStorage.setItem("activeBatchImportJob", payload.job.id);
    pollBatchImport(payload.job.id);
  } catch (error) {
    els.batchImportResult.textContent = `启动失败：${translateApiError(error.message || String(error))}`;
    els.batchImportPreview.disabled = false;
    els.batchImportStart.disabled = false;
  }
}

function renderBatchImport(payload) {
  const items = payload.items || [];
  const summary = payload.summary || {};
  const rows = items.map((item) => {
    let status = "";
    if (item.status === "ready") {
      status = item.episode_count_overridden
        ? `可导入：已选择以网盘 ${item.video_count} 集为准`
        : "可导入";
    } else if (item.status === "duplicate") {
      status = "已存在，跳过";
    } else if (item.status === "episode_count_mismatch") {
      status = `${item.count_mismatch_note}，请确认是否以网盘为准`;
    } else {
      status = `错误：${translateBatchImportError(item.error || "未知错误")}`;
    }
    const subtitle = item.status === "error" ? "" : item.subtitle_mode === "import" ? ` · 字幕 ${item.subtitle_count} 集可直接导入` : ` · ${item.subtitle_note || "将自动生成字幕"}`;
    const detail = item.status === "error" ? "" : `${item.project_name} · 正片 ${item.video_count}/${item.episode_count || "?"} 集${subtitle}`;
    const action = item.status === "episode_count_mismatch"
      ? `<button type="button" class="batch-row-action" data-use-share-count="${escapeHtml(item.drama_id || "")}">以网盘 ${item.video_count} 集为准</button>`
      : "";
    return `<tr><td>${escapeHtml(item.drama_id || "")}</td><td>${escapeHtml(detail)}</td><td><div class="batch-status-action"><span>${escapeHtml(status)}</span>${action}</div></td></tr>`;
  }).join("");
  els.batchImportResult.innerHTML = `
    <div class="pairing-note">共 ${summary.total || 0} 个：可导入 ${summary.ready || 0}，已存在 ${summary.duplicate || 0}，错误 ${summary.error || 0}</div>
    <div class="table-wrap"><table><thead><tr><th>剧目 ID</th><th>项目与剧集</th><th>状态</th></tr></thead><tbody>${rows}</tbody></table></div>
  `;
}

function useShareEpisodeCount(dramaId) {
  const preview = state.batchImportPreview;
  if (!preview || !dramaId) return;
  const item = (preview.items || []).find((entry) => entry.drama_id === dramaId);
  if (!item || item.status !== "episode_count_mismatch") return;
  item.status = "ready";
  item.episode_count_overridden = true;
  preview.summary.ready = (preview.summary.ready || 0) + 1;
  preview.summary.error = Math.max(0, (preview.summary.error || 0) - 1);
  renderBatchImport(preview);
  els.batchImportStart.disabled = !preview.summary.ready;
  setApiStatus(`已确认 ${dramaId} 以网盘 ${item.video_count} 集为准，尚未开始导入`, "ok");
}

function translateBatchImportError(message) {
  return String(message)
    .replace("No matching Feishu record", "飞书多维表格中没有找到对应剧目 ID")
    .replace("Feishu record is missing asset code, drama name, or resource address", "飞书记录缺少资产 Code、剧名或资源地址")
    .replace("正片 directory was not found", "没有找到“正片”文件夹")
    .replace("No episode videos found in 正片", "“正片”文件夹中没有找到剧集视频")
    .replace("Resource directory was not found", "没有找到飞书记录对应的网盘资源目录")
    .replace("Resource address must be an SMB UNC path", "飞书资源地址不是有效的共享盘路径")
    .replace("Resource address is incomplete", "飞书资源地址不完整")
    .replace(/SMB share is not mounted: (.+)/, "共享盘尚未连接：$1");
}

function renderBatchImportJob(job) {
  const results = job.results || [];
  const completed = results.filter((item) => item.status === "completed").length;
  const failed = results.filter((item) => item.status === "failed").length;
  const copying = job.copy_progress ? `，当前文件 ${job.copy_progress.completed}/${job.copy_progress.total}` : "";
  const statusLabels = {
    creating_project: "正在新建项目",
    project_created: "项目已新建，等待导入资源",
    importing_resources: "正在导入正片资源",
    importing_subtitles: "正在导入已有字幕",
    generating_subtitles: "正在自动生成字幕",
    validating: "正在校验资源与字幕",
    completed: "全部完成",
    duplicate: "项目已存在，已跳过",
    failed: "失败",
  };
  const rows = results.map((item) => {
    const stepLabels = {copy_missing: "复制缺失资源", subtitle: "生成字幕", generate_missing: "补齐字幕", validate: "校验完整性"};
    const status = statusLabels[item.status] || translateStatus(item.status);
    const itemProgress = Number(item.overall_progress ?? 0);
    const stepProgress = Number(item.stage_progress ?? 0);
    const step = item.status === "running" && stepLabels[item.step]
      ? ` · ${stepLabels[item.step]} ${stepProgress}% · 总体 ${itemProgress}%`
      : "";
    const fileProgress = item.status === "importing_resources" && job.current_drama_id === item.drama_id && job.copy_progress
      ? ` ${job.copy_progress.completed}/${job.copy_progress.total}` : "";
    const repaired = item.validation_status === "repaired" ? "（已自动补齐）" : item.validation_status === "passed" ? "（校验通过）" : "";
    const error = item.error ? `：${translateBatchImportError(item.error)}` : "";
    return `<tr><td>${escapeHtml(item.drama_id || "")}</td><td>${escapeHtml(item.project_name || item.project_id || "")}</td><td>${escapeHtml(status + step + fileProgress + repaired + error)}</td></tr>`;
  }).join("");
  const overallProgress = Number(job.overall_progress ?? job.progress ?? 0);
  els.batchImportResult.innerHTML = `
    <div class="pairing-note">总进度 ${overallProgress}%：完成 ${completed}，失败 ${failed}${escapeHtml(copying)}</div>
    <div class="table-wrap"><table><thead><tr><th>剧目 ID</th><th>项目</th><th>当前进度</th></tr></thead><tbody>${rows}</tbody></table></div>
  `;
}

function pollBatchImport(jobId) {
  if (state.batchImportTimer) window.clearInterval(state.batchImportTimer);
  const poll = async () => {
    if (state.batchImportPolling) return;
    state.batchImportPolling = true;
    try {
      const [payload, projectsPayload] = await Promise.all([
        fetchJson(`/api/projects/batch-import/${encodeURIComponent(jobId)}`),
        fetchJson("/api/projects"),
      ]);
      state.batchImportPollFailures = 0;
      renderBatchImportJob(payload.job);
      state.projects = projectsPayload.projects || [];
      if (state.selectedProject) {
        const currentProject = state.projects.find((project) => project.id === state.selectedProject.id);
        if (currentProject) state.selectedProject = { ...state.selectedProject, ...currentProject };
      }
      renderProjects();
      renderProjectDetail();
      const visibleProjects = (payload.job.results || []).filter((item) => item.project_id).length;
      if (visibleProjects !== state.batchImportProjectCount) {
        state.batchImportProjectCount = visibleProjects;
      }
      if (["completed", "completed_with_errors", "failed", "cancelled"].includes(payload.job.status)) {
        window.clearInterval(state.batchImportTimer);
        state.batchImportTimer = null;
        window.localStorage.removeItem("activeBatchImportJob");
        els.batchImportPreview.disabled = false;
        await loadProjects();
        setApiStatus(payload.job.status === "completed" ? "批量导入完成" : "批量导入完成，但有失败项目", payload.job.status === "completed" ? "ok" : "bad");
      }
    } catch (error) {
      state.batchImportPollFailures += 1;
      const status = Number(error?.status || 0);
      if (status === 401 || status === 404) {
        window.clearInterval(state.batchImportTimer);
        state.batchImportTimer = null;
        window.localStorage.removeItem("activeBatchImportJob");
        els.batchImportPreview.disabled = false;
        setApiStatus(status === 404 ? "批量导入任务记录不存在" : "登录已过期，请重新登录", "bad");
      } else {
        setApiStatus(`进度连接暂时中断，正在自动重试（${state.batchImportPollFailures}）…`, "muted");
      }
    } finally {
      state.batchImportPolling = false;
    }
  };
  poll();
  state.batchImportTimer = window.setInterval(poll, 1500);
}

async function deleteProject(project, event) {
  event.stopPropagation();
  const name = project.name || project.id;
  if (!window.confirm(`确认删除项目「${name}」？项目输入物料、任务记录和输出成片都会一起删除。`)) {
    return;
  }
  setApiStatus("正在删除项目", "muted");
  try {
    await fetchJson(`/api/projects/${encodeURIComponent(project.id)}`, { method: "DELETE" });
    if (state.selectedProject?.id === project.id) {
      stopStatusPolling();
      state.selectedProject = null;
      state.clips = [];
      state.reviewItems = [];
      state.selectedClip = null;
      state.pairing = null;
    }
    await loadProjects();
    setApiStatus("项目已删除", "ok");
  } catch (error) {
    setApiStatus(translateApiError(error.message || String(error)), "bad");
  }
}

async function uploadFiles(event) {
  event.preventDefault();
  if (!state.selectedProject || state.uploading) return;
  const files = Array.from(els.uploadFiles.files || []).sort((left, right) =>
    new Intl.Collator(undefined, { numeric: true, sensitivity: "base" }).compare(left.name, right.name),
  );
  if (!files.length) {
    els.pairingList.textContent = "请先选择视频或 SRT 文件";
    return;
  }
  const projectId = encodeURIComponent(state.selectedProject.id);
  state.uploading = true;
  setUploadControlsDisabled(true);
  setApiStatus(`正在上传 0/${files.length}`, "muted");
  try {
    let latestPairing = null;
    const uploaded = [];
    const failed = [];
    for (let index = 0; index < files.length; index += 1) {
      const file = files[index];
      const current = index + 1;
      els.pairingList.textContent = `正在上传 ${current}/${files.length}：${file.name}`;
      setApiStatus(`正在上传 ${current}/${files.length}`, "muted");
      try {
        const payload = await uploadFileWithRetry(projectId, file);
        uploaded.push(file.name);
        latestPairing = payload.pairing;
        renderPairing(latestPairing);
      } catch (error) {
        failed.push({ name: file.name, message: translateApiError(error.message || String(error)) });
      }
    }
    if (!failed.length) els.uploadFiles.value = "";
    if (latestPairing) renderPairing(latestPairing);
    await loadPairing();
    await loadProjects();
    if (failed.length) {
      const failedNames = failed.map((item) => item.name).join("、");
      els.pairingList.insertAdjacentHTML(
        "afterbegin",
        `<div class="pairing-note">成功 ${uploaded.length}/${files.length}；失败 ${failed.length} 个：${escapeHtml(failedNames)}。可保留当前选择后再次点击上传，已成功文件会安全覆盖。</div>`,
      );
      setApiStatus(`上传完成：成功 ${uploaded.length}，失败 ${failed.length}`, "bad");
    } else {
      setApiStatus(`已上传 ${uploaded.length} 个文件`, "ok");
    }
  } catch (error) {
    const message = translateApiError(error.message || String(error));
    els.pairingList.textContent = `上传失败：${message}`;
    setApiStatus(`上传失败：${message}`, "bad");
    try {
      await loadPairing();
    } catch (_ignored) {
      // Keep the explicit upload failure visible.
    }
  } finally {
    state.uploading = false;
    setUploadControlsDisabled(false);
  }
}

async function uploadFileWithRetry(projectId, file, maxAttempts = 3) {
  let lastError = null;
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const form = new FormData();
    form.append("files", file);
    try {
      return await fetchJson(`/api/projects/${projectId}/upload`, {
        method: "POST",
        body: form,
      });
    } catch (error) {
      lastError = error;
      if (attempt < maxAttempts) await new Promise((resolve) => window.setTimeout(resolve, attempt * 1000));
    }
  }
  throw lastError || new Error(`Upload failed: ${file.name}`);
}

async function loadPairing() {
  if (!state.selectedProject) {
    els.pairingList.textContent = "未选择项目";
    return;
  }
  try {
    const pairing = await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/pairing`);
    renderPairing(pairing);
  } catch (error) {
    els.pairingList.textContent = "暂无上传素材";
    state.pairing = null;
    renderUploadManagement(null);
  }
}

async function loadTasks() {
  if (!state.selectedProject) {
    state.currentTask = null;
    state.taskHistory = [];
    renderTaskHistory();
    return;
  }
  try {
    const payload = await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/tasks`);
    applyTaskPayload(payload);
    renderTaskHistory();
  } catch (error) {
    els.taskSummary.textContent = translateApiError(error.message || String(error));
  }
}

function selectedSubtitleEpisode() {
  return Number(els.subtitleEpisode?.value || state.subtitleWorkspace?.episodes?.[0]?.episode || 0);
}

async function loadSubtitleWorkspace() {
  if (!els.subtitleTools) return;
  if (!state.selectedProject) {
    state.subtitleWorkspace = null;
    state.subtitleReview = null;
    renderSubtitleStudio();
    return;
  }
  const projectId = encodeURIComponent(state.selectedProject.id);
  try {
    const previous = selectedSubtitleEpisode();
    state.subtitleWorkspace = await fetchJson(`/api/projects/${projectId}/subtitle-studio`);
    renderSubtitleStudio(previous);
    if (selectedSubtitleEpisode()) await loadSubtitleReview();
  } catch (error) {
    els.subtitleStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function loadSubtitleReview() {
  const episode = selectedSubtitleEpisode();
  if (!state.selectedProject || !episode) {
    state.subtitleReview = null;
    renderSubtitleCues();
    return;
  }
  try {
    state.subtitleReview = await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/subtitle-studio/${episode}/review`);
    renderSubtitleCues();
    renderSubtitleArtifacts();
  } catch (error) {
    state.subtitleReview = null;
    renderSubtitleCues();
    els.subtitleStatus.textContent = translateApiError(error.message || String(error));
  }
}

function renderSubtitleStudio(preferredEpisode = 0) {
  const workspace = state.subtitleWorkspace;
  const episodes = workspace?.episodes || [];
  const tools = workspace?.tools || {};
  const current = preferredEpisode || selectedSubtitleEpisode();
  els.subtitleEpisode.replaceChildren(
    ...episodes.map((item) => {
      const option = document.createElement("option");
      option.value = String(item.episode);
      option.textContent = `EP${String(item.episode).padStart(2, "0")} · ${item.video_name}`;
      return option;
    })
  );
  if (episodes.some((item) => item.episode === current)) els.subtitleEpisode.value = String(current);
  const asr = tools.asr_ready ? "ASR 就绪" : "ASR 待配置";
  const burn = tools.burn_ready ? "libass 就绪" : "libass 不可用";
  const engine = tools.whisper_cpp ? "whisper.cpp" : tools.faster_whisper_model ? "faster-whisper（本地模型）" : "无本地引擎";
  els.subtitleTools.textContent = `${asr} · ${engine} · ${burn}${tools.notes?.length ? ` · ${tools.notes.join(" ")}` : ""}`;
  const episode = episodes.find((item) => item.episode === selectedSubtitleEpisode());
  if (episode) els.subtitleReference.value = episode.reference_text || "";
  const status = episode?.status || {};
  els.subtitleStatus.textContent = episode
    ? `${status.message || "尚未开始"}${status.progress != null ? ` · ${status.progress}%` : ""}${status.error ? ` · ${status.error}` : ""}`
    : "当前项目没有可识别的视频";
  const running = ["running", "queued", "retry_wait", "interrupted"].includes(status.status) || Boolean(state.currentTask?.stage?.startsWith("subtitle_"));
  const artifactNames = new Set((episode?.artifacts || []).map((item) => item.name));
  els.subtitleRunAsr.disabled = running || !episode || !tools.asr_ready;
  els.subtitleRunCorrect.disabled = running || !artifactNames.has("asr_raw.srt");
  els.subtitlePreviewButton.disabled = running || !tools.burn_ready || !artifactNames.has("subtitle_corrected.srt");
  els.subtitleBurnButton.disabled = running || !tools.burn_ready || !artifactNames.has("subtitle_corrected.srt");
  renderSubtitleArtifacts();
}

function renderSubtitleCues() {
  const cues = state.subtitleReview?.cues || [];
  els.subtitleCues.replaceChildren(
    ...(cues.length
      ? cues.map((cue) => {
          const row = document.createElement("tr");
          if (cue.changed) row.className = "subtitle-cue-changed";
          const timing = document.createElement("td");
          timing.textContent = `${cue.index}\n${formatSubtitleTime(cue.start_ms)} → ${formatSubtitleTime(cue.end_ms)}`;
          const original = document.createElement("td");
          original.textContent = cue.asr_text || "";
          const editCell = document.createElement("td");
          const textarea = document.createElement("textarea");
          textarea.rows = 2;
          textarea.value = cue.text || "";
          textarea.dataset.subtitleCue = String(cue.index);
          editCell.append(textarea);
          const record = document.createElement("td");
          record.textContent = cue.changed ? cue.reason || "已修改" : "未修改";
          row.append(timing, original, editCell, record);
          return row;
        })
      : [emptyRow(4, state.selectedProject ? "请先运行 ASR，或等待字幕结果" : "请选择项目")])
  );
}

function renderSubtitleArtifacts() {
  const episode = state.subtitleWorkspace?.episodes?.find((item) => item.episode === selectedSubtitleEpisode());
  const artifacts = episode?.artifacts || [];
  els.subtitleArtifacts.classList.toggle("is-empty", !artifacts.length);
  els.subtitleArtifacts.replaceChildren(
    ...(artifacts.length
      ? artifacts.map((artifact) => {
          const link = document.createElement("a");
          link.href = artifact.url;
          link.textContent = artifact.label;
          link.download = artifact.name;
          return link;
        })
      : [Object.assign(document.createElement("span"), { className: "subtitle-empty-state", textContent: "暂无产物" })])
  );
  const preview = artifacts.find((item) => item.name === "preview.jpg");
  if (preview) {
    els.subtitlePreviewImage.src = `${preview.url}?t=${Date.now()}`;
    els.subtitlePreviewImage.hidden = false;
  } else {
    els.subtitlePreviewImage.hidden = true;
    els.subtitlePreviewImage.removeAttribute("src");
  }
}

async function saveSubtitleReference() {
  const episode = selectedSubtitleEpisode();
  if (!state.selectedProject || !episode) return;
  await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/subtitle-studio/${episode}/reference`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: els.subtitleReference.value || "" }),
  });
  els.subtitleStatus.textContent = "台词参考已保存";
  await loadSubtitleWorkspace();
}

async function uploadSubtitleReference() {
  const file = els.subtitleReferenceFile.files?.[0];
  const episode = selectedSubtitleEpisode();
  if (!file || !state.selectedProject || !episode) return;
  const form = new FormData();
  form.append("file", file);
  await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/subtitle-studio/${episode}/reference-file`, { method: "POST", body: form });
  els.subtitleReference.value = await file.text();
  els.subtitleStatus.textContent = "台词参考文件已上传";
  await loadSubtitleWorkspace();
}

async function saveSubtitleCues() {
  const episode = selectedSubtitleEpisode();
  if (!state.selectedProject || !episode) return;
  const cues = [...els.subtitleCues.querySelectorAll("[data-subtitle-cue]")].map((input) => ({
    index: Number(input.dataset.subtitleCue),
    text: input.value,
  }));
  state.subtitleReview = await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/subtitle-studio/${episode}/cues`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cues }),
  });
  els.subtitleStatus.textContent = "人工修改已保存，时间轴未改变";
  renderSubtitleCues();
  await loadSubtitleWorkspace();
}

function subtitleRenderOptions() {
  return {
    font: els.subtitleFont.value || "Hiragino Sans GB",
    font_size: Number(els.subtitleFontSize.value || 48),
    style: els.subtitleStyle.value || "box",
    outline: Number(els.subtitleOutline.value || 3),
    margin_v: Number(els.subtitleMarginV.value || 120),
  };
}

async function startSubtitleStudioTask(action) {
  const episode = selectedSubtitleEpisode();
  if (!state.selectedProject || !episode) return;
  const body = action === "asr"
    ? { language: els.subtitleLanguage.value || "zh", force: els.subtitleForce.checked }
    : action === "preview" || action === "burn" ? subtitleRenderOptions() : {};
  try {
    const payload = await fetchJson(`/api/projects/${encodeURIComponent(state.selectedProject.id)}/subtitle-studio/${episode}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    state.currentTask = { stage: payload.stage, task_id: payload.task_id, status: payload.status || "queued" };
    els.subtitleStatus.textContent = "任务已提交，正在后台处理";
    startSubtitlePolling();
  } catch (error) {
    els.subtitleStatus.textContent = translateApiError(error.message || String(error));
  }
}

function startSubtitlePolling() {
  if (state.subtitlePollTimer) window.clearInterval(state.subtitlePollTimer);
  state.subtitlePollTimer = window.setInterval(async () => {
    if (!state.selectedProject) return;
    try {
      await loadTasks();
      await loadSubtitleWorkspace();
      if (!state.currentTask) {
        window.clearInterval(state.subtitlePollTimer);
        state.subtitlePollTimer = null;
      }
    } catch (_error) {
      // A later poll can recover from a transient request failure.
    }
  }, 2000);
}

function formatSubtitleTime(ms) {
  const total = Math.max(0, Number(ms || 0));
  const minutes = Math.floor(total / 60000);
  const seconds = Math.floor((total % 60000) / 1000);
  const millis = Math.floor(total % 1000);
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${String(millis).padStart(3, "0")}`;
}

async function pauseCurrentTask() {
  if (!state.selectedProject || !state.currentTask) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  state.currentTask = { ...state.currentTask, pause_requested: true };
  renderTaskHistory();
  try {
    await fetchJson(`/api/projects/${projectId}/tasks/current/pause`, { method: "POST" });
    await loadTasks();
    await refreshSelectedProjectStatus();
  } catch (error) {
    els.taskSummary.textContent = translateApiError(error.message || String(error));
  }
}

async function loadRules() {
  if (!els.rulesStatus) return;
  els.rulesStatus.textContent = "正在加载规则库...";
  try {
    const payload = await fetchJson("/api/workbench/rule-libraries");
    state.ruleLibraries = payload.libraries || [];
    if (!state.ruleLibraries.some((item) => item.id === state.selectedRuleLibraryId)) {
      state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
    }
    renderRulesEditor();
    renderRuleLibraryOptions();
    els.rulesStatus.textContent = "规则库已载入；确认剪辑时会优先按高强度关键词判定";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function loadRuleOptions() {
  try {
    const payload = await fetchJson("/api/workbench/rule-library-options");
    state.ruleLibraries = payload.libraries || [];
    if (!state.ruleLibraries.some((item) => item.id === state.selectedRuleLibraryId)) {
      state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
    }
    renderRuleLibraryOptions();
  } catch (error) {
    state.ruleLibraries = [];
    renderRuleLibraryOptions();
    els.settingsStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function saveRules() {
  if (!els.saveRules || !els.rulesEditor) return;
  const selected = currentRuleLibrary();
  if (!selected) return;
  els.saveRules.disabled = true;
  els.rulesStatus.textContent = "正在保存规则...";
  try {
    const library = collectWorkbenchRuleLibrary();
    const payload = await fetchJson(`/api/workbench/rule-libraries/${encodeURIComponent(library.id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(library),
    });
    state.ruleLibraries = state.ruleLibraries.map((item) => (item.id === payload.library.id ? payload.library : item));
    renderRulesEditor();
    renderRuleLibraryOptions();
    els.rulesStatus.textContent = "规则库已保存；确认剪辑或重跑切片时生效";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.saveRules.disabled = false;
  }
}

async function addRuleLibrary() {
  if (!els.addRuleLibrary) return;
  els.addRuleLibrary.disabled = true;
  els.rulesStatus.textContent = "正在新增规则库...";
  try {
    const payload = await fetchJson("/api/workbench/rule-libraries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "自定义名称" }),
    });
    state.ruleLibraries = payload.libraries || [];
    state.selectedRuleLibraryId = state.ruleLibraries[state.ruleLibraries.length - 1]?.id || state.selectedRuleLibraryId;
    renderRulesEditor();
    renderRuleLibraryOptions();
    els.rulesStatus.textContent = "规则库已新增";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.addRuleLibrary.disabled = false;
  }
}

async function deleteSelectedRuleLibrary() {
  if (!els.deleteRuleLibrary) return;
  const selected = currentRuleLibrary();
  if (!selected || state.ruleLibraries.length <= 1) return;
  const label = `规则库${selected.slot}-${selected.name || "自定义名称"}`;
  if (!window.confirm(`确认删除${label}？`)) return;
  els.deleteRuleLibrary.disabled = true;
  els.rulesStatus.textContent = "正在删除规则库...";
  try {
    const payload = await fetchJson(`/api/workbench/rule-libraries/${encodeURIComponent(selected.id)}`, {
      method: "DELETE",
    });
    state.ruleLibraries = payload.libraries || [];
    state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
    renderRulesEditor();
    renderRuleLibraryOptions();
    els.rulesStatus.textContent = "规则库已删除";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.deleteRuleLibrary.disabled = state.ruleLibraries.length <= 1;
  }
}

async function loadSettings() {
  els.settingsStatus.textContent = "正在检查运行环境...";
  els.refreshSettings.disabled = true;
  try {
    const payload = await fetchJson("/api/settings");
    state.settings = payload;
    renderSettings();
  } catch (error) {
    els.settingsStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.refreshSettings.disabled = false;
  }
}

async function saveSettings() {
  els.saveSettings.disabled = true;
  els.settingsStatus.textContent = "正在保存设置...";
  try {
    const [llmPayload, renderPayload] = await Promise.all([
      fetchJson("/api/settings/llm", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_key: els.llmApiKey.value.trim() || null,
          base_url: els.llmBaseUrl.value.trim() || null,
          model: els.llmModel.value.trim() || null,
          clear_api_key: Boolean(els.clearLlmKey.checked),
        }),
      }),
      fetchJson("/api/settings/render-preset", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          selected: els.renderPreset.value || "tiktok_720p",
        }),
      }),
    ]);
    state.settings = {
      ...(state.settings || {}),
      llm: llmPayload.llm,
      render: renderPayload.render,
    };
    els.llmApiKey.value = "";
    els.clearLlmKey.checked = false;
    renderSettings();
    els.settingsStatus.textContent = "设置已保存";
  } catch (error) {
    els.settingsStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.saveSettings.disabled = false;
  }
}

async function startPreprocess() {
  if (!state.selectedProject) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const retry = state.selectedProject.status === "failed";
  await startProjectProcess(projectId, { stage: "preprocess", force: retry, retry });
}

async function startSubtitleGeneration() {
  if (!state.selectedProject) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const retry = state.selectedProject.status === "failed";
  await startProjectProcess(projectId, { stage: "subtitle", force: retry, retry });
}

async function startFullPipeline() {
  if (!state.selectedProject) return;
  if (!validateClipGenerationOptions()) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const retry = state.selectedProject.status === "failed";
  const clipOptions = readClipGenerationOptions();
  await startProjectProcess(projectId, { stage: "full", force: retry, retry, ...clipOptions, only_auto_pass: false });
}

async function refreshClipsFromRules() {
  if (!state.selectedProject) return;
  if (!validateClipGenerationOptions()) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const retry = state.selectedProject.status === "failed";
  const clipOptions = readClipGenerationOptions();
  await startProjectProcess(projectId, { stage: "refresh_clips", force: true, retry, ...clipOptions, only_auto_pass: false });
}

function readClipGenerationOptions() {
  return {
    rule_library_id: state.selectedRuleLibraryId || null,
    target_clip_count: readOptionalPositiveInt(els.targetClipCount),
    min_clip_duration_sec: readOptionalNonNegativeNumber(els.minClipDurationSec),
    hook_usage_limits: {
      5: readPositiveInt(els.hookUsageStar5, 1),
      4: readPositiveInt(els.hookUsageStar4, 1),
      3: readPositiveInt(els.hookUsageStar3, 1),
      2: readPositiveInt(els.hookUsageStar2, 1),
      1: readPositiveInt(els.hookUsageStar1, 1),
    },
    breakpoint_usage_limit: readPositiveInt(els.breakpointUsageLimit, 1),
  };
}

function validateClipGenerationOptions() {
  for (const input of [els.targetClipCount, els.minClipDurationSec]) {
    if (input && !input.checkValidity()) {
      input.reportValidity();
      return false;
    }
  }
  return true;
}

function readOptionalPositiveInt(input) {
  const value = Number(input?.value || 0);
  if (!Number.isFinite(value) || value < 1) return null;
  return Math.floor(value);
}

function readOptionalNonNegativeNumber(input) {
  if (!input || input.value.trim() === "") return null;
  const value = Number(input.value);
  if (!Number.isFinite(value) || value < 0) return null;
  return value;
}

function readPositiveInt(input, fallback) {
  const value = Number(input?.value || fallback);
  if (!Number.isFinite(value) || value < 1) return fallback;
  return Math.floor(value);
}

async function applySelectedRuleLibrary() {
  if (!state.selectedRuleLibraryId) return;
  const library = currentRuleLibrary();
  if (library?.breakpoint && !strengthMapHasKeywords(library.breakpoint || {})) {
    throw new Error("Selected rule library has no breakpoint keywords");
  }
  await fetchJson(`/api/workbench/rule-libraries/${encodeURIComponent(state.selectedRuleLibraryId)}/apply`, {
    method: "POST",
  });
}

function strengthMapHasKeywords(map) {
  return [5, 4, 3, 2, 1].some((level) => {
    const items = map?.[String(level)] || map?.[level] || [];
    return Array.isArray(items) && items.some((item) => String(item || "").trim());
  });
}

async function startProjectProcess(projectId, body) {
  setProcessButtonsDisabled(true);
  try {
    const payload = await fetchJson(`/api/projects/${projectId}/process`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    state.currentTask = {
      stage: payload.stage || body.stage,
      task_id: payload.task_id || "",
      status: payload.status || "queued",
      pause_requested: false,
      created_at: new Date().toISOString(),
    };
    renderTaskHistory();
    startStatusPolling();
    await refreshSelectedProjectStatus();
  } catch (error) {
    renderProjectDetail();
    els.projectMessage.textContent = translateApiError(error.message || String(error));
  }
}

function startStatusPolling() {
  stopStatusPolling();
  state.statusTimer = window.setInterval(refreshSelectedProjectStatus, 2000);
}

function stopStatusPolling() {
  if (state.statusTimer) {
    window.clearInterval(state.statusTimer);
    state.statusTimer = null;
  }
}

async function refreshSelectedProjectStatus() {
  if (!state.selectedProject) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const [status, taskPayload] = await Promise.all([
    fetchJson(`/api/projects/${projectId}/status`),
    fetchJson(`/api/projects/${projectId}/tasks`),
  ]);
  state.selectedProject = { ...state.selectedProject, ...status, id: state.selectedProject.id };
  state.projects = state.projects.map((project) =>
    project.id === state.selectedProject.id ? { ...project, ...status, id: project.id } : project
  );
  applyTaskPayload(taskPayload);
  renderProjects();
  renderProjectDetail();
  renderTaskHistory();
  if (!["running", "queued", "retry_wait", "interrupted"].includes(status.status)) {
    stopStatusPolling();
    const selectedId = state.selectedProject.id;
    const [projectsPayload, clipPayload, reviewPayload, latestTaskPayload] = await Promise.all([
      fetchJson("/api/projects"),
      fetchJson(`/api/projects/${projectId}/clips`),
      fetchJson(`/api/projects/${projectId}/review`),
      fetchJson(`/api/projects/${projectId}/tasks`),
    ]);
    state.projects = projectsPayload.projects || [];
    state.selectedProject = {
      ...(state.projects.find((project) => project.id === selectedId) || state.selectedProject),
      ...status,
      id: selectedId,
    };
    applyReviewPayload(reviewPayload, clipPayload.clips || []);
    applyTaskPayload(latestTaskPayload);
    state.selectedClip = state.clips[0] || null;
    renderProjects();
    renderProjectDetail();
    renderTaskHistory();
    renderReviewControls();
    renderClips();
    renderPreview();
    await loadPairing();
  }
}

async function refreshReview() {
  if (!state.selectedProject) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const [clipPayload, reviewPayload] = await Promise.all([
    fetchJson(`/api/projects/${projectId}/clips`),
    fetchJson(`/api/projects/${projectId}/review`),
  ]);
  const selectedId = state.selectedClip?.id;
  applyReviewPayload(reviewPayload, clipPayload.clips || []);
  state.selectedClip = state.clips.find((clip) => clip.id === selectedId) || state.clips[0] || null;
  renderProjectDetail();
  renderReviewControls();
  renderClips();
  renderPreview();
}

function renderProjects() {
  const projects = filteredProjects();
  els.projectTotal.textContent = state.projectSearch ? `${projects.length}/${state.projects.length}` : String(state.projects.length);
  if (els.projectList) {
    els.projectList.replaceChildren(
      ...projects.map((project) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `project-row ${state.selectedProject?.id === project.id ? "active" : ""}`;
        button.addEventListener("click", () => selectProject(project.id));

        const main = document.createElement("span");
        main.className = "project-main";
        main.textContent = project.name || project.id;

        const meta = document.createElement("span");
        meta.className = "project-meta";
        meta.textContent = `${translateStatus(project.status)} · ${project.clip_count || 0} 个成片`;

        const badge = document.createElement("span");
        badge.className = `status-badge ${statusClass(project.status)}`;
        const progress = projectOverallProgress(project);
        badge.textContent = progress === null ? "进度异常" : `${progress}%`;

        button.append(main, meta, badge);
        return button;
      })
    );
  }
  if (!projects.length) {
    const row = document.createElement("tr");
    const empty = document.createElement("td");
    empty.colSpan = 7;
    empty.className = "empty-table-cell";
    empty.textContent = state.projectSearch ? "没有匹配的项目" : "暂无项目";
    row.append(empty);
    els.projectTable.replaceChildren(row);
    return;
  }
  els.projectTable.replaceChildren(
    ...projects.map((project) => {
      const row = document.createElement("tr");
      row.className = state.selectedProject?.id === project.id ? "selected" : "";
      row.addEventListener("click", () => selectProject(project.id));
      const configButton = document.createElement("button");
      configButton.type = "button";
      configButton.className = "link-button";
      configButton.textContent = "剧集配置";
      configButton.addEventListener("click", (event) => {
        event.stopPropagation();
        selectProject(project.id).then(() => navigateModule("episode"));
      });
      const clipsButton = document.createElement("button");
      clipsButton.type = "button";
      clipsButton.className = "link-button";
      clipsButton.textContent = `成片 ${project.clip_count || 0}`;
      clipsButton.addEventListener("click", (event) => {
        event.stopPropagation();
        selectProject(project.id).then(() => navigateModule("clips"));
      });
      const deleteButton = document.createElement("button");
      deleteButton.type = "button";
      deleteButton.className = "link-button danger-link";
      deleteButton.textContent = "删除";
      deleteButton.addEventListener("click", (event) => deleteProject(project, event));
      row.append(
        cell(project.name || project.id, "clip-name"),
        cell(project.created_by || "本地用户"),
        cell(formatDate(project.created_at)),
        progressCell(project),
        actionButtonCell(configButton),
        actionButtonCell(clipsButton),
        actionButtonCell(deleteButton)
      );
      return row;
    })
  );
}

function filteredProjects() {
  const query = normalizeSearchText(state.projectSearch);
  if (!query) return state.projects;
  return state.projects.filter((project) => normalizeSearchText(projectSearchText(project)).includes(query));
}

function projectSearchText(project) {
  return [
    project.name,
    project.display_name,
    project.created_by || "本地用户",
    project.created_at,
    formatDate(project.created_at),
  ]
    .filter(Boolean)
    .join(" ");
}

function renderProjectDetail() {
  const project = state.selectedProject;
  if (!project) {
    renderEmptyProject();
    return;
  }
  els.projectTitle.textContent = project.name || project.id;
  els.projectMessage.textContent = translatePipelineMessage(project.message || project.status || "");
  const progress = projectOverallProgress(project);
  els.progressFill.style.width = `${progress === null ? 0 : progress}%`;
  els.progressLabel.textContent = progress === null ? "进度异常" : `${progress}%`;
  els.clipCount.textContent = String(filteredClips().length);
  const isRunning = ["running", "queued", "retry_wait", "interrupted"].includes(project.status);
  setProcessButtonsDisabled(isRunning);
  els.downloadDiagnostics.disabled = false;
  els.startPreprocess.textContent = project.status === "failed" ? "重试预处理" : "预处理";
  els.startSubtitle.textContent = project.status === "failed" ? "重试生成字幕" : "自动生成字幕";
  els.startFull.textContent = project.status === "failed" ? "重试剪辑" : "确认剪辑";
  if (els.refreshClips) els.refreshClips.textContent = project.status === "failed" ? "重试切片" : "重跑切片";
}

function renderClips() {
  const clips = filteredClips();
  els.clipCount.textContent = `${clips.length}/${state.clips.length}`;
  els.clipTable.replaceChildren(
    ...clips.map((clip) => {
      const row = document.createElement("tr");
      row.className = `${state.selectedClip?.id === clip.id ? "selected" : ""} ${clip.review_status === "rejected" ? "muted-row" : ""}`;
      row.addEventListener("click", () => {
        state.selectedClip = clip;
        renderClips();
        renderPreview();
      });

      row.append(
        cell(shortClipName(clip.id), "clip-name"),
        cell(formatDuration(clip.duration_ms)),
        cell(String(clip.segment_count || 0)),
        reviewStatusCell(clip),
        actionCell(clip)
      );
      return row;
    })
  );
  if (!clips.some((clip) => clip.id === state.selectedClip?.id)) {
    state.selectedClip = clips[0] || state.clips[0] || null;
    renderPreview();
  }
}

function renderPreview() {
  const clip = state.selectedClip;
  if (!clip) {
    els.video.removeAttribute("src");
    els.video.load();
    els.downloadLink.classList.add("disabled");
    els.downloadLink.href = "#";
    els.approveClip.disabled = true;
    els.rejectClip.disabled = true;
    setAdjustButtonsDisabled(true);
    syncTimelineAdjustControls(null);
    els.clipMeta.textContent = "未选择成片";
    els.recipeMeta.textContent = "未选择成片";
    return;
  }
  els.video.src = clipVideoUrl(clip);
  els.downloadLink.href = clip.download_url;
  els.downloadLink.classList.remove("disabled");
  els.approveClip.disabled = false;
  els.rejectClip.disabled = false;
  setAdjustButtonsDisabled(false);
  syncTimelineAdjustControls(clip);
  els.clipMeta.textContent = `预览360p · 下载${clip.width}x${clip.height} · ${formatDuration(clip.duration_ms)} · ${clip.segment_count} 段 · ${translateReviewStatus(clip.review_status)}`;
  renderRecipeMeta(clip);
}

function renderPairing(pairing) {
  state.pairing = pairing || null;
  renderUploadManagement(pairing);
  const episodes = pairing?.episodes || [];
  if (!episodes.length) {
    const unpaired = pairing?.unpaired_files || [];
    if (unpaired.length) {
      els.pairingList.innerHTML = `<div class="pairing-note">已上传，但文件名未识别出剧集号。请使用 EP1.mp4、1.mp4、01.srt 这类命名。</div><div class="pairing-note">未匹配：${unpaired.map(escapeHtml).join(", ")}</div>`;
      return;
    }
    els.pairingList.textContent = "还没有匹配到剧集文件";
    return;
  }
  const rows = episodes.map((item) => {
    const video = item.video_present ? item.video : "缺少视频";
    const subtitle = subtitleFileLabel(item);
    return `<div class="pairing-row"><strong>EP${String(item.episode).padStart(2, "0")}</strong><span>${escapeHtml(video)}</span><span>${subtitle}</span></div>`;
  });
  if (pairing.unpaired_files?.length) {
    rows.push(`<div class="pairing-note">未匹配：${pairing.unpaired_files.map(escapeHtml).join(", ")}</div>`);
  }
  els.pairingList.innerHTML = rows.join("");
}

function setUploadControlsDisabled(disabled) {
  if (els.uploadFiles) els.uploadFiles.disabled = disabled;
  if (els.uploadSubmit) els.uploadSubmit.disabled = disabled;
  if (els.refreshPairing) els.refreshPairing.disabled = disabled;
}

function renderUploadManagement(pairing) {
  if (!els.uploadManagement) return;
  const summary = pairing?.summary || {};
  const episodes = pairing?.episodes || [];
  const status = uploadProgressText(pairing, state.selectedProject);
  const videoZip = (summary.video_zip_files || []).join("、") || "未上传";
  const srtZip = (summary.srt_zip_files || []).join("、") || "未上传";
  const generatedSrtCount = Number(summary.generated_srt_count || 0);
  els.uploadManagement.innerHTML = `
    <div class="upload-stat"><strong>完成进度</strong><span>${escapeHtml(status)}</span></div>
    <div class="upload-stat"><strong>上传剧集数量</strong><span>${Number(summary.video_count ?? episodes.filter((item) => item.video_present).length)}</span></div>
    <div class="upload-stat"><strong>剧集文件 zip</strong><span>${escapeHtml(videoZip)}</span></div>
    <div class="upload-stat"><strong>SRT 文件 zip</strong><span>${escapeHtml(srtZip)}${generatedSrtCount ? ` · 已生成 ${generatedSrtCount} 个 SRT` : ""}</span></div>
  `;
}

function uploadProgressText(pairing, project) {
  const summary = pairing?.summary || {};
  const videoCount = Number(summary.video_count || 0);
  const srtCount = Number(summary.srt_count || 0);
  const hasVideoZip = Boolean((summary.video_zip_files || []).length);
  const hasSrtZip = Boolean((summary.srt_zip_files || []).length);
  const generatedSrtCount = Number(summary.generated_srt_count || 0);
  const subtitleStage = project?.stages?.subtitle;
  if (srtCount || hasSrtZip) return "字幕已上传";
  if (generatedSrtCount || subtitleStage?.status === "completed") return "字幕已生成";
  if (videoCount || hasVideoZip) return "剧集已上传";
  return "待上传物料";
}

function subtitleFileLabel(item) {
  if (item.uploaded_srt_present || item.srt_source === "uploaded") {
    return `<span class="file-chip">${escapeHtml(item.uploaded_srt || item.srt || "已上传 SRT")}</span><span class="source-note">已上传</span>`;
  }
  if (item.generated_srt_present || item.srt_source === "generated") {
    const filename = escapeHtml(item.generated_srt || item.srt || "已生成 SRT");
    const href = item.generated_srt_download_url ? escapeHtml(item.generated_srt_download_url) : "";
    const file = href ? `<a class="file-chip" href="${href}" download>${filename}</a>` : `<span class="file-chip">${filename}</span>`;
    return `${file}<span class="source-note">自动生成</span>`;
  }
  return `<span class="muted">待生成字幕</span>`;
}

function renderEmptyProject() {
  els.projectTitle.textContent = "项目";
  els.projectMessage.textContent = "暂无项目";
  els.progressFill.style.width = "0%";
  els.progressLabel.textContent = "0%";
  els.clipCount.textContent = "0";
  setProcessButtonsDisabled(true);
  els.downloadDiagnostics.disabled = true;
  els.startPreprocess.textContent = "预处理";
  els.startSubtitle.textContent = "自动生成字幕";
  els.startFull.textContent = "确认剪辑";
  if (els.refreshClips) els.refreshClips.textContent = "重跑切片";
  state.reviewItems = [];
  state.reviewCounts = {};
  state.reviewFacets = {};
  state.currentTask = null;
  state.taskHistory = [];
  state.pairing = null;
  renderUploadManagement(null);
  els.pairingList.textContent = "请选择项目后上传物料";
  els.clipTable.replaceChildren();
  renderTaskHistory();
  renderReviewControls();
  renderPreview();
}

function renderError(error) {
  els.projectTitle.textContent = "接口错误";
  els.projectMessage.textContent = translateApiError(error.message || String(error));
  els.progressFill.style.width = "0%";
  els.progressLabel.textContent = "0%";
}

function renderRulesEditor() {
  if (!els.rulesEditor) return;
  renderRuleLibraries();
  const library = currentRuleLibrary();
  if (!library) {
    els.rulesEditor.textContent = "暂无规则库";
    return;
  }
  const nameLabel = document.createElement("label");
  nameLabel.className = "rule-library-name";
  nameLabel.textContent = "规则库名称";
  const nameInput = document.createElement("input");
  nameInput.type = "text";
  nameInput.value = library.name || "自定义名称";
  nameInput.dataset.ruleLibraryName = "true";
  nameLabel.append(nameInput);
  els.rulesEditor.replaceChildren(
    nameLabel,
    strengthRuleGroup("hook", "Hook 开头规则", library.hook || {}),
    strengthRuleGroup("breakpoint", "断点结尾规则", library.breakpoint || {})
  );
}

function renderRuleLibraries() {
  if (!els.ruleLibraryList) return;
  if (!state.ruleLibraries.some((item) => item.id === state.selectedRuleLibraryId)) {
    state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
  }
  if (els.deleteRuleLibrary) els.deleteRuleLibrary.disabled = state.ruleLibraries.length <= 1;
  els.ruleLibraryList.replaceChildren(
    ...state.ruleLibraries.map((library) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `rule-library-button ${library.id === state.selectedRuleLibraryId ? "active" : ""}`;
      button.textContent = `规则库${library.slot}-${library.name || "自定义名称"}`;
      button.addEventListener("click", () => {
        state.selectedRuleLibraryId = library.id;
        renderRulesEditor();
        renderRuleLibraryOptions();
      });
      return button;
    })
  );
}

function renderRuleLibraryOptions() {
  if (!els.clipRuleLibrary) return;
  if (!state.ruleLibraries.some((item) => item.id === state.selectedRuleLibraryId)) {
    state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
  }
  const options = state.ruleLibraries.map((library) => {
    const option = document.createElement("option");
    option.value = library.id;
    option.textContent = `规则库${library.slot}-${library.name || "自定义名称"}`;
    return option;
  });
  els.clipRuleLibrary.replaceChildren(...options);
  if (options.length) els.clipRuleLibrary.value = state.selectedRuleLibraryId;
}

function currentRuleLibrary() {
  return state.ruleLibraries.find((item) => item.id === state.selectedRuleLibraryId) || state.ruleLibraries[0] || null;
}

function strengthRuleGroup(kind, title, values) {
  const group = document.createElement("div");
  group.className = "strength-rule-group";
  const heading = document.createElement("h4");
  heading.textContent = title;
  group.append(heading);
  for (const level of [5, 4, 3, 2, 1]) {
    const label = document.createElement("label");
    label.className = "rule-textarea";
    label.textContent = `强度${level}级关键词`;
    const textarea = document.createElement("textarea");
    textarea.rows = 4;
    textarea.value = (values[String(level)] || []).join("\n");
    textarea.dataset.strengthKind = kind;
    textarea.dataset.strengthLevel = String(level);
    label.append(textarea);
    group.append(label);
  }
  return group;
}

function collectWorkbenchRuleLibrary() {
  if (!els.rulesEditor) return { id: "rule_1", slot: 1, name: "自定义名称", hook: {}, breakpoint: {} };
  const library = currentRuleLibrary();
  const output = {
    id: library?.id || "rule_1",
    slot: library?.slot || 1,
    name: els.rulesEditor.querySelector("[data-rule-library-name]")?.value.trim() || "自定义名称",
    hook: {},
    breakpoint: {},
  };
  for (const kind of ["hook", "breakpoint"]) {
    for (const level of [5, 4, 3, 2, 1]) {
      const textarea = els.rulesEditor.querySelector(
        `textarea[data-strength-kind="${kind}"][data-strength-level="${level}"]`
      );
      output[kind][String(level)] = uniqueLines(textarea?.value || "");
    }
  }
  return output;
}

function renderSettings() {
  const settings = state.settings || {};
  const llm = settings.llm || {};
  const render = settings.render || {};
  const environment = settings.environment || {};
  const summary = environment.summary || {};
  els.llmBaseUrl.value = llm.base_url || "https://api.openai.com/v1";
  els.llmModel.value = llm.model || "gpt-4.1-mini";
  els.llmApiKey.placeholder = llm.masked_key
    ? `已保存 ${llm.masked_key}，留空表示不修改`
    : "粘贴 API Key，保存后不再回显明文";
  const llmText = llm.configured ? `LLM 已配置（${translateSettingsSource(llm.source)}）` : "LLM 未配置（本地模式可用）";
  renderRenderPresetOptions(render);
  const renderText = render.effective ? renderPresetSummary(render) : "投放预设未配置";
  const envText = Number(summary.total || 0)
    ? `依赖 ${summary.ok || 0}/${summary.total || 0} 通过`
    : "暂无依赖自检结果";
  els.settingsStatus.textContent = `${llmText} · ${renderText} · ${envText}`;
  renderEnvironmentChecks(environment.checks || []);
}

function renderRenderPresetOptions(render) {
  const profiles = render.profiles || {};
  const options = Object.entries(profiles).map(([key, profile]) => {
    const option = document.createElement("option");
    option.value = key;
    option.textContent = renderPresetOptionLabel(key, profile);
    return option;
  });
  if (!options.length) {
    const option = document.createElement("option");
    option.value = "tiktok_720p";
    option.textContent = "TikTok/Reels 720p · 720x1280";
    options.push(option);
  }
  els.renderPreset.replaceChildren(...options);
  els.renderPreset.value = render.selected || options[0]?.value || "tiktok_720p";
}

function renderPresetOptionLabel(key, profile) {
  const label = profile.label || key;
  const size = profile.target_width && profile.target_height ? `${profile.target_width}x${profile.target_height}` : "原始尺寸";
  const quality = profile.video_bitrate ? `${profile.video_bitrate}` : `CRF ${profile.crf ?? 20}`;
  return `${label} · ${size} · ${quality}`;
}

function renderPresetSummary(render) {
  const effective = render.effective || {};
  const profile = render.profiles?.[render.selected] || {};
  const label = profile.label || render.selected || "自定义";
  const size = effective.target_width && effective.target_height ? `${effective.target_width}x${effective.target_height}` : "原始尺寸";
  const quality = effective.video_bitrate ? `码率 ${effective.video_bitrate}` : `CRF ${effective.crf ?? 20}`;
  return `投放 ${label}（${size} · ${quality} · 音频 ${effective.audio_bitrate || "默认"}）`;
}

function renderTaskHistory() {
  const current = state.currentTask;
  const history = state.taskHistory || [];
  if (els.pauseTask) {
    els.pauseTask.hidden = !current;
    els.pauseTask.disabled = !current || Boolean(current.pause_requested);
    els.pauseTask.textContent = current?.pause_requested ? "暂停中" : "暂停任务";
    els.pauseTask.title = current
      ? current.pause_requested
        ? "已提交暂停请求，当前安全步骤完成后停止"
        : "请求当前任务在下一个安全检查点暂停"
      : "";
  }
  els.taskSummary.replaceChildren();
  if (current) {
    const text = document.createElement("span");
    const progress = Number(current.progress || 0);
    const progressLabel = progress ? ` · ${progress}%` : "";
    const messageLabel = current.message ? ` · ${translatePipelineMessage(current.message)}` : "";
    text.textContent = current.pause_requested
      ? `正在暂停：${translateTaskStage(current.stage)}${progressLabel} · 当前步骤结束后停止`
      : `${translateTaskStatus(current.status || "running")}：${translateTaskStage(current.stage)}${progressLabel}${messageLabel || ` · 任务 ${shortTaskId(current.task_id)}`}`;
    els.taskSummary.append(text);
  } else if (history.length) {
    const latest = history[0];
    els.taskSummary.textContent = `最近任务：${translateTaskStage(latest.stage)} · ${translateTaskStatus(latest.status)} · ${formatDateTime(latest.finished_at || latest.updated_at || latest.created_at)}`;
  } else {
    els.taskSummary.textContent = state.selectedProject ? "暂无任务历史" : "请选择一个项目";
  }
  els.taskList.replaceChildren(
    ...history.slice(0, 8).map((task) => {
      const item = document.createElement("div");
      item.className = `task-row ${task.status || "unknown"}`;
      const main = document.createElement("div");
      main.className = "task-main";
      const title = document.createElement("strong");
      title.textContent = `${task.is_current ? "当前任务" : "历史任务"} · ${translateTaskStage(task.stage)}`;
      const meta = document.createElement("span");
      meta.textContent = `${formatDateTime(task.created_at)}${task.finished_at ? ` → ${formatDateTime(task.finished_at)}` : ""}`;
      main.append(title, meta);

      const badge = document.createElement("span");
      badge.className = "task-badge";
      badge.textContent = task.history_label === "历史失败" ? "历史失败" : translateTaskStatus(task.status);
      item.append(main, badge);

      if (task.error) {
        const error = document.createElement("div");
        error.className = "task-error";
        error.textContent = translateApiError(task.error);
        item.append(error);
      } else if (task.message) {
        const message = document.createElement("div");
        message.className = "task-message";
        message.textContent = translatePipelineMessage(task.message);
        item.append(message);
      }
      return item;
    })
  );
}

function renderEnvironmentChecks(checks) {
  if (!checks.length) {
    els.envChecks.textContent = "暂无自检结果";
    return;
  }
  els.envChecks.replaceChildren(
    ...checks.map((check) => {
      const presentation = environmentCheckPresentation(check);
      const item = document.createElement("div");
      item.className = `env-check ${presentation.tone}`;
      const name = document.createElement("strong");
      name.textContent = translateCheckName(check.name);
      const detail = document.createElement("span");
      detail.textContent = presentation.detail;
      const badge = document.createElement("span");
      badge.className = "env-check-badge";
      badge.textContent = presentation.badge;
      item.append(name, detail, badge);
      return item;
    })
  );
}

function environmentCheckPresentation(check) {
  if (check.ok) {
    return { tone: "check-ok", badge: "正常", detail: translateCheckDetail(check) };
  }
  const limitedCapabilities = {
    ffmpeg_libass: {
      badge: "字幕受限",
      detail: "当前 FFmpeg 未包含 libass 字幕滤镜；普通剪辑可用，但无法烧录硬字幕。",
    },
    PaddleOCR: {
      badge: "OCR 受限",
      detail: "PaddleOCR 未安装；不影响 ASR，但无法进行画面文字校验。",
    },
    paddlepaddle: {
      badge: "OCR 受限",
      detail: "PaddlePaddle 运行时未安装；PaddleOCR 功能不可用。",
    },
  };
  if (limitedCapabilities[check.name]) {
    return { tone: "check-warning", ...limitedCapabilities[check.name] };
  }
  if (check.name === "OpenCV") {
    return {
      tone: "check-bad",
      badge: "功能缺失",
      detail: "OpenCV 未安装；完整流水线的片头 / 标题帧识别不可用。",
    };
  }
  return { tone: "check-bad", badge: "未安装", detail: translateCheckDetail(check) };
}

function translateCheckDetail(check) {
  const detail = String(check.detail || "");
  if (detail === "installed") return "已安装";
  if (detail === "missing") return "未安装";
  if (detail === "libass filters available") return "libass 字幕滤镜可用";
  if (detail === "libass filters missing") return "未检测到 libass 字幕滤镜";
  return detail;
}

function ruleGroup(kind, title, rules, patterns) {
  const group = document.createElement("div");
  group.className = "rule-group";
  const heading = document.createElement("h4");
  heading.textContent = title;
  group.append(heading);
  const configs = rules.patterns || {};
  for (const [pattern, label] of patterns) {
    group.append(ruleCard(kind, pattern, label, configs[pattern] || {}));
  }
  if (kind === "hook") {
    group.append(ruleTextareaCard(kind, "strong_tension_keywords", "强张力词", rules.strong_tension_keywords || []));
    group.append(ruleTextareaCard(kind, "weak_tension_keywords", "弱张力词", rules.weak_tension_keywords || []));
  } else {
    group.append(ruleTextareaCard(kind, "false_positive", "断点误判短语", rules.false_positive || []));
  }
  return group;
}

function ruleCard(kind, pattern, label, config) {
  const card = document.createElement("div");
  card.className = "rule-card";
  card.dataset.kind = kind;
  card.dataset.pattern = pattern;

  const header = document.createElement("div");
  header.className = "rule-card-header";
  const title = document.createElement("strong");
  title.textContent = label;
  const starLabel = document.createElement("label");
  starLabel.textContent = "星级";
  const star = document.createElement("input");
  star.type = "number";
  star.min = "1";
  star.max = "5";
  star.value = String(config.star || 4);
  star.className = "rule-star";
  star.dataset.field = "star";
  starLabel.append(star);
  header.append(title, starLabel);
  card.append(header);

  if (pattern === "visual") {
    const visualRow = document.createElement("div");
    visualRow.className = "rule-inline-fields";
    const gapLabel = document.createElement("label");
    gapLabel.textContent = "静默毫秒";
    const gap = document.createElement("input");
    gap.type = "number";
    gap.min = "0";
    gap.value = String(config.silence_gap_ms || 3000);
    gap.dataset.field = "silence_gap_ms";
    gapLabel.append(gap);
    const confirmLabel = document.createElement("label");
    confirmLabel.textContent = "需人工确认";
    const confirm = document.createElement("input");
    confirm.type = "checkbox";
    confirm.checked = config.needs_visual_confirm !== false;
    confirm.dataset.field = "needs_visual_confirm";
    confirmLabel.append(confirm);
    visualRow.append(gapLabel, confirmLabel);
    card.append(visualRow);
    return card;
  }

  card.append(ruleTextarea(kind, pattern, "keywords", "关键词", config.keywords || []));
  if (kind === "hook" && pattern === "emotion") {
    card.append(ruleTextarea(kind, pattern, "false_positive", "误判短语", config.false_positive || []));
  }
  if (kind === "hook" && pattern === "suspense") {
    card.append(ruleTextarea(kind, pattern, "ellipsis_patterns", "悬念符号", config.ellipsis_patterns || []));
  }
  return card;
}

function ruleTextareaCard(kind, field, label, value) {
  const card = document.createElement("div");
  card.className = "rule-card";
  card.append(ruleTextarea(kind, "", field, label, value));
  return card;
}

function ruleTextarea(kind, pattern, field, label, value) {
  const wrapper = document.createElement("label");
  wrapper.className = "rule-textarea";
  wrapper.textContent = label;
  const textarea = document.createElement("textarea");
  textarea.rows = Math.max(3, Math.min(8, (value || []).length || 3));
  textarea.value = (value || []).join("\n");
  textarea.dataset.kind = kind;
  textarea.dataset.pattern = pattern;
  textarea.dataset.field = field;
  wrapper.append(textarea);
  return wrapper;
}

function collectRulesFromEditor() {
  if (!els.rulesEditor) return { hook: { patterns: {} }, breakpoint: { patterns: {} } };
  const rules = {
    hook: {
      patterns: {},
      strong_tension_keywords: listFromTextarea("hook", "", "strong_tension_keywords"),
      weak_tension_keywords: listFromTextarea("hook", "", "weak_tension_keywords"),
    },
    breakpoint: {
      patterns: {},
      false_positive: listFromTextarea("breakpoint", "", "false_positive"),
    },
  };
  for (const card of els.rulesEditor.querySelectorAll(".rule-card[data-kind][data-pattern]")) {
    const kind = card.dataset.kind;
    const pattern = card.dataset.pattern;
    if (!kind || !pattern) continue;
    const config = { star: Number(card.querySelector("[data-field='star']")?.value || 4) };
    if (pattern === "visual") {
      config.silence_gap_ms = Number(card.querySelector("[data-field='silence_gap_ms']")?.value || 3000);
      config.needs_visual_confirm = Boolean(card.querySelector("[data-field='needs_visual_confirm']")?.checked);
    } else {
      config.keywords = listFromTextarea(kind, pattern, "keywords");
      if (kind === "hook" && pattern === "emotion") {
        config.false_positive = listFromTextarea(kind, pattern, "false_positive");
      }
      if (kind === "hook" && pattern === "suspense") {
        config.ellipsis_patterns = listFromTextarea(kind, pattern, "ellipsis_patterns");
      }
    }
    rules[kind].patterns[pattern] = config;
  }
  return rules;
}

function listFromTextarea(kind, pattern, field) {
  if (!els.rulesEditor) return [];
  const selector = pattern
    ? `textarea[data-kind="${kind}"][data-pattern="${pattern}"][data-field="${field}"]`
    : `textarea[data-kind="${kind}"][data-pattern=""][data-field="${field}"]`;
  const textarea = els.rulesEditor.querySelector(selector);
  return uniqueLines(textarea?.value || "");
}

function uniqueLines(value) {
  const seen = new Set();
  const lines = [];
  for (const raw of String(value || "").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || seen.has(line)) continue;
    seen.add(line);
    lines.push(line);
  }
  return lines;
}

function cell(text, className = "") {
  const td = document.createElement("td");
  if (className) td.className = className;
  td.textContent = text;
  return td;
}

function actionButtonCell(button) {
  const td = document.createElement("td");
  td.className = "table-action";
  td.append(button);
  return td;
}

function progressCell(project) {
  const td = document.createElement("td");
  const wrap = document.createElement("div");
  wrap.className = "mini-progress";
  const track = document.createElement("span");
  const fill = document.createElement("i");
  const progress = projectOverallProgress(project);
  fill.style.width = `${progress === null ? 0 : progress}%`;
  track.append(fill);
  const label = document.createElement("b");
  label.textContent = `${progress === null ? "进度异常" : `${progress}%`} · ${translateStatus(project.status)}`;
  wrap.append(track, label);
  td.append(wrap);
  return td;
}

function projectOverallProgress(project) {
  const active = ["running", "queued", "retry_wait", "interrupted"].includes(project?.status);
  const raw = project?.overall_progress ?? (active ? undefined : project?.progress);
  const progress = Number(raw);
  if (raw === undefined || raw === null || !Number.isFinite(progress) || progress < 0 || progress > 100) {
    console.error("Project runtime status is missing a valid overall_progress", project);
    return null;
  }
  return Math.round(progress);
}

function reviewStatusCell(clip) {
  const td = document.createElement("td");
  const badge = document.createElement("span");
  badge.className = `review-badge ${clip.review_status || ""}`;
  badge.textContent = translateReviewStatus(clip.review_status);
  td.append(badge);
  if (clip.warnings?.length) {
    const warn = document.createElement("span");
    warn.className = "inline-warning";
    warn.textContent = "需检查";
    td.append(warn);
  }
  const risks = clipRiskFlags(clip);
  if (risks.length) {
    const risk = document.createElement("span");
    risk.className = "inline-warning";
    risk.textContent = `风险${risks.length}`;
    td.append(risk);
  }
  return td;
}

function actionCell(clip) {
  const td = document.createElement("td");
  td.className = "table-action";
  const link = document.createElement("a");
  link.href = clip.download_url;
  link.download = "";
  link.textContent = "下载";
  link.addEventListener("click", (event) => event.stopPropagation());
  td.append(link);
  return td;
}

async function reviewSelectedClip(status) {
  if (!state.selectedProject || !state.selectedClip) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const clipId = encodeURIComponent(state.selectedClip.id);
  const payload = await fetchJson(`/api/projects/${projectId}/clips/${clipId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  applyReviewPayload(payload.review, state.clips);
  state.selectedClip = state.clips.find((clip) => clip.id === decodeURIComponent(clipId)) || state.selectedClip;
  renderProjectDetail();
  renderReviewControls();
  renderClips();
  renderPreview();
}

async function adjustSelectedClip(startDeltaMs, endDeltaMs, note = "手动微调") {
  if (!state.selectedProject || !state.selectedClip) return;
  if (!startDeltaMs && !endDeltaMs) return;
  const selectedId = state.selectedClip.id;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const clipId = encodeURIComponent(selectedId);
  setAdjustButtonsDisabled(true);
  els.clipMeta.textContent = "正在重裁当前成片...";
  try {
    const payload = await fetchJson(`/api/projects/${projectId}/clips/${clipId}/adjust`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        start_delta_ms: startDeltaMs,
        end_delta_ms: endDeltaMs,
        note,
      }),
    });
    applyReviewPayload(payload.review, state.clips);
    const renderedClipId = payload.adjustment?.rendered?.output_path
      ? String(payload.adjustment.rendered.output_path).split("/").pop().replace(/\.[^.]+$/, "")
      : selectedId;
    state.selectedClip =
      state.clips.find((clip) => clip.id === renderedClipId) ||
      state.clips.find((clip) => clip.id === selectedId || clip.recipe_id === state.selectedClip?.recipe_id) ||
      state.clips[0] ||
      null;
    renderProjectDetail();
    renderReviewControls();
    renderClips();
    renderPreview();
  } catch (error) {
    els.clipMeta.textContent = translateApiError(error.message || String(error));
    setAdjustButtonsDisabled(false);
  }
}

async function applyTimelineAdjust() {
  if (!state.selectedClip) return;
  const current = clipAdjustmentOffsets(state.selectedClip);
  const desiredStart = Number(els.adjustStartRange.value || 0);
  const desiredEnd = Number(els.adjustEndRange.value || 0);
  await adjustSelectedClip(desiredStart - current.start, desiredEnd - current.end, "拖拽微调");
}

async function batchApproveFiltered() {
  if (!state.selectedProject) return;
  const clips = filteredClips().filter((clip) => clip.review_status !== "approved");
  if (!clips.length) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  const payload = await fetchJson(`/api/projects/${projectId}/review/batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ clip_ids: clips.map((clip) => clip.id), status: "approved" }),
  });
  applyReviewPayload(payload.review, state.clips);
  state.selectedClip = state.clips.find((clip) => clip.id === clips[0].id) || state.clips[0] || null;
  renderProjectDetail();
  renderReviewControls();
  renderClips();
  renderPreview();
}

async function exportApprovedClips() {
  if (!state.selectedProject) return;
  els.exportApproved.disabled = true;
  const oldText = els.exportApproved.textContent;
  els.exportApproved.textContent = "打包中";
  try {
    const projectId = encodeURIComponent(state.selectedProject.id);
    const payload = await fetchJson(`/api/projects/${projectId}/exports/approved`, {
      method: "POST",
    });
    if (payload.export?.download_url) {
      window.location.href = payload.export.download_url;
    }
  } catch (error) {
    els.reviewSummary.textContent = translateApiError(error.message || String(error));
  } finally {
    els.exportApproved.textContent = oldText;
    renderReviewControls();
  }
}

function exportReviewList() {
  if (!state.selectedProject) return;
  const params = new URLSearchParams({
    status: state.reviewFilter,
    risk: state.riskFilter,
    hook: state.hookFilter,
    breakpoint: state.breakpointFilter,
  });
  const projectId = encodeURIComponent(state.selectedProject.id);
  window.location.href = `/api/drama/projects/${projectId}/exports/review-list.csv?${params.toString()}`;
}

function downloadDiagnostics() {
  if (!state.selectedProject) return;
  const projectId = encodeURIComponent(state.selectedProject.id);
  window.location.href = `/api/drama/projects/${projectId}/exports/diagnostics.zip`;
}

function applyReviewPayload(reviewPayload, fallbackClips) {
  state.reviewItems = reviewPayload?.items || [];
  state.reviewCounts = reviewPayload?.counts || {};
  state.reviewFacets = reviewPayload?.facets || {};
  state.clips = state.reviewItems.length
    ? state.reviewItems.map((item) => ({
        ...(item.clip || {}),
        recipe: item.recipe || null,
        decision: item.decision || null,
        review_status: item.review_status || "auto_pass",
        source_status: item.source_status || "auto_pass",
        priority_score: item.priority_score || 0,
        coherence_score: item.coherence_score || 0,
        duration_tier: item.duration_tier || "",
        review_reasons: item.review_reasons || [],
        signals: item.signals || {},
      }))
    : (fallbackClips || []).map((clip) => ({
        ...clip,
        review_status: clip.review_status || "auto_pass",
        source_status: clip.source_status || "auto_pass",
        priority_score: clip.priority_score || 0,
        coherence_score: clip.coherence_score || 0,
        duration_tier: clip.duration_tier || "",
        review_reasons: clip.review_reasons || [],
        signals: clip.signals || {},
      }));
}

function syncTimelineAdjustControls(clip) {
  const offsets = clip ? clipAdjustmentOffsets(clip) : { start: 0, end: 0 };
  els.adjustStartRange.value = String(clampTimelineOffset(offsets.start));
  els.adjustEndRange.value = String(clampTimelineOffset(offsets.end));
  renderTimelineAdjustValues();
}

function renderTimelineAdjustValues() {
  const start = Number(els.adjustStartRange.value || 0);
  const end = Number(els.adjustEndRange.value || 0);
  const current = state.selectedClip ? clipAdjustmentOffsets(state.selectedClip) : { start: 0, end: 0 };
  els.adjustStartValue.textContent = formatSignedSeconds(start);
  els.adjustEndValue.textContent = formatSignedSeconds(end);
  els.applyTimelineAdjust.disabled = !state.selectedClip || (start === current.start && end === current.end);
}

function clipAdjustmentOffsets(clip) {
  const adjustment = clip?.decision?.adjustment || {};
  return {
    start: Number(adjustment.start_offset_ms || 0),
    end: Number(adjustment.end_offset_ms || 0),
  };
}

function clampTimelineOffset(value) {
  return Math.max(-10000, Math.min(10000, Math.round(Number(value || 0) / 100) * 100));
}

function applyTaskPayload(taskPayload) {
  state.currentTask = taskPayload?.current || null;
  state.taskHistory = Array.isArray(taskPayload?.history) ? taskPayload.history : [];
}

function renderReviewControls() {
  els.filterButtons.forEach((button) => {
    button.classList.toggle("active", (button.dataset.reviewFilter || "all") === state.reviewFilter);
  });
  updateReviewFacetLabels();
  els.riskFilter.value = state.riskFilter;
  els.hookFilter.value = state.hookFilter;
  els.breakpointFilter.value = state.breakpointFilter;
  const counts = state.reviewCounts || {};
  const clips = filteredClips();
  const activeFilters = activeReviewFilterLabels();
  els.reviewSummary.textContent = state.clips.length
    ? `待审 ${counts.needs_review || 0} · 自动 ${counts.auto_pass || 0} · 通过 ${counts.approved || 0} · 淘汰 ${counts.rejected || 0} · 当前 ${clips.length}/${state.clips.length}${activeFilters.length ? ` · ${activeFilters.join(" / ")}` : ""}`
    : "暂无审核队列";
  els.exportReviewList.disabled = !clips.length;
  els.batchApprove.disabled = !clips.some((clip) => clip.review_status !== "approved");
  els.exportApproved.disabled = !Number(counts.approved || 0);
  els.clearReviewFilters.disabled =
    state.reviewFilter === "all" &&
    state.riskFilter === "all" &&
    state.hookFilter === "all" &&
    state.breakpointFilter === "all";
}

function filteredClips() {
  return state.clips.filter(
    (clip) =>
      matchesReviewStatusFilter(clip) &&
      matchesRiskFilter(clip) &&
      matchesHookFilter(clip) &&
      matchesBreakpointFilter(clip)
  );
}

function matchesReviewStatusFilter(clip) {
  return state.reviewFilter === "all" || clip.review_status === state.reviewFilter;
}

function matchesRiskFilter(clip) {
  if (state.riskFilter === "all") return true;
  const risks = clipRiskFlags(clip);
  if (state.riskFilter === "has_risk") return risks.length > 0;
  if (state.riskFilter === "high_risk") return isHighRiskClip(clip);
  return risks.includes(state.riskFilter);
}

function matchesHookFilter(clip) {
  return state.hookFilter === "all" || clip.signals?.hook?.pattern === state.hookFilter;
}

function matchesBreakpointFilter(clip) {
  return state.breakpointFilter === "all" || clip.signals?.breakpoint?.pattern === state.breakpointFilter;
}

function clipRiskFlags(clip) {
  return clip.signals?.risk_flags || clip.review_reasons || [];
}

function isHighRiskClip(clip) {
  return clip.review_status === "needs_review" || clipRiskFlags(clip).length >= 2 || Number(clip.coherence_score || 10) < 7;
}

function activeReviewFilterLabels() {
  const labels = [];
  if (state.reviewFilter !== "all") labels.push(translateReviewStatus(state.reviewFilter));
  if (state.riskFilter !== "all") labels.push(translateRiskFilter(state.riskFilter));
  if (state.hookFilter !== "all") labels.push(`Hook ${translateHookPattern(state.hookFilter)}`);
  if (state.breakpointFilter !== "all") labels.push(`断点 ${translateBreakpointPattern(state.breakpointFilter)}`);
  return labels;
}

function updateReviewFacetLabels() {
  const facets = state.reviewFacets || {};
  const riskCounts = facets.risk_flags || {};
  setOptionText(els.riskFilter, "all", "全部风险");
  setOptionText(els.riskFilter, "has_risk", `有风险${facetCount(facets.has_risk)}`);
  setOptionText(els.riskFilter, "high_risk", `高风险${facetCount(facets.high_risk)}`);
  setOptionText(els.riskFilter, "cross_episode", `跨集${facetCount(riskCounts.cross_episode)}`);
  setOptionText(els.riskFilter, "needs_visual_confirm", `视觉确认${facetCount(riskCounts.needs_visual_confirm)}`);

  const hookCounts = facets.hook_patterns || {};
  for (const option of els.hookFilter.options) {
    if (option.value === "all") {
      option.textContent = "全部 Hook";
    } else {
      option.textContent = `${translateHookPattern(option.value)}${facetCount(hookCounts[option.value])}`;
    }
  }

  const breakpointCounts = facets.breakpoint_patterns || {};
  for (const option of els.breakpointFilter.options) {
    if (option.value === "all") {
      option.textContent = "全部断点";
    } else {
      option.textContent = `${translateBreakpointPattern(option.value)}${facetCount(breakpointCounts[option.value])}`;
    }
  }
}

function setOptionText(select, value, text) {
  const option = Array.from(select.options).find((item) => item.value === value);
  if (option) option.textContent = text;
}

function facetCount(value) {
  const count = Number(value || 0);
  return count ? ` ${count}` : "";
}

function normalizeSearchText(value) {
  return String(value || "")
    .trim()
    .toLowerCase()
    .replace(/\s+/g, " ");
}

function renderRecipeMeta(clip) {
  const recipe = clip.recipe || {};
  const segments = Array.isArray(recipe.segments) ? recipe.segments : [];
  const reasons = clip.review_reasons?.length ? clip.review_reasons.map(translateReviewReason).join("、") : "无";
  const lines = [
    `<div><strong>优先级</strong><span>${formatScore(clip.priority_score)}</span></div>`,
    `<div><strong>连贯性</strong><span>${clip.coherence_score || "未评分"}</span></div>`,
    `<div><strong>时长档</strong><span>${clip.duration_tier || "未分档"}</span></div>`,
    `<div><strong>来源状态</strong><span>${translateReviewStatus(clip.source_status)}</span></div>`,
    `<div><strong>风险原因</strong><span>${escapeHtml(reasons)}</span></div>`,
    renderSignalPanel(clip),
    `<div><strong>片段</strong><span>${escapeHtml(formatSegments(segments))}</span></div>`,
  ];
  if (clip.decision?.updated_at) {
    lines.push(`<div><strong>人工记录</strong><span>${translateReviewStatus(clip.decision.status)} ${escapeHtml(clip.decision.note || "")}</span></div>`);
  }
  if (clip.decision?.adjustment) {
    const adjustment = clip.decision.adjustment;
    lines.push(
      `<div><strong>微调</strong><span>起点 ${formatSignedSeconds(adjustment.start_offset_ms)} · 终点 ${formatSignedSeconds(adjustment.end_offset_ms)}</span></div>`
    );
  }
  els.recipeMeta.innerHTML = lines.join("");
}

function renderSignalPanel(clip) {
  const signals = clip.signals || {};
  const cards = [];
  if (signals.hook) {
    const hook = signals.hook;
    cards.push(
      signalCard({
        title: "Hook",
        rating: starRating(hook.star),
        meta: `EP${padEpisode(hook.episode)} · ${formatSignalTime(hook.time_ms)} · ${translateHookPattern(hook.pattern)}`,
        text: [
          hook.text,
          hook.followup_text ? `后续：${hook.followup_text}` : `后续张力：${translateTension(hook.followup_tension)}`,
        ].filter(Boolean).join(" / "),
        chips: [
          ...(hook.matched_keywords || []),
          ...(hook.needs_visual_confirm ? ["needs_visual_confirm"] : []),
          ...(hook.risk_flags || []),
        ],
      })
    );
  }
  if (signals.breakpoint) {
    const breakpoint = signals.breakpoint;
    cards.push(
      signalCard({
        title: "断点",
        rating: starRating(breakpoint.star),
        meta: `EP${padEpisode(breakpoint.episode)} · ${formatSignalTime(breakpoint.time_ms)} · ${translateBreakpointPattern(breakpoint.pattern)}`,
        text: breakpoint.text,
        chips: [...(breakpoint.matched_keywords || []), ...(breakpoint.risk_flags || [])],
      })
    );
  }
  if (signals.coherence) {
    const coherence = signals.coherence;
    cards.push(
      signalCard({
        title: "连贯性",
        rating: `${coherence.score || "未评分"}/10`,
        meta: `${translateCoherenceMethod(coherence.method)} · ${translateReviewStatus(coherence.review_status)}`,
        text: [coherence.evidence, coherence.shared_characters?.length ? `共同角色：${coherence.shared_characters.join("、")}` : ""]
          .filter(Boolean)
          .join(" / "),
        chips: [...(coherence.review_reasons || []), ...(coherence.shared_keywords || [])],
      })
    );
  }
  const risks = signals.risk_flags || [];
  const riskChips = risks.length
    ? `<div class="signal-risk-row">${risks.map((risk) => `<span>${escapeHtml(translateReviewReason(risk))}</span>`).join("")}</div>`
    : "";
  if (!cards.length && !riskChips) {
    return `<div class="signal-panel"><strong>审核信号</strong><span>暂无打点信号</span></div>`;
  }
  return `<div class="signal-panel"><strong>审核信号</strong><div>${riskChips}<div class="signal-card-grid">${cards.join("")}</div></div></div>`;
}

function signalCard({ title, rating, meta, text, chips }) {
  const seenChips = new Set();
  const chipHtml = (chips || [])
    .filter(Boolean)
    .map((chip) => {
      const label = translateSignalChip(chip);
      if (seenChips.has(label)) return "";
      seenChips.add(label);
      return `<span class="signal-chip ${signalChipClass(chip, label)}">${escapeHtml(label)}</span>`;
    })
    .filter(Boolean)
    .join("");
  return `
    <section class="signal-card">
      <header class="signal-card-header">
        <div class="signal-card-title-row">
          <h4>${escapeHtml(title)}</h4>
          <span class="signal-rating">${escapeHtml(rating || "")}</span>
        </div>
        <small>${escapeHtml(meta || "")}</small>
      </header>
      <p>${escapeHtml(text || "暂无文本")}</p>
      ${chipHtml ? `<div class="signal-chips">${chipHtml}</div>` : ""}
    </section>
  `;
}

function starRating(value) {
  const score = Math.max(0, Math.min(5, Number(value || 0)));
  return `${"★".repeat(score)}${"☆".repeat(5 - score)}`;
}

function formatSignalTime(ms) {
  const seconds = Math.round((Number(ms) || 0) / 1000);
  if (seconds < 60) return `${seconds}秒`;
  return `${Math.floor(seconds / 60)}分${String(seconds % 60).padStart(2, "0")}秒`;
}

function signalChipClass(rawValue, label) {
  const value = String(rawValue || "").toLowerCase();
  const text = String(label || "").toLowerCase();
  if (value === "die" || text === "die") return "danger";
  if (value === "needs_visual_confirm" || label === "需人工确认画面") return "warning";
  return "";
}

async function fetchJson(url, options = undefined) {
  const requestUrl = String(url).startsWith("/api/") ? `/api/drama${String(url).slice(4)}` : url;
  const response = await fetch(requestUrl, { credentials: "include", ...(options || {}) });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      detail = payload.detail || detail;
    } catch (_error) {
      // Keep status text fallback.
    }
    if (response.status === 401 && !String(url).startsWith("/api/auth/")) {
      showLogin("登录已过期，请重新登录");
    }
    const requestError = new Error(detail);
    requestError.status = response.status;
    throw requestError;
  }
  return response.json();
}

function setApiStatus(text, tone) {
  if (!els.apiStatus) return;
  els.apiStatus.textContent = text;
  els.apiStatus.className = tone;
}

function setAdjustButtonsDisabled(disabled) {
  els.adjustButtons.forEach((button) => {
    button.disabled = disabled;
  });
  els.adjustStartRange.disabled = disabled;
  els.adjustEndRange.disabled = disabled;
  els.resetTimelineAdjust.disabled = disabled;
  if (disabled) {
    els.applyTimelineAdjust.disabled = true;
  } else {
    renderTimelineAdjustValues();
  }
}

function setProcessButtonsDisabled(disabled) {
  els.startPreprocess.disabled = disabled || !state.selectedProject;
  els.startSubtitle.disabled = disabled || !state.selectedProject;
  els.startFull.disabled = disabled || !state.selectedProject;
  if (els.refreshClips) els.refreshClips.disabled = disabled || !state.selectedProject;
}

function clipVideoUrl(clip) {
  const baseUrl = clip.preview_url || clip.download_url;
  const stamp = clip.decision?.adjustment?.updated_at || clip.duration_ms || "";
  return stamp ? `${baseUrl}?v=${encodeURIComponent(stamp)}` : baseUrl;
}

function statusClass(status) {
  if (status === "completed") return "ok";
  if (status === "failed") return "bad";
  if (status === "running") return "running";
  return "muted";
}

function translateStatus(status) {
  const labels = {
    completed: "已完成",
    failed: "失败",
    running: "运行中",
    pending: "待处理",
    queued: "已排队",
    retry_wait: "等待重试",
    interrupted: "等待恢复",
    cancelled: "已取消",
    paused: "已暂停",
    skipped: "已跳过",
    unknown: "未知",
  };
  return labels[status] || (status ? String(status) : labels.unknown);
}

function translateClipStatus(status) {
  const labels = {
    rendered: "已生成",
    ready: "就绪",
    failed: "失败",
  };
  return labels[status] || translateStatus(status);
}

function translateTaskStage(stage) {
  const labels = {
    preprocess: "预处理",
    subtitle: "自动生成字幕",
    full: "完整流水线",
    refresh_clips: "重跑切片",
    subtitle_asr: "字幕 ASR",
    subtitle_correct: "字幕校对",
    subtitle_preview: "字幕预览",
    subtitle_burn: "字幕烧录",
    unknown: "未知任务",
  };
  return labels[stage] || stage || labels.unknown;
}

function translateTaskStatus(status) {
  const labels = {
    running: "运行中",
    completed: "已完成",
    paused: "已暂停",
    failed: "失败",
    queued: "已排队",
    unknown: "未知",
  };
  return labels[status] || translateStatus(status);
}

function translateReviewStatus(status) {
  const labels = {
    needs_review: "待审",
    auto_pass: "自动通过",
    approved: "已通过",
    rejected: "已淘汰",
  };
  return labels[status] || translateClipStatus(status || "ready");
}

function translateReviewReason(reason) {
  const labels = {
    cross_episode: "跨集拼接",
    needs_visual_confirm: "需人工确认画面",
    missing_coherence_check: "缺少连贯性检查",
    no_shared_character_detected: "未检测到共同角色",
    low_story_keyword_overlap: "剧情关键词重合低",
    wide_episode_gap: "集数跨度偏大",
    sparse_dialogue_context: "对白上下文偏少",
    manual_continuity_review: "需人工确认剧情衔接",
  };
  return labels[reason] || reason;
}

function translateRiskFilter(value) {
  const labels = {
    has_risk: "有风险",
    high_risk: "高风险",
    cross_episode: "跨集",
    needs_visual_confirm: "视觉确认",
  };
  return labels[value] || translateReviewReason(value);
}

function translateHookPattern(pattern) {
  const labels = {
    emotion: "情绪冲突",
    supernatural: "超自然/重生",
    identity: "身份揭露",
    visual: "无台词视觉",
    suspense: "悬念开头",
  };
  return labels[pattern] || pattern || "未知";
}

function translateBreakpointPattern(pattern) {
  const labels = {
    suspense_reveal: "悬念揭露",
    sudden_action: "突然动作",
    identity_expose: "身份暴露",
    relation_shift: "关系变化",
  };
  return labels[pattern] || pattern || "未知";
}

function translateCoherenceMethod(method) {
  const labels = {
    single_episode: "单集",
    heuristic: "本地判断",
    llm: "LLM 判断",
    heuristic_after_llm_error: "LLM 失败后本地判断",
  };
  return labels[method] || method || "未知";
}

function translateTension(tension) {
  const labels = {
    strong: "强",
    weak: "弱",
    unknown: "未知",
  };
  return labels[tension] || tension || "未知";
}

function translateSignalChip(value) {
  return translateReviewReason(value);
}

function translateSettingsSource(source) {
  const labels = {
    local: "页面设置",
    environment: "环境变量",
    none: "未配置",
  };
  return labels[source] || source || "未知";
}

function translateUserRole(role) {
  const labels = {
    admin: "管理员",
    user: "普通用户",
  };
  return labels[role] || role || "普通用户";
}

function translateCheckName(name) {
  const labels = {
    ffmpeg: "FFmpeg",
    ffprobe: "FFprobe",
    ffmpeg_libass: "字幕滤镜",
    pydantic: "Pydantic",
    PyYAML: "PyYAML",
    rapidfuzz: "RapidFuzz",
    Pillow: "Pillow",
    "faster-whisper": "faster-whisper",
    PaddleOCR: "PaddleOCR",
    paddlepaddle: "PaddlePaddle",
    OpenCV: "OpenCV",
  };
  return labels[name] || name;
}

function translatePipelineMessage(message) {
  const text = String(message || "");
  const shortfallMatch = text.match(/^Generated (\d+)\/(\d+) clip recipe\(s\); shortfall (\d+): (.+)$/);
  if (shortfallMatch) {
    return `已生成 ${shortfallMatch[1]}/${shortfallMatch[2]} 个切片方案；差额 ${shortfallMatch[3]}：${translateShortfallReason(shortfallMatch[4])}`;
  }
  const targetMatch = text.match(/^Generated (\d+)\/(\d+) clip recipe\(s\)$/);
  if (targetMatch) {
    return `已生成 ${targetMatch[1]}/${targetMatch[2]} 个切片方案`;
  }
  const patterns = [
    [/^Project created$/, "项目已创建"],
    [/^Queued preprocess$/, "已排队预处理"],
    [/^Queued subtitle generation$/, "已排队自动生成字幕"],
    [/^Queued full pipeline$/, "已排队运行完整流水线"],
    [/^Queued clip refresh$/, "已排队重跑切片"],
    [/^Preprocessing (\d+) episode\(s\)$/, "正在预处理 $1 集"],
    [/^Preprocessed (\d+) episode\(s\)$/, "已预处理 $1 集"],
    [/^Preparing episode subtitles$/, "正在准备剧集字幕"],
    [/^Preparing subtitle generation: 0\/(\d+)$/, "准备生成字幕：0/$1"],
    [/^Loaded (\d+) uploaded subtitle file\(s\)$/, "已载入 $1 个上传字幕文件"],
    [/^Generated (\d+) subtitle file\(s\)$/, "已生成 $1 个字幕文件"],
    [/^Generated (\d+) subtitle file\(s\); skipped (\d+) existing file\(s\)$/, "字幕生成完成：新生成 $1 集，跳过已存在 $2 集"],
    [/^Detecting hooks and breakpoints$/, "正在检测钩子和断点"],
    [/^Detected (\d+) hooks and (\d+) breakpoints$/, "已检测到 $1 个钩子和 $2 个断点"],
    [/^Detecting poster\/title cards$/, "正在检测片头标题卡"],
    [/^Detected (\d+)\/(\d+) poster segments$/, "已检测到 $1/$2 个片头段"],
    [/^Checking story coherence$/, "正在检查剧情连贯性"],
    [/^Checked (\d+) episode pair\(s\)$/, "已检查 $1 组剧集衔接"],
    [/^Generating clip variants$/, "正在生成切片候选"],
    [/^Generated (\d+) clip recipe\(s\)$/, "已生成 $1 个切片方案"],
    [/^Rendering clip outputs$/, "正在裁剪输出成片"],
    [/^Rendered (\d+) clip\(s\)$/, "已输出 $1 个成片"],
  ];
  for (const [pattern, replacement] of patterns) {
    if (pattern.test(text)) return text.replace(pattern, replacement);
  }
  return translateStatus(text) || text;
}

function translateShortfallReason(reason) {
  const labels = {
    no_hook_candidates: "Hook 候选不足",
    no_breakpoint_candidates: "断点候选不足",
    no_legal_combinations: "没有合法 Hook/断点组合",
    hook_and_breakpoint_usage_exhausted: "Hook 与断点次数均已耗尽",
    hook_usage_exhausted: "Hook 使用次数已耗尽",
    breakpoint_usage_exhausted: "断点使用次数已耗尽",
    no_unused_legal_combinations: "合法且不重复的组合已用完",
    unknown_shortfall: "候选或次数不足",
  };
  return labels[String(reason || "")] || reason || "候选或次数不足";
}

function translateApiError(message) {
  return String(message || "")
    .replace("Project already exists", "项目已存在")
    .replace("Project not found", "项目不存在")
    .replace("Clip not found", "成片不存在")
    .replace("Export not found", "导出包不存在")
    .replace("Project task already running: full", "当前项目已有完整流水线正在运行")
    .replace("Project task already running: subtitle", "当前项目已有字幕生成任务正在运行")
    .replace("Project task already running: refresh_clips", "当前项目已有重跑切片任务正在运行")
    .replace("Project task already running: preprocess", "当前项目已有预处理正在运行")
    .replace("Project task already running", "当前项目已有任务正在运行")
    .replace("No running task", "当前没有运行中的任务")
    .replace("Paused by user", "用户已暂停任务")
    .replace("No approved clips to export", "还没有已通过成片可下载")
    .replace("Project render inputs not found", "缺少重裁所需的字幕或视频元数据")
    .replace("Preprocessed videos not found; run preprocess or full pipeline first", "缺少预处理视频，请先运行预处理或完整流水线")
    .replace("Episode subtitles not found; run full pipeline or upload SRT files first", "缺少剧集字幕，请先上传 SRT 或运行完整流水线")
    .replace("No episode subtitle JSON files found; run full pipeline first", "没有可用字幕 JSON，请先运行完整流水线")
    .replace("Clip recipe not found", "找不到成片方案")
    .replace("Adjustment leaves clip shorter than 1 second", "微调后成片短于 1 秒")
    .replace("Stage must be one of: preprocess, subtitle, full, refresh_clips", "阶段必须是：预处理、自动生成字幕、完整流水线或重跑切片")
    .replace("Stage must be one of: preprocess, full", "阶段必须是：预处理或完整流水线")
    .replace("LLM base URL must start with http:// or https://", "LLM Base URL 必须以 http:// 或 https:// 开头")
    .replace("LLM model cannot be empty", "LLM 模型不能为空")
    .replace("Invalid render preset", "投放预设无效")
    .replace("Unknown render preset", "找不到投放预设")
    .replace("Unknown rule library", "找不到规则库")
    .replace("Selected rule library has no breakpoint keywords", "所选规则库没有断点关键词，请选择默认规则或补充断点规则")
    .replace("At least one rule library is required", "至少需要保留一个规则库")
    .replace("Invalid upload filename", "上传文件名无效")
    .replace("Invalid zip file", "ZIP 文件无效")
    .replace("Authentication required", "请先登录")
    .replace("Invalid username or password", "账号或密码错误")
    .replace("Admin permission required", "需要管理员权限")
    .replace("User already exists", "用户已存在")
    .replace("User not found", "用户不存在")
    .replace("Username cannot be empty", "账号不能为空")
    .replace("Username is too long", "账号过长")
    .replace("Invalid username", "账号格式无效")
    .replace("Invalid user role", "用户权限无效")
    .replace("Password must be at least 6 characters", "密码至少 6 位")
    .replace("Cannot delete current user", "不能删除当前登录账号")
    .replace("Cannot delete last admin", "不能删除最后一个管理员");
}

function formatDuration(ms) {
  const seconds = Math.round((Number(ms) || 0) / 1000);
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  return minutes ? `${minutes}:${String(remaining).padStart(2, "0")}` : `${remaining} 秒`;
}

function formatScore(value) {
  const number = Number(value || 0);
  return number ? number.toFixed(2) : "未评分";
}

function formatSignedSeconds(ms) {
  const seconds = (Number(ms || 0) / 1000).toFixed(1);
  const prefix = Number(ms || 0) > 0 ? "+" : "";
  return `${prefix}${seconds} 秒`;
}

function starText(value) {
  const count = Math.max(0, Math.min(5, Number(value || 0)));
  return count ? "★".repeat(count) : "未评级";
}

function padEpisode(value) {
  return String(value || 0).padStart(2, "0");
}

function formatDateTime(value) {
  if (!value) return "未知时间";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDate(value) {
  if (!value) return "未知日期";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 10);
  return date.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

function shortTaskId(value) {
  return String(value || "").slice(0, 8) || "未知";
}

function formatSegments(segments) {
  if (!segments.length) return "无片段信息";
  return segments
    .map((segment) => {
      const episode = String(segment.episode || 0).padStart(2, "0");
      return `EP${episode} ${formatDuration(segment.end_ms - segment.start_ms)}`;
    })
    .join(" / ");
}

function shortClipName(id) {
  return String(id || "")
    .replace(/^recipe_/, "")
    .replace(/hook_ep/g, "钩 EP")
    .replace(/__bp_ep/g, " · 断 EP")
    .slice(0, 80);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
