document.documentElement.dataset.theme = new URLSearchParams(window.location.search).get("theme") || "dark";
window.addEventListener("message", (event) => {
  if (event.origin !== window.location.origin) return;
  if (event.data?.type !== "eva-theme" || !["light", "dark"].includes(event.data?.theme)) return;
  document.documentElement.dataset.theme = event.data.theme;
});

const state = {
  authenticated: false,
  currentUser: null,
  ruleLibraries: [],
  selectedRuleLibraryId: "rule_1",
};

const els = {
  loginScreen: document.querySelector("#admin-login-screen"),
  loginForm: document.querySelector("#admin-login-form"),
  loginUsername: document.querySelector("#admin-login-username"),
  loginPassword: document.querySelector("#admin-login-password"),
  loginMessage: document.querySelector("#admin-login-message"),
  shell: document.querySelector("#rules-admin-shell"),
  status: document.querySelector("#rules-admin-status"),
  user: document.querySelector("#rules-admin-user"),
  logout: document.querySelector("#rules-admin-logout"),
  refreshRules: document.querySelector("#admin-refresh-rules"),
  addRuleLibrary: document.querySelector("#admin-add-rule-library"),
  deleteRuleLibrary: document.querySelector("#admin-delete-rule-library"),
  saveRules: document.querySelector("#admin-save-rules"),
  applyRules: document.querySelector("#admin-apply-rules"),
  rulesStatus: document.querySelector("#admin-rules-status"),
  ruleLibraryList: document.querySelector("#admin-rule-library-list"),
  rulesEditor: document.querySelector("#admin-rules-editor"),
};

els.loginForm?.addEventListener("submit", (event) => login(event));
els.logout?.addEventListener("click", () => logout());
els.refreshRules?.addEventListener("click", () => loadRules());
els.addRuleLibrary?.addEventListener("click", () => addRuleLibrary());
els.deleteRuleLibrary?.addEventListener("click", () => deleteSelectedRuleLibrary());
els.saveRules?.addEventListener("click", () => saveRules());
els.applyRules?.addEventListener("click", () => applySelectedRuleLibrary());

bootstrapAuth();

async function bootstrapAuth() {
  try {
    const payload = await fetchJson("/api/auth/me");
    if (payload.authenticated && payload.user?.role === "admin") {
      showApp(payload.user);
      await loadRules();
      return;
    }
    if (payload.authenticated) {
      showLogin("当前账号不是管理员");
      return;
    }
  } catch (_error) {
    // Fall through to login screen.
  }
  showLogin();
}

async function login(event) {
  event.preventDefault();
  const username = els.loginUsername.value.trim();
  const password = els.loginPassword.value;
  setLoginMessage("正在登录...", "muted");
  try {
    const payload = await fetchJson("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    els.loginPassword.value = "";
    if ((payload.user || payload)?.role !== "admin") {
      setLoginMessage("当前账号不是管理员", "bad");
      return;
    }
    showApp(payload.user || payload);
    await loadRules();
  } catch (error) {
    setLoginMessage(translateApiError(error.message || String(error)), "bad");
  }
}

async function logout() {
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "include" });
  } catch (_error) {
    // Keep logout local even if the session has already expired.
  }
  window.top.location.href = "/";
}

function showApp(user) {
  state.authenticated = true;
  state.currentUser = user;
  document.body.classList.remove("auth-pending");
  document.body.classList.add("is-authenticated");
  els.loginScreen.hidden = true;
  els.shell.hidden = false;
  els.user.textContent = `当前账号：${user.username || ""} · 管理员`;
}

function showLogin(message = "") {
  state.authenticated = false;
  state.currentUser = null;
  document.body.classList.add("auth-pending");
  document.body.classList.remove("is-authenticated");
  els.shell.hidden = true;
  els.loginScreen.hidden = false;
  setLoginMessage(message || "请输入管理员账号", message ? "muted" : "");
  els.loginPassword.value = "";
  els.loginUsername.focus();
}

function setLoginMessage(message, tone = "") {
  els.loginMessage.textContent = message;
  els.loginMessage.className = `login-message ${tone || ""}`.trim();
}

