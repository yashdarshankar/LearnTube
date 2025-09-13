const BASE = "http://127.0.0.1:5000";
const SPEED_URL = `${BASE}/speed`;

// defaults for clamp range & polling
const DEFAULTS = {
    minSpeed: 0.5,
    maxSpeed: 1.25,
    pollMs: 3000
};

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const setPlaybackRateAll = (r) =>
    document.querySelectorAll("video").forEach((v) => (v.playbackRate = r));

function getConfig() {
    return new Promise((resolve) => {
        chrome.storage.sync.get(DEFAULTS, (cfg) => resolve(cfg));
    });
}

async function fetchAndApplySpeed() {
    const { minSpeed, maxSpeed } = await getConfig();
    try {
        const res = await fetch(SPEED_URL, { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        const backend = Number(data?.speed) || 1.0;

        // 1) clamp by your chosen UI range
        let target = clamp(backend, minSpeed, maxSpeed);
        // 2) hard clamp for YouTube safety
        target = clamp(target, 0.1, 16.0);

        setPlaybackRateAll(target);
    } catch {
        // backend unreachable: do nothing
    }
}

// Poll backend every N ms (and once immediately)
let pollId = null;
async function startPolling() {
    const { pollMs } = await getConfig();
    if (pollId) clearInterval(pollId);
    fetchAndApplySpeed();
    pollId = setInterval(fetchAndApplySpeed, Math.max(500, Number(pollMs) || DEFAULTS.pollMs));
}

// Re-apply when a <video> appears (YouTube SPA)
const observer = new MutationObserver(() => {
    if (document.querySelector("video")) startPolling();
});
observer.observe(document.documentElement, { childList: true, subtree: true });
startPolling();

// Expose current video rate to popup
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg?.type === "GET_VIDEO_RATE") {
        const v = document.querySelector("video");
        const rate = v ? (v.playbackRate ?? 1.0) : null;
        sendResponse({ ok: true, rate });
        return true;
    }
});
