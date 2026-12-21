// Poltermouse Chrome MV3 Background Service Worker — loopback WebSocket bridge.
const WS_URL = "ws://127.0.0.1:18765";
let ws = null;
let reconnectTimer = null;
let pingTimer = null;

function scheduleReconnect(delayMs = 1500) {
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delayMs);
}

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  try {
    ws = new WebSocket(WS_URL);
  } catch (_e) {
    scheduleReconnect(2000);
    return;
  }

  ws.onopen = () => {
    if (pingTimer) clearInterval(pingTimer);
    pingTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        try { ws.send(JSON.stringify({ type: "ping" })); } catch (_e) {}
      }
    }, 10000);
  };

  ws.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_e) { return; }
    if (!msg || !msg.id || !msg.op) return;
    const reply = await handleOp(msg.op, msg.params || {});
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ id: msg.id, ...reply }));
    }
  };

  ws.onclose = () => {
    if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
    ws = null;
    scheduleReconnect(1200);
  };

  ws.onerror = () => {
    try { ws && ws.close(); } catch (_e) {}
  };
}

async function getActiveTab() {
  let tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tabs || !tabs.length) {
    tabs = await chrome.tabs.query({ active: true });
  }
  return tabs && tabs.length ? tabs[0] : null;
}

async function sendToTab(tabId, payload) {
  try {
    return await chrome.tabs.sendMessage(tabId, payload);
  } catch (_err) {
    // Content script may not be injected yet (e.g. tab open before extension loaded)
    try {
      await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
      return await chrome.tabs.sendMessage(tabId, payload);
    } catch (err2) {
      return { ok: false, error: String(err2 || _err) };
    }
  }
}

async function handleOp(op, params) {
  try {
    const tab = await getActiveTab();
    if (!tab || !tab.id) {
      return { ok: false, error: "No active Chrome tab" };
    }
    if (tab.url && /^(chrome|chrome-extension|devtools|edge):\/\//.test(tab.url)) {
      return { ok: false, error: "Internal browser page (use visual mode)" };
    }
    const res = await sendToTab(tab.id, { op, params });
    return res || { ok: false, error: "Empty response from content script" };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.tabs.onActivated.addListener(connect);
chrome.tabs.onUpdated.addListener((_id, info) => {
  if (info.status === "complete") connect();
});
connect();
