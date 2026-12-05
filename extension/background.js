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
  function actionApi() {
    return ext.action ?? ext.browserAction;
  }
  function renderIconData(connected) {
    const sizes = [16, 32];
    const out = {};
    for (const s of sizes) {
      if (typeof ImageData === "undefined")
        break;
      const img = new ImageData(s, s);
      const data = img.data;
      const r = connected ? 34 : 110;
      const g = connected ? 197 : 115;
      const b = connected ? 94 : 125;
      const pad = Math.max(1, Math.floor(s * 0.12));
      for (let y = 0;y < s; y += 1) {
        for (let x = 0;x < s; x += 1) {
          const inside = x >= pad && x < s - pad && y >= pad && y < s - pad;
          const idx = (y * s + x) * 4;
          if (inside) {
            data[idx] = r;
            data[idx + 1] = g;
            data[idx + 2] = b;
            data[idx + 3] = 255;
          } else {
            data[idx] = 0;
            data[idx + 1] = 0;
            data[idx + 2] = 0;
            data[idx + 3] = 0;
          }
        }
      }
      out[s] = img;
    }
    return out;
  }
  function setConnectedVisualState(connected) {
    const api = actionApi();
    if (!api)
      return;
    try {
      api.setBadgeText({ text: connected ? "ON" : "" });
      api.setBadgeBackgroundColor({ color: connected ? "#16a34a" : "#6b7280" });
      api.setTitle?.({
        title: connected ? "Keyless DOM Bridge — Connected (ws://127.0.0.1:8765)" : "Keyless DOM Bridge — Waiting for server (ws://127.0.0.1:8765)"
      });
      const icons = renderIconData(connected);
      if (Object.keys(icons).length > 0) {
        api.setIcon?.({ imageData: icons });
      }
    } catch {}
  }
  ext.runtime?.onMessage?.addListener((raw, _sender, sendResponse) => {
    if (raw && typeof raw === "object" && raw.type === "get_bridge_status") {
      const connected = Boolean(socket && socket.readyState === WebSocket.OPEN);
      sendResponse({ connected, wsUrl: WS_URL, agent: agentStatus });
      return true;
    }
    const type = raw && typeof raw === "object" ? raw.type : undefined;
    if (type === "agent_stop") {
      sendJson({ type: "agent_stop" });
      sendResponse({ ok: true });
      return true;
    }
    return false;
  });
  var agentStatus = null;
  async function waitTabComplete(tabId, limitMs = 15000) {
    const started = Date.now();
    await new Promise((r) => setTimeout(r, 150));
    while (Date.now() - started < limitMs) {
      const tab = await ext.tabs.get(tabId).catch(() => null);
      if (!tab)
        return false;
      if (tab.status === "complete")
        return true;
      await new Promise((r) => setTimeout(r, 120));
    }
    return false;
  }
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
      setConnectedVisualState(false);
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
  async function sendToTab(msg, tabId) {
    const tab = typeof tabId === "number" ? await ext.tabs.get(tabId).catch(() => null) : await getActiveTab();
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
        case "execute_media_action":
        case "scroll_dom":
        case "execute_dom_action":
        case "snapshot":
        case "read_text":
        case "find":
        case "scroll_to":
        case "scroll_by":
        case "select_option":
        case "set_checked":
        case "press_key":
        case "drag":
        case "wait_for": {
          const tabId = "tab_id" in msg ? msg.tab_id : undefined;
          const res = await sendToTab(msg, tabId);
          reply(res.ok, res.data ?? (res.error ? { outcome: "failed" } : null), res.error);
          return;
        }
        case "navigate": {
          const target = typeof msg.tab_id === "number" ? msg.tab_id : (await getActiveTab())?.id;
          if (typeof target !== "number")
            return reply(false, { outcome: "failed" }, "failed");
          await ext.tabs.update(target, { url: msg.url });
          const loaded = await waitTabComplete(target);
          const tab = await ext.tabs.get(target);
          reply(loaded, { outcome: loaded ? "ok" : "timeout", effect: { url: tab.url || "" } }, loaded ? undefined : "timeout");
          return;
        }
        case "history": {
          const target = typeof msg.tab_id === "number" ? msg.tab_id : (await getActiveTab())?.id;
          if (typeof target !== "number")
            return reply(false, { outcome: "failed" }, "failed");
          if (msg.direction === "back")
            await ext.tabs.goBack(target);
          else if (msg.direction === "forward")
            await ext.tabs.goForward(target);
          else
            await ext.tabs.reload(target);
          const loaded = await waitTabComplete(target);
          const tab = await ext.tabs.get(target);
          reply(loaded, { outcome: loaded ? "ok" : "timeout", effect: { url: tab.url || "" } }, loaded ? undefined : "timeout");
          return;
        }
        case "screenshot": {
          const tab = typeof msg.tab_id === "number" ? await ext.tabs.get(msg.tab_id) : await getActiveTab();
          if (!tab || typeof tab.windowId !== "number")
            return reply(false, { outcome: "failed" }, "failed");
          const url = await ext.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 70 });
          reply(true, { outcome: "ok", jpeg_base64: url.replace(/^data:image\/jpeg;base64,/, "") });
          return;
        }
        case "agent_status": {
          agentStatus = msg;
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
      setConnectedVisualState(true);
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
      setConnectedVisualState(false);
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