async function loadRules() {
  els.rulesStatus.textContent = "正在加载规则库...";
  try {
    const payload = await fetchJson("/api/workbench/rule-libraries");
    state.ruleLibraries = payload.libraries || [];
    if (!state.ruleLibraries.some((item) => item.id === state.selectedRuleLibraryId)) {
      state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
    }
    renderRulesEditor();
    els.status.textContent = `已加载 ${state.ruleLibraries.length} 个规则库`;
    els.rulesStatus.textContent = "规则库已载入";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  }
}

async function saveRules() {
  const selected = currentRuleLibrary();
  if (!selected) return;
  els.saveRules.disabled = true;
  els.rulesStatus.textContent = "正在保存规则库...";
  try {
    const library = collectWorkbenchRuleLibrary();
    const payload = await fetchJson(`/api/workbench/rule-libraries/${encodeURIComponent(library.id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(library),
    });
    state.ruleLibraries = state.ruleLibraries.map((item) => (item.id === payload.library.id ? payload.library : item));
    renderRulesEditor();
    els.rulesStatus.textContent = "规则库已保存";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.saveRules.disabled = false;
  }
}

async function addRuleLibrary() {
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
    els.rulesStatus.textContent = "规则库已新增";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.addRuleLibrary.disabled = false;
  }
}

async function deleteSelectedRuleLibrary() {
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
    els.rulesStatus.textContent = "规则库已删除";
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.deleteRuleLibrary.disabled = state.ruleLibraries.length <= 1;
  }
}

async function applySelectedRuleLibrary() {
  const selected = currentRuleLibrary();
  if (!selected) return;
  els.applyRules.disabled = true;
  els.rulesStatus.textContent = "正在设置默认规则...";
  try {
    await fetchJson(`/api/workbench/rule-libraries/${encodeURIComponent(selected.id)}/apply`, { method: "POST" });
    els.rulesStatus.textContent = `已设为默认规则：规则库${selected.slot}-${selected.name || "自定义名称"}`;
  } catch (error) {
    els.rulesStatus.textContent = translateApiError(error.message || String(error));
  } finally {
    els.applyRules.disabled = false;
  }
}

function renderRulesEditor() {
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
  if (!state.ruleLibraries.some((item) => item.id === state.selectedRuleLibraryId)) {
    state.selectedRuleLibraryId = state.ruleLibraries[0]?.id || "rule_1";
  }
  els.deleteRuleLibrary.disabled = state.ruleLibraries.length <= 1;
  els.ruleLibraryList.replaceChildren(
    ...state.ruleLibraries.map((library) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `rule-library-button ${library.id === state.selectedRuleLibraryId ? "active" : ""}`;
      button.textContent = `规则库${library.slot}-${library.name || "自定义名称"}`;
      button.addEventListener("click", () => {
        state.selectedRuleLibraryId = library.id;
        renderRulesEditor();
      });
      return button;
    })
  );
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

function uniqueLines(value) {
  const seen = new Set();
  const output = [];
  for (const line of String(value || "").split(/\r?\n/)) {
    const item = line.trim();
    const key = item.toLowerCase();
    if (!item || seen.has(key)) continue;
    seen.add(key);
    output.push(item);
  }
  return output;
}

async function fetchJson(url, options = {}) {
  const requestUrl = String(url).startsWith("/api/") ? `/api/drama${String(url).slice(4)}` : url;
  const response = await fetch(requestUrl, { credentials: "include", ...options });
  if (response.status === 401 && !String(url).startsWith("/api/auth/")) {
    showLogin("登录已过期，请重新登录");
    throw new Error("Authentication required");
  }
  let payload = {};
  try {
    payload = await response.json();
  } catch (_error) {
    payload = {};
  }
  if (!response.ok) {
    throw new Error(payload.detail || `HTTP ${response.status}`);
  }
  return payload;
}

function translateApiError(message) {
  return String(message || "")
    .replace("Authentication required", "请先登录")
    .replace("Invalid username or password", "账号或密码错误")
    .replace("Admin permission required", "需要管理员权限")
    .replace("Rule admin is only available on this computer", "规则库后台仅允许本机访问")
    .replace("Unknown rule library", "找不到规则库")
    .replace("Selected rule library has no breakpoint keywords", "所选规则库没有断点关键词，请补充断点规则")
    .replace("At least one rule library is required", "至少需要保留一个规则库");
}
