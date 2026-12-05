(() => {
  var __defProp = Object.defineProperty;
  var __getOwnPropNames = Object.getOwnPropertyNames;
  var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
  var __hasOwnProp = Object.prototype.hasOwnProperty;
  function __accessProp(key) {
    return this[key];
  }
  var __toCommonJS = (from) => {
    var entry = (__moduleCache ??= new WeakMap).get(from), desc;
    if (entry)
      return entry;
    entry = __defProp({}, "__esModule", { value: true });
    if (from && typeof from === "object" || typeof from === "function") {
      for (var key of __getOwnPropNames(from))
        if (!__hasOwnProp.call(entry, key))
          __defProp(entry, key, {
            get: __accessProp.bind(from, key),
            enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable
          });
    }
    __moduleCache.set(from, entry);
    return entry;
  };
  var __moduleCache;
  var __returnValue = (v) => v;
  function __exportSetter(name, newValue) {
    this[name] = __returnValue.bind(null, newValue);
  }
  var __export = (target, all) => {
    for (var name in all)
      __defProp(target, name, {
        get: all[name],
        enumerable: true,
        configurable: true,
        set: __exportSetter.bind(all, name)
      });
  };

  // src/background.ts
  var exports_background = {};
  __export(exports_background, {
    connectWebSocket: () => connectWebSocket
  });
  var WS_URL = "ws://127.0.0.1:8765";
  var RECONNECT_MIN_MS = 1000;
  var RECONNECT_MAX_MS = 6000;
  var ext = typeof browser !== "undefined" ? browser : chrome;
  var socket = null;
  var reconnectTimer = null;
  var reconnectDelayMs = RECONNECT_MIN_MS;
  function sendJson(payload) {
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(payload));
    }
  }
  function scheduleReconnect() {
    if (reconnectTimer !== null)
      return;
    const delay = reconnectDelayMs;
    reconnectDelayMs = Math.min(RECONNECT_MAX_MS, Math.round(reconnectDelayMs * 1.5));
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connectWebSocket();
    }, delay);
  }
  async function getActiveTab() {
    let tabs = await ext.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tabs.length) {
      tabs = await ext.tabs.query({ active: true, currentWindow: true });
    }
    return tabs[0] ?? null;
  }
  function toTabWire(t) {
    return {
      id: t.id ?? -1,
      windowId: t.windowId ?? -1,
      index: t.index,
      active: Boolean(t.active),
      title: t.title || "",
      url: t.url || ""
    };
  }
  async function sendToActiveTab(msg) {
    const tab = await getActiveTab();
    if (!tab || typeof tab.id !== "number") {
      return { ok: false, error: "no active tab" };
    }
    try {
      const resp = await ext.tabs.sendMessage(tab.id, msg);
      if (resp && typeof resp === "object") {
        return { ok: Boolean(resp.ok), data: resp.data, error: resp.error };
      }
      return { ok: false, error: "empty content script response" };
    } catch {
      if (ext.scripting) {
        try {
          await ext.scripting.executeScript({
            target: { tabId: tab.id },
            files: ["content_script.js"]
          });
          const retry = await ext.tabs.sendMessage(tab.id, msg);
          if (retry && typeof retry === "object") {
            return { ok: Boolean(retry.ok), data: retry.data, error: retry.error };
          }
        } catch (err) {
          return { ok: false, error: String(err) };
        }
      }
      return { ok: false, error: "content script unavailable on this tab" };
    }
  }
  async function handleMessage(msg) {
    const reqId = "req_id" in msg ? msg.req_id : undefined;
    const reply = (ok, data, error) => {
      if (reqId)
        sendJson({ req_id: reqId, ok, data, error });
    };
    try {
      switch (msg.type) {
        case "get_active_tab": {
          const tab = await getActiveTab();
          reply(Boolean(tab), tab ? toTabWire(tab) : null);
          return;
        }
        case "list_tabs": {
          const tabs = await ext.tabs.query({});
          reply(true, { tabs: tabs.map(toTabWire) });
          return;
        }
        case "switch_tab": {
          if (typeof msg.tab_id === "number") {
            const updated = await ext.tabs.update(msg.tab_id, { active: true });
            if (typeof updated.windowId === "number") {
              await ext.windows.update(updated.windowId, { focused: true }).catch(() => {});
            }
            reply(true, { tab: toTabWire(updated) });
            return;
          }
          const cur = await getActiveTab();
          const winTabs = await ext.tabs.query({ currentWindow: true });
          if (!cur || !winTabs.length) {
            reply(false, null, "no tabs");
            return;
          }
          const idx = winTabs.findIndex((t) => t.id === cur.id);
          const step = msg.direction === "prev" ? -1 : 1;
          const next = winTabs[(idx + step + winTabs.length) % winTabs.length];
          if (next && typeof next.id === "number") {
            const updated = await ext.tabs.update(next.id, { active: true });
            reply(true, { tab: toTabWire(updated) });
          } else {
            reply(false, null, "target tab missing");
          }
          return;
        }
        case "new_tab": {
          const created = await ext.tabs.create({ url: msg.url || undefined, active: true });
          reply(true, { tab: toTabWire(created) });
          return;
        }
        case "close_tab": {
          let targetId = msg.tab_id;
          if (typeof targetId !== "number") {
            const active = await getActiveTab();
            targetId = active?.id;
          }
          if (typeof targetId === "number") {
            await ext.tabs.remove(targetId);
            reply(true, { closed: targetId });
          } else {
            reply(false, null, "no active tab to close");
          }
          return;
        }
        case "get_dom_candidates":
        case "execute_dom_action":
        case "execute_media_action":
        case "scroll_dom": {
          const res = await sendToActiveTab(msg);
          reply(res.ok, res.data ?? null, res.error);
          return;
        }
        case "gaze_update":
        case "pointer_anchor":
          return;
      }
    } catch (err) {
      reply(false, null, String(err));
    }
  }
  function connectWebSocket() {
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      return;
    }
    try {
      socket = new WebSocket(WS_URL);
    } catch {
      scheduleReconnect();
      return;
    }
    socket.onopen = () => {
      reconnectDelayMs = RECONNECT_MIN_MS;
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
    };
    socket.onmessage = (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      handleMessage(msg);
    };
    socket.onclose = () => {
      socket = null;
      scheduleReconnect();
    };
    socket.onerror = () => {
      try {
        socket?.close();
      } catch {}
    };
  }
  globalThis.connectWebSocket = connectWebSocket;
  connectWebSocket();
})();
