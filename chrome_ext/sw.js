importScripts("shim.js", "background.js");
// Keep the service worker (and its daemon WebSocket) alive: Chrome resets the idle timer on WS traffic,
// and the alarm revives the worker if it was still stopped.
chrome.alarms.create("kk-keepalive", { periodInMinutes: 0.4 });
chrome.alarms.onAlarm.addListener(() => { connectWebSocket(); });
