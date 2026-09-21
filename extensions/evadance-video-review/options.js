const DEFAULT_BASE = "http://127.0.0.1:8000";

async function load() {
  const { baseUrl } = await chrome.storage.sync.get({ baseUrl: DEFAULT_BASE });
  document.getElementById("baseUrl").value = baseUrl || DEFAULT_BASE;
}

document.getElementById("save").addEventListener("click", async () => {
  const raw = document.getElementById("baseUrl").value.trim().replace(/\/+$/, "");
  const baseUrl = raw || DEFAULT_BASE;
  await chrome.storage.sync.set({ baseUrl });
  document.getElementById("msg").textContent = `已保存：${baseUrl}`;
});

void load();
