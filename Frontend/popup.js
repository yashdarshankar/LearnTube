const BASE = "http://127.0.0.1:5000";
const SPEED_URL = `${BASE}/speed`;
const CAM_STATUS_URL = `${BASE}/camera/status`;
const CAM_ENABLE_URL = `${BASE}/camera/enable`;
const CAM_DISABLE_URL = `${BASE}/camera/disable`;

const DEFAULTS = { minSpeed: 0.5, maxSpeed: 1.25, pollMs: 3000 };

const $ = (id) => document.getElementById(id);
const set = (id, text, cls = "") => { const n = $(id); n.textContent = text; n.className = cls; };

const getConfig = () => new Promise(r => chrome.storage.sync.get(DEFAULTS, r));
const saveConfig = (cfg) => new Promise(r => chrome.storage.sync.set(cfg, r));

async function getBackend() {
    try {
        const res = await fetch(SPEED_URL, { cache: "no-store" });
        if (!res.ok) throw 0;
        const data = await res.json();
        const s = Number(data?.speed);
        return { speed: Number.isFinite(s) ? s : null, camera: data?.camera ?? null };
    } catch { return { speed: null, camera: null }; }
}
async function getCameraEnabled() {
    try {
        const res = await fetch(CAM_STATUS_URL, { cache: "no-store" });
        if (!res.ok) throw 0;
        const data = await res.json();
        return !!data?.enabled;
    } catch { return null; }
}
function withYouTubeTab(fn) {
    return new Promise(async (resolve) => {
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        if (!tab || !/youtube\.com/.test(tab.url || "")) {
            set("status", "Open a YouTube video tab", "fail");
            return resolve(null);
        }
        resolve(fn(tab));
    });
}
async function getVideoRate(tabId) {
    try {
        const res = await chrome.tabs.sendMessage(tabId, { type: "GET_VIDEO_RATE" });
        return res?.ok ? (res.rate ?? null) : null;
    } catch { return null; }
}

/* Range UI sync */
function syncMin(v) {
    const minV = Math.max(0.1, Math.min(16, Number(v) || DEFAULTS.minSpeed));
    const maxV = Math.max(minV, Number($("maxNum").value) || DEFAULTS.maxSpeed);
    $("minRange").value = String(minV);
    $("minNum").value = String(minV.toFixed(2));
    $("maxRange").value = String(maxV);
    $("maxNum").value = String(maxV.toFixed(2));
}
function syncMax(v) {
    const maxV = Math.max(0.1, Math.min(16, Number(v) || DEFAULTS.maxSpeed));
    const minV = Math.min(maxV, Number($("minNum").value) || DEFAULTS.minSpeed);
    $("maxRange").value = String(maxV);
    $("maxNum").value = String(maxV.toFixed(2));
    $("minRange").value = String(minV);
    $("minNum").value = String(minV.toFixed(2));
}
async function saveRange() {
    await saveConfig({ minSpeed: Number($("minNum").value), maxSpeed: Number($("maxNum").value) });
    set("status", `Saved clamp: ${Number($("minNum").value).toFixed(2)}× – ${Number($("maxNum").value).toFixed(2)}×`);
}
async function applyPreset(e) {
    const s = e.currentTarget.getAttribute("data-preset"); if (!s) return;
    const [a, b] = s.split(",").map(Number);
    syncMin(a); syncMax(b); await saveRange();
}

/* Actions */
async function toggleCamera() {
    const enabled = await getCameraEnabled();
    if (enabled == null) { set("status", "Backend not reachable", "fail"); return; }
    const url = enabled ? CAM_DISABLE_URL : CAM_ENABLE_URL;
    try {
        await fetch(url, { method: "POST" });
        set("status", enabled ? "Camera OFF" : "Camera ON", enabled ? "fail" : "ok");
        setTimeout(refreshAll, 250);
    } catch { set("status", "Toggle failed", "fail"); }
}
async function refreshAll() {
    set("status", "checking…");
    const { speed, camera } = await getBackend();
    set("backend", speed != null ? `${speed}×` : "unavailable", speed != null ? "ok" : "fail");
    set("camState", camera === "on" ? "ON" : (camera ? String(camera).toUpperCase() : "OFF"),
        camera === "on" ? "ok" : "fail");
    await withYouTubeTab(async (tab) => {
        if (!tab) return;
        const rate = await getVideoRate(tab.id);
        set("video", rate != null ? `${rate}×` : "no video", rate != null ? "ok" : "fail");
    });
    set("status", "Done");
}

/* Init */
document.addEventListener("DOMContentLoaded", async () => {
    $("url").textContent = BASE;

    const cfg = await getConfig();
    $("minRange").value = String(cfg.minSpeed);
    $("minNum").value = String(cfg.minSpeed.toFixed(2));
    $("maxRange").value = String(cfg.maxSpeed);
    $("maxNum").value = String(cfg.maxSpeed.toFixed(2));

    $("minRange").addEventListener("input", e => syncMin(e.target.value));
    $("maxRange").addEventListener("input", e => syncMax(e.target.value));
    $("minNum").addEventListener("change", async e => { syncMin(e.target.value); await saveRange(); });
    $("maxNum").addEventListener("change", async e => { syncMax(e.target.value); await saveRange(); });

    for (const chip of document.querySelectorAll(".chip")) chip.addEventListener("click", applyPreset);

    $("toggleCam").addEventListener("click", toggleCamera);
    $("refresh").addEventListener("click", refreshAll);

    refreshAll();
});
