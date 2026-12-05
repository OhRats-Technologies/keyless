(async () => {
  const api = typeof browser !== 'undefined' ? browser : chrome;
  const dot = document.getElementById('dot');
  const status = document.getElementById('status');
  const tabTitle = document.getElementById('tabTitle');
  const tabCount = document.getElementById('tabCount');
  const scrollTopBtn = document.getElementById('scrollTop');

  const agentCard = document.getElementById('agent');
  const agentGoal = document.getElementById('agentGoal');
  const agentStep = document.getElementById('agentStep');
  const agentStop = document.getElementById('agentStop');

  function renderAgent(agent) {
    const running = Boolean(agent && agent.state === 'running');
    if (agentCard) agentCard.hidden = !running;
    if (!running) return;
    if (agentGoal) agentGoal.textContent = agent.goal || 'Working';
    const steps = Array.isArray(agent.steps) ? agent.steps : [];
    const last = steps[steps.length - 1];
    if (agentStep) agentStep.textContent = last ? [last.label, last.detail].filter(Boolean).join(' ') : 'Starting';
  }

  let wsConnected = false;
  try {
    if (api && api.runtime && api.runtime.sendMessage) {
      const resp = await api.runtime.sendMessage({ type: 'get_bridge_status' });
      if (resp && typeof resp === 'object' && 'connected' in resp) {
        wsConnected = Boolean(resp.connected);
        renderAgent(resp.agent);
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

  agentStop?.addEventListener('click', async () => {
    try {
      await api.runtime.sendMessage({ type: 'agent_stop' });
    } catch {
      // Stop is idempotent; the daemon may already be idle.
    }
    if (agentCard) agentCard.hidden = true;
  });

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
