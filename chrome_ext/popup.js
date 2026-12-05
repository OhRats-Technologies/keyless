(async () => {
  const api = typeof browser !== 'undefined' ? browser : chrome;
  const dot = document.getElementById('dot');
  const status = document.getElementById('status');
  const tabTitle = document.getElementById('tabTitle');
  const tabCount = document.getElementById('tabCount');
  const scrollTopBtn = document.getElementById('scrollTop');

  let wsConnected = false;
  try {
    if (api && api.runtime && api.runtime.sendMessage) {
      const resp = await api.runtime.sendMessage({ type: 'get_bridge_status' });
      if (resp && typeof resp === 'object' && 'connected' in resp) {
        wsConnected = Boolean(resp.connected);
      }
    }
  } catch {
    wsConnected = false;
  }

  if (dot) dot.className = wsConnected ? 'dot on' : 'dot';
  if (status) status.textContent = wsConnected ? 'Connected' : 'Offline';

  try {
    const tabs = await api.tabs.query({});
    if (tabCount) tabCount.textContent = String(tabs.length);
    const active = tabs.find((t) => t.active) || tabs[0];
    if (tabTitle && active) tabTitle.textContent = active.title || active.url || 'Untitled';
  } catch {
    // Ignore tab query errors on restricted pages.
  }

  scrollTopBtn?.addEventListener('click', async () => {
    try {
      const [tab] = await api.tabs.query({ active: true, currentWindow: true });
      if (tab?.id != null) {
        await api.tabs.sendMessage(tab.id, {
          type: 'scroll_dom',
          gaze_x: 0,
          gaze_y: 0,
          direction: 'top',
          amount: 'large',
          continuous: '',
        });
      }
    } catch {
      // Ignore if content script is not active on this tab.
    }
  });
})();
