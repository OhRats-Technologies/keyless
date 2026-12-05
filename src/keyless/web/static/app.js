import { Viewport3D } from '/assets/viewport3d.js';
import { Onboarding } from '/assets/onboarding.js';
import { initVoiceHud, playSound, soundsEnabled, setSoundsEnabled } from '/assets/voice-hud.js';

const viewport3d = new Viewport3D();
const onboarding = new Onboarding({ onClose: () => { refreshCore().then(() => renderView()); } });
let rafId = null;

// Keyless Precision Instrument UI - Unified Multi-Display 3D Monocular + Binocular Gaze & Voice

const state = {
  view: 'home',
  prevView: 'home',
  host: 'linux',
  status: { state: 'stopped', detail: '' },
  gaze: null,
  cameraMode: 'auto',
  viewportMode: '3d',
  gazeTrail: [],
  recall: null,
  sessions: [],
  selectedSessionId: null,
  sessionDetail: null,
  selectedEventIdx: 0,
  eventFilter: 'all',
  history: [],
  historyQuery: '',
  commands: [],
  commandQuery: '',
  selectedCmdCat: 0,
  config: {},
  schema: [],
  models: null,
  llmProviders: null,
  llmOptions: null,
  llmOptionsLoading: false,
  audioDevices: null,
  cameraDevices: null,
  rig: null,
  selectedRigIdx: 0,
  settingsTab: 'gaze',
  settingsQuery: '',
  settingsAdvanced: false,
  confirmDelete: false,
  settingsNote: '',
  lastError: null,
};

const VIEW_META = {
  home: ['Home', 'Voice, eyes and what just happened'],
  gaze: ['Eyes', 'Camera, learning and the technical tracking view'],
  activity: ['Activity', 'What Keyless did, newest first'],
  settings: ['Settings', 'A few simple choices'],
};

const SETTINGS_TABS = [
  { id: 'gaze', label: 'Gaze & Overlay', group: 'Gaze & cursor', section: 'Hardware' },
  { id: 'cameras', label: 'Cameras', group: 'Cameras', section: 'Hardware' },
  { id: 'voice', label: 'Voice & Audio', group: 'Voice & audio', section: 'Intelligence' },
  { id: 'llm', label: 'AI & ACP Agents', group: 'Language model', section: 'Intelligence' },
  { id: 'system', label: 'Permissions & Models', section: 'System' },
  { id: 'developer', label: 'Developer', group: 'Developer', section: 'System' },
  { id: 'privacy', label: 'Privacy & Updates', group: 'Privacy & updates', section: 'System' },
  { id: 'advanced', label: 'Advanced', group: 'Advanced', section: 'System' },
];

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    ...opts,
  });
  let body = {};
  try { body = await res.json(); } catch { body = {}; }
  if (!res.ok) {
    const err = new Error(body.error || `HTTP ${res.status}`);
    err.payload = body;
    err.status = res.status;
    throw err;
  }
  return body;
}

function esc(v) {
  return String(v ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function showError(title, message, { command = '', showGrant = false } = {}) {
  state.lastError = { title, message, command };
  document.getElementById('error-title').textContent = title;
  document.getElementById('error-body').textContent = message;
  const grantBtn = document.getElementById('error-grant-btn');
  grantBtn.hidden = !showGrant;
  grantBtn.textContent = state.host === 'macos' ? 'Open System Settings' : 'Grant input access';
  const cmdWrap = document.getElementById('error-cmd-wrap');
  if (command) {
    document.getElementById('error-cmd-text').textContent = command;
    cmdWrap.hidden = false;
  } else {
    cmdWrap.hidden = true;
  }
  document.getElementById('error-callout').hidden = false;
}

function clearError() {
  state.lastError = null;
  document.getElementById('error-callout').hidden = true;
}

async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
    if (btn) {
      const prev = btn.textContent;
      btn.textContent = 'Copied';
      setTimeout(() => { btn.textContent = prev; }, 1400);
    }
  } catch {
    showError('Clipboard unavailable', text);
  }
}

function applyTheme(dark) {
  document.documentElement.classList.toggle('dark', dark);
  localStorage.setItem('keyless-theme', dark ? 'dark' : 'light');
}

function initThemeAndSidebar() {
  const saved = localStorage.getItem('keyless-theme');
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  applyTheme(saved ? saved === 'dark' : prefersDark);

  const themeBtn = document.getElementById('theme-toggle');
  if (themeBtn) themeBtn.addEventListener('click', () => {
    applyTheme(!document.documentElement.classList.contains('dark'));
    if (state.view === 'gaze') { drawGazeCanvas(); drawAttitudeDial(); }
    if (state.view === 'sessions') drawSessionCanvas();
    if (state.view === 'settings' && state.settingsTab === 'displays') drawRigCanvas();
  });

  if (localStorage.getItem('keyless-sidebar') === 'closed') {
    document.documentElement.setAttribute('data-sidebar', 'closed');
  }
  const sideBtn = document.getElementById('sidebar-toggle');
  if (sideBtn) sideBtn.addEventListener('click', () => {
    const closed = document.documentElement.getAttribute('data-sidebar') === 'closed';
    document.documentElement.setAttribute('data-sidebar', closed ? 'open' : 'closed');
    localStorage.setItem('keyless-sidebar', closed ? 'open' : 'closed');
    setTimeout(() => {
      if (state.view === 'gaze') drawGazeCanvas();
      if (state.view === 'sessions') drawSessionCanvas();
      if (state.view === 'settings' && state.settingsTab === 'displays') drawRigCanvas();
    }, 200);
  });

  window.addEventListener('resize', () => {
    if (state.view === 'gaze') drawGazeCanvas();
    if (state.view === 'sessions') drawSessionCanvas();
    if (state.view === 'settings' && state.settingsTab === 'displays') drawRigCanvas();
  });
}

function updateChrome() {
  const st = state.status.state || 'stopped';
  const dotCls = st === 'listening' ? 'ok' : st === 'error' ? 'err' : st === 'paused' ? 'warn' : '';
  document.getElementById('sidebar-dot').className = 'led ' + dotCls;
  document.getElementById('sidebar-state').textContent =
    st === 'listening' ? 'Voice on' : st === 'paused' ? 'Voice paused' : st === 'error' ? 'Needs attention' : 'Not started';


}

async function refreshCore() {
  const [status, gaze, llm] = await Promise.all([
    api('/v1/status').catch(() => state.status),
    api('/v1/gaze/status').catch(() => state.gaze),
    api('/v1/llm/providers').catch(() => state.llmProviders),
  ]);
  state.status = status;
  state.gaze = gaze;
  state.llmProviders = llm;
  if (gaze && gaze.rig) state.rig = gaze.rig;
  updateChrome();
}

const VIEWS = ['home', 'gaze', 'sessions', 'activity', 'settings'];

function syncHash() {
  const h = state.view === 'settings' && state.settingsAdvanced ? `settings/${state.settingsTab}` : state.view;
  if (location.hash !== '#' + h) history.replaceState(null, '', '#' + h);
}

function viewFromHash() {
  const [view, tab] = location.hash.slice(1).split('/');
  return VIEWS.includes(view) ? { view, settingsTab: tab || null } : { view: 'home', settingsTab: null };
}

async function setView(view, { settingsTab = null } = {}) {
  if (view !== 'settings' && state.view !== 'settings') state.prevView = view;
  else if (view === 'settings' && state.view !== 'settings') state.prevView = state.view;
  if (view === 'settings' && state.view !== 'settings') { state.confirmDelete = false; state.settingsNote = ''; if (!settingsTab) state.settingsAdvanced = false; }
  state.view = view;
  if (settingsTab) { state.settingsTab = settingsTab; state.settingsAdvanced = true; }
  syncHash();

  document.querySelectorAll('.nav-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === view);
  });
  const [title, sub] = VIEW_META[view] || ['Keyless', ''];
  const vt = document.getElementById('view-title'); if (vt) vt.textContent = title;
  const vs = document.getElementById('view-sub'); if (vs) vs.textContent = sub;

  if (view === 'home') {
    const [hist, cmds] = await Promise.all([
      api('/v1/history?limit=8').catch(() => ({ actions: [] })),
      state.commands.length ? Promise.resolve({ categories: state.commands }) : api('/v1/commands').catch(() => ({ categories: [] })),
    ]);
    state.history = hist.actions || [];
    state.commands = cmds.categories || [];
  } else if (view === 'sessions') {
    await loadSessionsList();
  } else if (view === 'activity') {
    const hist = await api('/v1/history?limit=100').catch(() => ({ actions: [] }));
    state.history = hist.actions || [];
  } else if (view === 'settings') {
    const [cfg, schemaRes, mod, llm] = await Promise.all([
      api('/v1/config').catch(() => ({})),
      api('/v1/config/schema').catch(() => ({ host: 'linux', settings: [] })),
      api('/v1/models').catch(() => null),
      api('/v1/llm/providers').catch(() => state.llmProviders),
    ]);
    state.config = cfg;
    state.host = schemaRes.host || 'linux';
    state.schema = schemaRes.settings || [];
    state.models = mod ? mod.model : null;
    state.llmProviders = llm;
    if (state.settingsTab === 'llm' && llm && (!state.llmOptions || state.llmOptions.id !== llm.active_id)) {
      loadLlmOptions(llm.active_id);
    }
  }
  renderView();
}

function renderView() {
  if (state.view !== 'gaze') stopGazeRaf();
  const root = document.getElementById('view-root');
  if (state.view === 'home') renderHome(root);
  else if (state.view === 'gaze') renderGaze(root);
  else if (state.view === 'sessions') renderSessions(root);
  else if (state.view === 'activity') renderActivity(root);
  else if (state.view === 'settings') renderSettings(root);
}

// ---- HOME VIEW (humane: one big control, one screen, plain words) ------

function ledRing(lit, pulse) {
  let out = '';
  for (let i = 0; i < 28; i += 1) {
    const a = ((-225 + i * (270 / 27)) * Math.PI) / 180;
    const x = (130 + 118 * Math.cos(a)).toFixed(1);
    const y = (130 + 118 * Math.sin(a)).toFixed(1);
    if (i < lit) out += `<circle cx="${x}" cy="${y}" r="4.6" fill="#17805a"/>`;
    else if (i < lit + pulse) out += `<circle class="pu" style="animation-delay:${((i - lit) * 0.18).toFixed(2)}s" cx="${x}" cy="${y}" r="4.6" fill="#17805a"/>`;
    else out += `<circle cx="${x}" cy="${y}" r="3.2" fill="#8e8670"/>`;
  }
  return `<svg width="100%" height="100%" viewBox="0 0 260 260" aria-hidden="true">${out}</svg>`;
}

const screwSvg = (cls, deg) => `<svg class="screw ${cls}" viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="8" fill="#c9c0a8" stroke="#8e8670"/><circle cx="9" cy="9" r="5.5" fill="#b8ae94"/><rect x="3.5" y="7.8" width="11" height="2.4" rx="1.2" fill="#5e583f" transform="rotate(${deg} 9 9)"/></svg>`;
const screws = () => screwSvg('a', 20) + screwSvg('b', -15) + screwSvg('c', 70) + screwSvg('d', -40);
const micSvg = (color, off) => `<svg viewBox="0 0 24 24" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>${off ? '<path d="M4 4l16 16"/>' : ''}</svg>`;

function timeLabel(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function moveWord(k) {
  return { fixation: 'Steady', saccade: 'Moving', blink_hold: 'Blinking', recovery: 'Settling', smooth_pursuit: 'Following' }[k] || 'Steady';
}

function updateHomeScreen() {
  const g = state.gaze || {};
  const pred = g.prediction;
  const ring = document.getElementById('home-ring');
  const line = document.getElementById('home-face-line');
  if (!ring || !line) return;
  const on = Boolean(g.running);
  const seen = on && pred && pred.face_detected;
  const w = (g.display && g.display.width) || 1920;
  const h = (g.display && g.display.height) || 1080;
  ring.hidden = !seen;
  if (seen) {
    const cx = 8 + Math.min(1, Math.max(0, pred.x / w)) * 364;
    const cy = 8 + Math.min(1, Math.max(0, pred.y / h)) * 214;
    ['home-ring-a', 'home-ring-b'].forEach((id) => { const c = document.getElementById(id); c.setAttribute('cx', cx.toFixed(1)); c.setAttribute('cy', cy.toFixed(1)); });
  }
  line.textContent = !on ? 'Turn on Eyes to see where you look.' : seen ? 'I can see you.' : 'I can’t see you. Move into view or add some light.';
}

function lampLabel(kind, text) {
  return `<span style="display:inline-flex;align-items:center;gap:8px;font-weight:600"><span class="led ${kind}" aria-hidden="true"></span>${esc(text)}</span>`;
}

async function toggleEyes() {
  try {
    clearError();
    if (state.gaze && state.gaze.running) {
      state.gaze = await api('/v1/gaze/stop', { method: 'POST', body: '{}' });
      state.gazeTrail = [];
    } else {
      state.gaze = await api('/v1/gaze/start', {
        method: 'POST',
        body: JSON.stringify({ camera_mode: state.cameraMode, min_clicks: 5, ridge_alpha: 0.01, adapt_clicks: true }),
      });
    }
    updateChrome();
    renderView();
  } catch (err) { showError('Eyes could not change', err.message); }
}

function renderHome(root) {
  const st = state.status.state || 'stopped';
  const g = state.gaze || {};
  const stats = g.stats || {};
  const pred = g.prediction || null;
  const listening = st === 'listening';
  const eyesOn = Boolean(g.running);
  const heading = listening ? 'Listening' : st === 'paused' ? 'Paused' : st === 'error' ? 'Something went wrong' : 'Not started';
  const body = listening ? 'Say “click”, “scroll down” or “undo that”.'
    : st === 'paused' ? 'Press the big button to start again.'
    : st === 'error' ? esc(state.status.detail || 'Open Settings, then More settings, for details.')
    : 'Press the big button to start listening.';
  const cats = state.commands || [];
  const first = (cats[0] && cats[0].commands) || [];
  const recent = (state.history || []).slice(0, 1);
  const faceLine = !eyesOn ? 'Turn on Eyes to see where you look.'
    : pred && pred.face_detected ? 'I can see you.' : 'I can’t see you. Move into view or add some light.';
  const learned = stats.samples || 0;
  const btnClass = listening ? 'on' : 'off';
  const btnLabel = listening ? 'Listening. Press to pause.' : st === 'paused' ? 'Paused. Press to start listening.' : 'Press to start listening.';

  root.innerHTML = `
    <h1 class="h-serif" >Ready when you are.</h1>
    <div class="home-grid">
      <section class="chassis" aria-label="Voice and eyes">
        ${screws()}
        <div class="silk">Voice</div>
        <div class="ring-wrap">${ledRing(listening ? 12 : 0, listening ? 5 : 0)}
          <button id="home-primary" class="big-btn ${btnClass}" type="button" aria-label="${btnLabel}">${micSvg(listening ? '#fff' : '#1f2421', !listening)}</button>
        </div>
        <div><h2 class="h-serif">${heading}</h2><p style="margin:6px 0 0;color:var(--ink-muted)">${body}</p></div>
        <div class="row-rule" style="padding-bottom:0">
          <div class="txt"><strong>Eyes</strong><small>Optional. Camera only while on.</small></div>
          <label class="sw"><input id="home-eyes" type="checkbox" role="switch" aria-label="Eye tracking" ${eyesOn ? 'checked' : ''}><span class="trk"></span><span class="st"></span></label>
        </div>
      </section>
      <section class="oled" aria-label="What Keyless sees">
        <div class="silk">What Keyless sees</div>
        <svg id="home-screen" viewBox="0 0 380 230" width="100%" role="img" aria-label="A small map of your screen. A green ring marks where you are looking." style="display:block">
          <rect x="8" y="8" width="364" height="214" rx="10" fill="#0e1312" stroke="#2c3a36"/>
          <rect x="8" y="8" width="364" height="26" rx="10" fill="#1b2623"/>
          <rect x="24" y="56" width="300" height="8" rx="4" fill="#26322f"/><rect x="24" y="74" width="250" height="8" rx="4" fill="#26322f"/><rect x="24" y="92" width="280" height="8" rx="4" fill="#26322f"/>
          <rect x="24" y="150" width="90" height="38" rx="9" fill="#1e2a27"/><rect x="128" y="150" width="110" height="38" rx="9" fill="#1e2a27"/><rect x="252" y="150" width="100" height="38" rx="9" fill="#1e2a27"/>
          <g id="home-ring" ${eyesOn && pred && pred.face_detected ? '' : 'hidden'}>
            <circle id="home-ring-a" cx="190" cy="115" r="22" fill="none" stroke="#6fe0a8" stroke-width="3"/>
            <circle id="home-ring-b" cx="190" cy="115" r="30" fill="none" stroke="#6fe0a8" stroke-width="1.5" opacity=".4"/>
          </g>
        </svg>
        <div id="home-face-line" style="font-size:1.25rem">${esc(faceLine)}</div>
        ${eyesOn ? `<div style="color:var(--oled-muted)">${learned ? `Learning from ${learned} click${learned === 1 ? '' : 's'} so far.` : 'Still getting to know you. Click as usual and it learns.'}</div>` : ''}
        <div class="row-gap"><button id="home-open-eyes" class="key" type="button">Open Eyes</button><button class="key dk" data-go="activity" type="button">${recent[0] ? `Last: ${esc((recent[0].transcript || recent[0].result || '').slice(0, 40))}` : 'See activity'}</button></div>
        <div class="silk" style="margin-top:4px">Try saying</div>
        <ul style="margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:4px">
          ${first.slice(0, 3).map((c) => `<li><strong style="font-family:var(--or-font-serif);font-size:1.1rem">“${esc(c.phrase)}”</strong> <span style="color:var(--oled-muted)">${esc(c.description)}</span></li>`).join('') || '<li style="color:var(--oled-muted)">Commands appear once the engine is running.</li>'}
        </ul>
      </section>
    </div>
    `;
  document.getElementById('home-primary').addEventListener('click', toggleListening);
  document.getElementById('home-eyes').addEventListener('change', toggleEyes);
  document.getElementById('home-open-eyes').addEventListener('click', () => setView('gaze'));
  root.querySelector('[data-go="activity"]').addEventListener('click', () => setView('activity'));
}


function getCanvasPalette() {
  const cs = getComputedStyle(document.documentElement);
  return {
    surface: cs.getPropertyValue('--or-surface').trim(),
    elevated: cs.getPropertyValue('--or-surface-elevated').trim(),
    ivory: cs.getPropertyValue('--or-ivory').trim(),
    border: cs.getPropertyValue('--or-border').trim(),
    borderSoft: cs.getPropertyValue('--or-border-soft').trim(),
    accent: cs.getPropertyValue('--or-accent').trim(),
    ok: cs.getPropertyValue('--or-positive').trim(),
    muted: cs.getPropertyValue('--or-text-muted').trim(),
    text: cs.getPropertyValue('--or-text').trim(),
  };
}

function stopGazeRaf() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
}

function startGazeRaf() {
  if (rafId !== null) return;
  const tick = () => {
    if (state.view !== 'gaze' || document.hidden) {
      rafId = null;
      return;
    }
    if (state.viewportMode === '2d') {
      drawGazeCanvas();
    } else {
      const canvas = document.getElementById('gaze-canvas');
      if (canvas) {
        viewport3d.render(canvas, state.gaze, state.rig, state.gazeTrail, getCanvasPalette());
      }
    }
    rafId = requestAnimationFrame(tick);
  };
  rafId = requestAnimationFrame(tick);
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopGazeRaf();
  else if (state.view === 'gaze') startGazeRaf();
});

// ---- GAZE INSTRUMENT DECK (Monocular 10D + Binocular 20D + 3D Rig) -----

function renderGaze(root) {
  const g = state.gaze || {};
  const running = Boolean(g.running);
  const recording = Boolean(g.recording);
  const env = g.environment || {};
  const stats = g.stats || {};
  const pred = g.prediction || null;
  const cams = g.available_cameras || [];
  const monitors = (g.display && g.display.monitors) || [];
  const displayMode = (g.display_mode || 'all') === 'selected' ? 'selected' : 'all';
  const primaryConn = ((monitors.find((m) => m.is_primary) || monitors[0] || {}).connector) || '';
  const selectedConn = g.display_connector || primaryConn;
  const screenValue = displayMode === 'selected' ? selectedConn : 'all';
  const hasStereo = cams.length >= 2;
  const samples = stats.samples || 0;
  const minClicks = stats.min_clicks || 5;
  const usingRidge = Boolean(stats.using_ridge);
  const overlayOn = Boolean(g.overlay_active);

  const pips = Array.from({ length: 10 }, (_, i) => {
    const threshold = Math.ceil(((i + 1) / 10) * Math.max(minClicks, 10));
    const cls = usingRidge && samples >= threshold ? 'locked' : samples >= threshold ? 'filled' : '';
    return `<div class="seg-pip ${cls}"></div>`;
  }).join('');

  root.innerHTML = `
    <div class="deck deck-gaze">
      <div class="deck-main">
        <div class="viewport-bar">
          <div class="row-gap">
            <span class="led ${running ? (pred && pred.face_detected ? 'ok' : 'warn') : ''}" id="gaze-live-led"></span>
            <div class="seg-group">
              <button class="seg-btn ${state.viewportMode === '3d' ? 'active' : ''}" data-vp-mode="3d" type="button">Room view</button>
              <button class="seg-btn ${state.viewportMode === 'top' ? 'active' : ''}" data-vp-mode="top" type="button">From above</button>
              <button class="seg-btn ${state.viewportMode === '2d' ? 'active' : ''}" data-vp-mode="2d" type="button">Flat</button>
            </div>
            <span class="badge ${usingRidge ? 'ok' : ''}" id="gaze-mode-badge">
              ${running ? ((g.mode || 'monocular') === 'binocular' ? 'Two cameras' : 'One camera') : 'Off'}
            </span>
            <span class="badge" id="gaze-disp-badge">
              ${pred && pred.display ? esc(pred.display) + (pred.in_gap ? ' (between screens)' : '') : 'Screens'}
            </span>
          </div>
          <div class="row-gap">
            <span class="telemetry" id="gaze-coords">
              ${pred && pred.face_detected ? `X ${String(Math.round(pred.x)).padStart(4, '0')}  Y ${String(Math.round(pred.y)).padStart(4, '0')}` : 'X ----  Y ----'}
            </span>
            <button id="gaze-toggle-btn" class="btn btn-primary" type="button">
              ${running ? 'Turn off eyes' : 'Turn on eyes'}
            </button>
          </div>
        </div>

        <div class="viewport-stage">
          <div class="viewport-canvas-wrap">
            <canvas id="gaze-canvas"></canvas>
          </div>
        </div>

        <div class="telemetry-strip">
          <div class="telemetry-cell">
            <span class="eyebrow">Camera speed</span>
            <span class="big-readout" id="gaze-fps">${stats.measured_fps ? `${stats.measured_fps}` : '--'}</span>
            <span class="telemetry" id="gaze-frame-counts">${stats.frames_read || 0} pictures, ${stats.faces_detected || 0} with your face</span>
          </div>
          <div class="telemetry-cell">
            <span class="eyebrow">Learning</span>
            <span class="big-readout" id="gaze-adapt-state">${usingRidge ? 'Learned' : 'Starting out'}</span>
            <span class="telemetry" id="gaze-adapt-count">${samples} clicks learned</span>
          </div>
          <div class="telemetry-cell">
            <span class="eyebrow">Ring on screen</span>
            <span class="big-readout" id="gaze-overlay-readout">${overlayOn ? 'On' : 'Off'}</span>
            <span class="telemetry">A soft ring that never blocks clicks</span>
          </div>
          <div class="telemetry-cell">
            <span class="eyebrow">Eye movement</span>
            <span class="big-readout" id="gaze-kin">${pred ? esc(moveWord(pred.kinematics)) : 'Waiting'}</span>
            <span class="telemetry" id="gaze-suppressed">${stats.blinks_suppressed || 0} blinks and ${stats.outliers_suppressed || 0} jumps ignored</span>
          </div>
        </div>
      </div>

      <aside class="deck-rail">
        <section class="panel-section">
          <div class="row-between">
            <span class="eyebrow">Camera and ring</span>
            <button id="gaze-overlay-btn" class="btn btn-sm" type="button" ${!running ? 'disabled' : ''}>
              ${overlayOn ? 'Hide ring' : 'Show ring'}
            </button>
          </div>
          <div class="seg-group">
            <button class="seg-btn ${state.cameraMode === 'auto' ? 'active' : ''}" data-cam-mode="auto" type="button" ${running ? 'disabled' : ''}>Auto</button>
            <button class="seg-btn ${state.cameraMode === 'mono' ? 'active' : ''}" data-cam-mode="mono" type="button" ${running ? 'disabled' : ''}>One camera</button>
            <button class="seg-btn ${state.cameraMode === 'stereo' ? 'active' : ''}" data-cam-mode="stereo" type="button" ${running || !hasStereo ? 'disabled' : ''} title="${hasStereo ? 'Use two cameras' : 'Connect a second webcam to use two cameras'}">Two cameras</button>
          </div>
          <div class="telemetry">${cams.length ? esc(cams[0].name) : 'No webcam detected'}</div>
        </section>

        <section class="panel-section">
          <div class="row-between">
            <span class="eyebrow">Screens</span>
            <span class="telemetry">${monitors.length || 1} detected</span>
          </div>
          <select id="gaze-screen-select" aria-label="Screens to track">
            <option value="all" ${screenValue === 'all' ? 'selected' : ''}>All screens${monitors.length > 1 ? ` (${monitors.length})` : ''}</option>
            ${monitors.map((m) => `<option value="${esc(m.connector)}" ${screenValue === m.connector ? 'selected' : ''}>${esc(m.connector)}${m.is_primary ? ' (primary)' : ''}</option>`).join('')}
          </select>
          <div class="telemetry">${displayMode === 'selected' ? `Tracking is pinned to ${esc(selectedConn || 'the primary display')}.` : 'Tracking spans every connected display.'}</div>
        </section>

        <section class="panel-section">
          <div class="row-between">
            <span class="eyebrow">Screen layout</span>
            <div class="row-gap">
              <span class="badge ${(state.rig && state.rig.auto_rig !== false) ? 'ok' : 'warn'}" id="gaze-rig-status">
                ${(state.rig && state.rig.auto_rig !== false) ? ((state.rig && state.rig.rig_meta && state.rig.rig_meta.inferred) ? 'Auto' : 'Learning') : 'Manual'}
              </span>
              <button class="btn btn-sm" data-rig-preset="auto" type="button">Reset</button>
            </div>
          </div>
          <div class="row-gap" id="gaze-rig-chips">
            ${((state.rig && state.rig.displays) || []).map((d) => `
              <span class="telemetry">${esc(d.connector)} ${d.yaw_deg >= 0 ? '+' : ''}${Number(d.yaw_deg || 0).toFixed(1)} deg</span>
            `).join(' &nbsp;|&nbsp; ')}
          </div>
          <details>
            <summary class="telemetry" style="cursor:pointer;user-select:none;">Adjust layout by hand</summary>
            <div style="display:flex;flex-direction:column;gap:8px;margin-top:8px;">
              <div class="row-gap">
                <button class="btn btn-sm" data-rig-preset="flat" type="button">Flat</button>
                <button class="btn btn-sm" data-rig-preset="curved" type="button">Curved</button>
                <button class="btn btn-sm" data-rig-preset="swap" type="button" ${((state.rig && state.rig.displays) || []).length < 2 ? 'disabled' : ''}>Swap left and right</button>
              </div>
              ${((state.rig && state.rig.displays) || []).length ? (() => {
                const ds = state.rig.displays;
                if (state.selectedRigIdx >= ds.length) state.selectedRigIdx = 0;
                const ad = ds[state.selectedRigIdx];
                return `
                  <div class="seg-group">
                    ${ds.map((d, i) => `<button class="seg-btn ${i === state.selectedRigIdx ? 'active' : ''}" data-rig-sel="${i}" type="button">${esc(d.connector)}</button>`).join('')}
                  </div>
                  <div class="rig-num-grid">
                    <div class="rig-num-field"><label>Sideways (mm)</label><input type="number" step="10" data-rig-field="cx_mm" value="${ad.cx_mm}"></div>
                    <div class="rig-num-field"><label>Distance (mm)</label><input type="number" step="10" min="200" data-rig-field="cz_mm" value="${ad.cz_mm}"></div>
                    <div class="rig-num-field"><label>Turn (degrees)</label><input type="number" step="1" min="-75" max="75" data-rig-field="yaw_deg" value="${ad.yaw_deg}"></div>
                  </div>
                  <button id="rig-save-btn" class="btn btn-sm" type="button">Apply</button>
                `;
              })() : ''}
            </div>
          </details>
        </section>

        <section class="panel-section">
          <span class="eyebrow">Head position</span>
          <div class="attitude-row">
            <canvas id="attitude-canvas" class="attitude-dial" width="84" height="84"></canvas>
            <div style="display:flex;flex-direction:column;gap:4px;">
              <div class="telemetry" id="att-yaw">Turn ${pred ? `${(pred.yaw * 57.3).toFixed(1)}°` : '--'}</div>
              <div class="telemetry" id="att-pitch">Tilt ${pred ? `${(pred.pitch * 57.3).toFixed(1)}°` : '--'}</div>
              <div class="telemetry" id="att-roll">Lean ${pred ? `${(pred.roll * 57.3).toFixed(1)}°` : '--'}</div>
              <div class="telemetry" id="att-blink">Eyes ${pred && pred.blinking ? 'closed' : 'open'}</div>
            </div>
          </div>
        </section>

        <section class="panel-section">
          <div class="row-between">
            <span class="eyebrow">Learning from your clicks</span>
            <span class="telemetry">${samples} clicks</span>
          </div>
          <div class="seg-meter">${pips}</div>
          <div class="row-gap">
            <label class="telemetry">Start after (clicks) <input id="gaze-min-clicks" type="number" min="2" max="50" value="${minClicks}" style="width:54px;" ${running ? 'disabled' : ''}></label>
            <label class="telemetry">Smoothing <input id="gaze-ridge-alpha" type="number" step="0.005" min="0.0001" max="10" value="0.01" style="width:68px;" ${running ? 'disabled' : ''}></label>
          </div>
          <div class="row-gap">
            <button id="gaze-calibrate-btn" class="btn btn-sm" type="button">Follow the light</button>
            <button id="gaze-undo-btn" class="btn btn-sm" type="button" ${!running || samples === 0 ? 'disabled' : ''}>Undo click</button>
            <button id="gaze-reset-btn" class="btn btn-sm" type="button" ${!running || samples === 0 ? 'disabled' : ''}>Forget clicks</button>
          </div>
        </section>


      </aside>
    </div>
  `;

  root.querySelectorAll('[data-cam-mode]').forEach((btn) => {
    btn.addEventListener('click', () => { state.cameraMode = btn.dataset.camMode; renderGaze(root); });
  });

  root.querySelectorAll('[data-display-mode]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (btn.dataset.displayMode === displayMode) return;
      try {
        clearError();
        state.gaze = await api('/v1/gaze/display-mode', {
          method: 'POST',
          body: JSON.stringify({ mode: btn.dataset.displayMode }),
        });
        updateChrome();
        renderGaze(root);
      } catch (err) { showError('Could not change screens', err.message); }
    });
  });

  const screenSelect = document.getElementById('gaze-screen-select');
  if (screenSelect) {
    screenSelect.addEventListener('change', async () => {
      const value = screenSelect.value;
      const body = value === 'all'
        ? { mode: 'all', connector: '' }
        : { mode: 'selected', connector: value };
      try {
        clearError();
        state.gaze = await api('/v1/gaze/display-mode', { method: 'POST', body: JSON.stringify(body) });
        updateChrome();
        renderGaze(root);
      } catch (err) { showError('Could not change screens', err.message); }
    });
  }

  document.getElementById('gaze-toggle-btn').addEventListener('click', async () => {
    try {
      clearError();
      if (state.gaze && state.gaze.running) {
        state.gaze = await api('/v1/gaze/stop', { method: 'POST', body: '{}' });
        state.gazeTrail = [];
      } else {
        const minC = Number(document.getElementById('gaze-min-clicks').value) || 5;
        const alpha = Number(document.getElementById('gaze-ridge-alpha').value) || 0.01;
        state.gaze = await api('/v1/gaze/start', {
          method: 'POST',
          body: JSON.stringify({ camera_mode: state.cameraMode, min_clicks: minC, ridge_alpha: alpha, adapt_clicks: true }),
        });
      }
      updateChrome();
      renderGaze(root);
    } catch (err) {
      showError('Optical tracker error', err.message);
    }
  });

  document.getElementById('gaze-overlay-btn').addEventListener('click', async () => {
    state.gaze = await api('/v1/gaze/overlay', {
      method: 'POST',
      body: JSON.stringify({ enabled: !overlayOn }),
    });
    renderGaze(root);
  });

  root.querySelectorAll('[data-vp-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.viewportMode = btn.dataset.vpMode;
      if (state.viewportMode === '3d') viewport3d.setPreset('3d');
      else if (state.viewportMode === 'top') viewport3d.setPreset('top');
      renderGaze(root);
    });
  });
  root.querySelectorAll('[data-rig-sel]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.selectedRigIdx = Number(btn.dataset.rigSel);
      renderGaze(root);
    });
  });
  root.querySelectorAll('[data-rig-preset]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        clearError();
        state.rig = await api('/v1/displays/rig/preset', {
          method: 'POST',
          body: JSON.stringify({ preset: btn.dataset.rigPreset }),
        });
        renderGaze(root);
      } catch (err) { showError('Could not update 3D rig', err.message); }
    });
  });
  root.querySelectorAll('[data-rig-field]').forEach((inp) => {
    inp.addEventListener('input', () => {
      const d = state.rig && state.rig.displays && state.rig.displays[state.selectedRigIdx];
      if (!d) return;
      const v = parseFloat(inp.value);
      if (Number.isFinite(v)) d[inp.dataset.rigField] = v;
    });
  });
  const rigSaveBtn = document.getElementById('rig-save-btn');
  if (rigSaveBtn) {
    rigSaveBtn.addEventListener('click', async () => {
      try {
        clearError();
        state.rig = await api('/v1/displays/rig', { method: 'POST', body: JSON.stringify(state.rig) });
        renderGaze(root);
      } catch (err) { showError('Could not save 3D rig', err.message); }
    });
  }
  document.getElementById('gaze-calibrate-btn').addEventListener('click', () => onboarding.open('ready'));
  document.getElementById('gaze-undo-btn').addEventListener('click', async () => {
    state.gaze = await api('/v1/gaze/undo', { method: 'POST', body: '{}' });
    renderGaze(root);
  });
  document.getElementById('gaze-reset-btn').addEventListener('click', async () => {
    state.gaze = await api('/v1/gaze/reset', { method: 'POST', body: '{}' });
    state.gazeTrail = [];
    renderGaze(root);
  });
  const grantBtn = document.getElementById('gaze-grant-btn');
  if (grantBtn) grantBtn.addEventListener('click', requestInputPermission);

  if (state.viewportMode === 'top') viewport3d.setPreset('top');
  drawAttitudeDial();
  startGazeRaf();
}

function drawGazeCanvas() {
  const canvas = document.getElementById('gaze-canvas');
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * dpr);
  canvas.height = Math.floor(rect.height * dpr);
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const cs = getComputedStyle(document.documentElement);
  const surface = cs.getPropertyValue('--or-surface').trim();
  const elevated = cs.getPropertyValue('--or-surface-elevated').trim();
  const border = cs.getPropertyValue('--or-border').trim();
  const borderSoft = cs.getPropertyValue('--or-border-soft').trim();
  const accent = cs.getPropertyValue('--or-accent').trim();
  const ok = cs.getPropertyValue('--or-positive').trim();
  const muted = cs.getPropertyValue('--or-text-muted').trim();
  const text = cs.getPropertyValue('--or-text').trim();

  ctx.clearRect(0, 0, rect.width, rect.height);

  const g = state.gaze || { display: { width: 1920, height: 1080, monitors: [] } };
  const dw = Math.max(1, g.display.width || 1920);
  const dh = Math.max(1, g.display.height || 1080);

  const padX = 36, padY = 28;
  const scale = Math.min(Math.max(20, rect.width - padX * 2) / dw, Math.max(20, rect.height - padY * 2) / dh);
  const drawW = dw * scale, drawH = dh * scale;
  const ox = (rect.width - drawW) / 2, oy = (rect.height - drawH) / 2;

  const monitors = (g.display.monitors && g.display.monitors.length)
    ? g.display.monitors
    : [{ connector: 'DISPLAY', x: 0, y: 0, width: dw, height: dh }];

  for (const m of monitors) {
    const mx = ox + m.x * scale, my = oy + m.y * scale, mw = m.width * scale, mh = m.height * scale;
    ctx.fillStyle = elevated;
    ctx.fillRect(mx, my, mw, mh);
    ctx.strokeStyle = borderSoft;
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 4]);
    for (const f of [1 / 3, 2 / 3]) {
      ctx.beginPath(); ctx.moveTo(mx + mw * f, my); ctx.lineTo(mx + mw * f, my + mh); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(mx, my + mh * f); ctx.lineTo(mx + mw, my + mh * f); ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.strokeStyle = border;
    ctx.lineWidth = 1.25;
    ctx.strokeRect(mx, my, mw, mh);
    ctx.fillStyle = muted;
    ctx.font = '600 10px "MesloLGS Nerd Font Mono", monospace';
    ctx.textAlign = 'left';
    ctx.fillText(`${m.connector}  ${m.width}x${m.height}`, mx + 8, my + 16);
  }

  ctx.fillStyle = muted;
  ctx.font = '10px "MesloLGS Nerd Font Mono", monospace';
  ctx.textAlign = 'center';
  for (const frac of [0, 0.25, 0.5, 0.75, 1]) {
    const tx = ox + drawW * frac;
    ctx.strokeStyle = borderSoft;
    ctx.beginPath(); ctx.moveTo(tx, oy - 6); ctx.lineTo(tx, oy); ctx.stroke();
    ctx.fillText(String(Math.round(dw * frac)), tx, oy - 10);
  }

  for (const [sx, sy] of ((g.stats && g.stats.sample_points) || [])) {
    ctx.fillStyle = ok;
    ctx.globalAlpha = 0.75;
    ctx.beginPath(); ctx.arc(ox + sx * scale, oy + sy * scale, 3.2, 0, Math.PI * 2); ctx.fill();
    ctx.globalAlpha = 1.0;
  }

  const pred = g.prediction;
  if (!g.running || !pred || !pred.face_detected) {
    ctx.fillStyle = muted;
    ctx.font = '600 12px "MesloLGS Nerd Font Mono", monospace';
    ctx.textAlign = 'center';
    ctx.fillText(
      g.running ? 'AWAITING FACE LOCK' : 'PRESS START TRACKING FOR LIVE OPTICAL RETICLE',
      ox + drawW / 2,
      oy + drawH / 2
    );
    return;
  }

  const trail = state.gazeTrail;
  const sigColor = pred.using_ridge ? ok : accent;
  for (let i = 1; i < trail.length; i++) {
    ctx.strokeStyle = sigColor;
    ctx.globalAlpha = (i / trail.length) * 0.45;
    ctx.lineWidth = 1.5 + (i / trail.length) * 1.5;
    ctx.beginPath();
    ctx.moveTo(ox + trail[i - 1][0] * scale, oy + trail[i - 1][1] * scale);
    ctx.lineTo(ox + trail[i][0] * scale, oy + trail[i][1] * scale);
    ctx.stroke();
  }
  ctx.globalAlpha = 1.0;

  const gx = ox + pred.x * scale, gy = oy + pred.y * scale;
  const isHold = pred.blinking || pred.kinematics === 'blink_hold' || pred.kinematics === 'recovery';
  const radius = 15;
  const alphaScale = isHold ? 0.38 : 1.0;
  ctx.fillStyle = sigColor;
  ctx.globalAlpha = 0.12 * alphaScale;
  ctx.beginPath(); ctx.arc(gx, gy, radius, 0, Math.PI * 2); ctx.fill();

  ctx.globalAlpha = 0.9 * alphaScale;
  ctx.strokeStyle = sigColor;
  ctx.lineWidth = 2;
  ctx.beginPath(); ctx.arc(gx, gy, radius, 0, Math.PI * 2); ctx.stroke();

  ctx.fillStyle = text;
  ctx.beginPath(); ctx.arc(gx, gy, 2.8, 0, Math.PI * 2); ctx.fill();
  ctx.globalAlpha = 1.0;

  const tag = `${Math.round(pred.x)}, ${Math.round(pred.y)}`;
  ctx.font = '700 10px "MesloLGS Nerd Font Mono", monospace';
  const tw = ctx.measureText(tag).width + 10;
  const tx = Math.min(ox + drawW - tw - 4, gx + radius + 10);
  const ty = Math.max(oy + 14, gy - 10);
  ctx.fillStyle = surface; ctx.strokeStyle = border; ctx.lineWidth = 1;
  ctx.fillRect(tx, ty - 11, tw, 16); ctx.strokeRect(tx, ty - 11, tw, 16);
  ctx.fillStyle = text; ctx.textAlign = 'left'; ctx.fillText(tag, tx + 5, ty);
}

function drawAttitudeDial() {
  const canvas = document.getElementById('attitude-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width, h = canvas.height, cx = w / 2, cy = h / 2, r = w / 2 - 4;
  ctx.clearRect(0, 0, w, h);
  const cs = getComputedStyle(document.documentElement);
  const borderSoft = cs.getPropertyValue('--or-border-soft').trim();
  const accent = cs.getPropertyValue('--or-accent').trim();
  const muted = cs.getPropertyValue('--or-text-muted').trim();
  ctx.strokeStyle = borderSoft; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(cx - r, cy); ctx.lineTo(cx + r, cy); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(cx, cy - r); ctx.lineTo(cx, cy + r); ctx.stroke();
  const pred = state.gaze && state.gaze.prediction;
  if (!pred || !pred.face_detected) {
    ctx.fillStyle = muted; ctx.beginPath(); ctx.arc(cx, cy, 3, 0, Math.PI * 2); ctx.fill();
    return;
  }
  ctx.save(); ctx.translate(cx, cy); ctx.rotate(-pred.roll);
  ctx.strokeStyle = muted; ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.moveTo(-r + 6, 0); ctx.lineTo(r - 6, 0); ctx.stroke();
  ctx.restore();
  const bx = cx + Math.max(-1, Math.min(1, -pred.yaw * 1.8)) * (r - 8);
  const by = cy + Math.max(-1, Math.min(1, pred.pitch * 1.8)) * (r - 8);
  ctx.fillStyle = accent; ctx.beginPath(); ctx.arc(bx, by, 5, 0, Math.PI * 2); ctx.fill();
}

// ---- SESSIONS WORKBENCH ------------------------------------------------

async function loadSessionsList() {
  const [listRes, recallRes] = await Promise.all([
    api('/v1/sessions').catch(() => ({ sessions: [] })),
    api('/v1/sessions/recall').catch(() => null),
  ]);
  state.sessions = listRes.sessions || [];
  state.recall = recallRes;
  updateChrome();
  if (state.sessions.length > 0) {
    if (!state.sessions.some((s) => s.session_id === state.selectedSessionId)) {
      state.selectedSessionId = state.sessions[0].session_id;
    }
    await loadSessionDetail(state.selectedSessionId);
  } else {
    state.selectedSessionId = null;
    state.sessionDetail = null;
  }
}

async function loadSessionDetail(sid) {
  if (!sid) { state.sessionDetail = null; return; }
  state.sessionDetail = await api(`/v1/sessions/${encodeURIComponent(sid)}`).catch(() => null);
  state.selectedEventIdx = 0;
}

function filteredSessionEvents() {
  const events = (state.sessionDetail && state.sessionDetail.events) || [];
  const out = [];
  events.forEach((ev, idx) => {
    const inter = ev.interaction || {};
    const kind = inter.kind || 'frame';
    const mouse = inter.mouse;
    const cands = (ev.screen && ev.screen.candidates) || [];
    const covered = Boolean(mouse && cands.some((c) => {
      const b = c.bbox || [0, 0, 0, 0];
      return mouse[0] >= b[0] && mouse[0] <= b[0] + b[2] && mouse[1] >= b[1] && mouse[1] <= b[1] + b[3];
    }));
    if (state.eventFilter === 'clicks' && kind !== 'click') return;
    if (state.eventFilter === 'missed' && (kind !== 'click' || covered)) return;
    if (state.eventFilter === 'rejected' && inter.accepted !== false) return;
    out.push({ idx, ev, covered });
  });
  return out;
}

function renderSessions(root) {
  const r = state.recall || { sessions: 0, clicks: 0, hits: 0, overall_recall: null, gate_met: false };
  const rows = filteredSessionEvents();
  if (state.selectedEventIdx >= rows.length) state.selectedEventIdx = Math.max(0, rows.length - 1);
  const activeRow = rows[state.selectedEventIdx] || null;
  const activeEv = activeRow ? activeRow.ev : null;
  const inter = (activeEv && activeEv.interaction) || {};
  const screen = (activeEv && activeEv.screen) || {};

  root.innerHTML = `
    <div class="viewport-bar">
      <div class="row-gap">
        <span class="eyebrow">Phase 1 Recall Gate (>95%)</span>
        <span class="badge ${r.gate_met ? 'ok' : r.clicks > 0 ? 'warn' : ''}">
          ${r.overall_recall != null ? `${(r.overall_recall * 100).toFixed(1)}% (${r.hits}/${r.clicks})` : 'NO DATA'}
        </span>
      </div>
      <div class="row-gap">
        <button id="sess-sample-btn" class="btn btn-sm" type="button">Create sample</button>
        <button id="sess-export-btn" class="btn btn-sm btn-primary" type="button" ${state.sessions.length ? '' : 'disabled'}>Export split</button>
      </div>
    </div>
    <div class="sessions-deck">
      <div class="sessions-col">
        <div class="panel-section" style="padding:12px 14px;">
          <div class="row-between">
            <span class="eyebrow">Sessions (${state.sessions.length})</span>
            <button id="sess-del-btn" class="btn btn-sm" type="button" ${state.selectedSessionId ? '' : 'disabled'}>Delete</button>
          </div>
        </div>
        <div class="list-scroll">
          ${state.sessions.map((s) => `
            <button class="list-item ${s.session_id === state.selectedSessionId ? 'selected' : ''}" data-sid="${esc(s.session_id)}" type="button">
              <strong style="font-family:var(--or-font-mono);font-size:0.76rem;">${esc(s.session_id.slice(0, 14))}</strong>
              <span class="telemetry">${s.click_count} clicks (${s.recall != null ? `${Math.round(s.recall * 100)}%` : '--'})</span>
              <span class="telemetry">${esc((s.apps || []).slice(0, 2).join(', ') || 'no apps')}</span>
            </button>
          `).join('') || '<span class="muted" style="padding:12px;">No sessions recorded.</span>'}
        </div>
      </div>
      <div class="sessions-col" style="background:var(--or-bg);">
        <div class="viewport-bar">
          <span class="eyebrow">Inspector (click box to assign target)</span>
          <span class="telemetry">${activeRow ? `#${activeRow.idx} | ${esc(screen.app || 'unknown')} | ${(screen.candidates || []).length} boxes` : 'No event'}</span>
        </div>
        <div class="viewport-stage">
          <div class="viewport-canvas-wrap"><canvas id="session-canvas" style="cursor:crosshair;"></canvas></div>
        </div>
        <div class="telemetry-strip">
          <div class="telemetry-cell"><span class="eyebrow">top1</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics.top1)}</span></div>
          <div class="telemetry-cell"><span class="eyebrow">baseline_top1</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics.baseline_top1)}</span></div>
          <div class="telemetry-cell"><span class="eyebrow">hit@50px</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics['hit@50px'])}</span></div>
          <div class="telemetry-cell"><span class="eyebrow">recall@3</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics['candidate_recall@3'])}</span></div>
        </div>
      </div>
      <div class="sessions-col">
        <div class="panel-section" style="padding:12px 14px;">
          <div class="row-between">
            <span class="eyebrow">Events (${rows.length})</span>
            <select id="sess-filter">
              <option value="all" ${state.eventFilter === 'all' ? 'selected' : ''}>All</option>
              <option value="clicks" ${state.eventFilter === 'clicks' ? 'selected' : ''}>Clicks</option>
              <option value="missed" ${state.eventFilter === 'missed' ? 'selected' : ''}>Missed</option>
              <option value="rejected" ${state.eventFilter === 'rejected' ? 'selected' : ''}>Rejected</option>
            </select>
          </div>
        </div>
        <div class="list-scroll">
          ${rows.map((row, pos) => {
            const it = row.ev.interaction || {};
            const tag = it.accepted === true ? 'OK' : it.accepted === false ? 'REJ' : 'NEW';
            const hit = it.kind === 'click' ? (row.covered ? ' [HIT]' : ' [MISS]') : '';
            return `<button class="list-item ${pos === state.selectedEventIdx ? 'selected' : ''}" data-pos="${pos}" type="button"><span class="telemetry">#${String(row.idx).padStart(3, '0')} ${esc(it.kind || 'frame')} ${tag}${hit}</span></button>`;
          }).join('') || '<span class="muted" style="padding:12px;">No matching events.</span>'}
        </div>
        <div class="panel-section" style="border-top:1px solid var(--or-border-soft);padding:14px;">
          <div class="telemetry">Target: ${esc(inter.target || 'none')}</div>
          <div class="telemetry">Accepted: ${esc(String(inter.accepted))}</div>
          <div class="row-gap">
            <button id="ev-accept-btn" class="btn btn-sm" type="button" ${activeRow ? '' : 'disabled'}>Accept (A)</button>
            <button id="ev-reject-btn" class="btn btn-sm" type="button" ${activeRow ? '' : 'disabled'}>Reject (R)</button>
            <button id="ev-clear-btn" class="btn btn-sm" type="button" ${activeRow ? '' : 'disabled'}>Clear</button>
            <button id="ev-del-btn" class="btn btn-sm btn-danger" type="button" ${activeRow ? '' : 'disabled'}>Del</button>
          </div>
        </div>
      </div>
    </div>
  `;

  document.getElementById('sess-sample-btn').addEventListener('click', async () => {
    await api('/v1/sessions/sample', { method: 'POST', body: '{}' });
    await loadSessionsList(); renderSessions(root);
  });
  document.getElementById('sess-export-btn').addEventListener('click', async () => {
    try {
      const res = await api('/v1/sessions/export', { method: 'POST', body: '{}' });
      showError('Exported session-level split', `Saved train/val/test JSONL files to ${res.out_dir}`, { command: res.out_dir });
    } catch (err) { showError('Export failed', err.message); }
  });
  document.getElementById('sess-del-btn').addEventListener('click', async () => {
    if (!state.selectedSessionId || !confirm(`Delete session ${state.selectedSessionId}?`)) return;
    await api(`/v1/sessions/${encodeURIComponent(state.selectedSessionId)}`, { method: 'DELETE' });
    state.selectedSessionId = null; await loadSessionsList(); renderSessions(root);
  });
  root.querySelectorAll('[data-sid]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      state.selectedSessionId = btn.dataset.sid; await loadSessionDetail(state.selectedSessionId); renderSessions(root);
    });
  });
  document.getElementById('sess-filter').addEventListener('change', (e) => {
    state.eventFilter = e.target.value; state.selectedEventIdx = 0; renderSessions(root);
  });
  root.querySelectorAll('[data-pos]').forEach((btn) => {
    btn.addEventListener('click', () => { state.selectedEventIdx = Number(btn.dataset.pos); renderSessions(root); });
  });
  if (activeRow) {
    document.getElementById('ev-accept-btn').addEventListener('click', () => patchCurrentEvent({ accepted: true }));
    document.getElementById('ev-reject-btn').addEventListener('click', () => patchCurrentEvent({ accepted: false }));
    document.getElementById('ev-clear-btn').addEventListener('click', () => patchCurrentEvent({ target: null }));
    document.getElementById('ev-del-btn').addEventListener('click', deleteCurrentEvent);
  }
  drawSessionCanvas();
}

function fmtMetric(v) { return v == null ? 'n/a' : Number(v).toFixed(3); }
let lastSessionCoordSize = [1280, 720];

function drawSessionCanvas() {
  const canvas = document.getElementById('session-canvas');
  if (!canvas) return;
  const rows = filteredSessionEvents();
  const activeRow = rows[state.selectedEventIdx] || null;
  const ev = activeRow ? activeRow.ev : null;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * dpr); canvas.height = Math.floor(rect.height * dpr);
  const ctx = canvas.getContext('2d'); ctx.scale(dpr, dpr);
  const cs = getComputedStyle(document.documentElement);
  const elevated = cs.getPropertyValue('--or-surface-elevated').trim();
  const border = cs.getPropertyValue('--or-border').trim();
  const muted = cs.getPropertyValue('--or-text-muted').trim();
  const ok = cs.getPropertyValue('--or-positive').trim();
  const err = cs.getPropertyValue('--or-negative').trim();
  const warn = cs.getPropertyValue('--or-warning').trim();
  ctx.clearRect(0, 0, rect.width, rect.height);
  if (!ev) {
    ctx.fillStyle = muted; ctx.font = '600 12px "MesloLGS Nerd Font Mono", monospace'; ctx.textAlign = 'center';
    ctx.fillText('SELECT AN EVENT TO INSPECT CANDIDATES', rect.width / 2, rect.height / 2);
    return;
  }
  const screen = ev.screen || {}, cands = screen.candidates || [], inter = ev.interaction || {}, pred = ev.prediction || {};
  const renderOverlays = (cw, ch) => {
    lastSessionCoordSize = [cw, ch];
    const sx = rect.width / Math.max(1, cw), sy = rect.height / Math.max(1, ch);
    for (const c of cands) {
      const b = c.bbox || [0, 0, 0, 0];
      const isTarget = inter.target && c.id === inter.target;
      ctx.strokeStyle = isTarget ? ok : muted; ctx.lineWidth = isTarget ? 2 : 1;
      ctx.fillStyle = isTarget ? 'rgba(67, 183, 119, 0.2)' : 'rgba(130, 125, 118, 0.08)';
      ctx.fillRect(b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy);
      ctx.strokeRect(b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy);
    }
    if (pred.pixel && pred.pixel.length === 2) {
      ctx.strokeStyle = warn; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(pred.pixel[0] * sx, pred.pixel[1] * sy, 7, 0, Math.PI * 2); ctx.stroke();
    }
    if (inter.mouse && inter.mouse.length === 2) {
      const mx = inter.mouse[0] * sx, my = inter.mouse[1] * sy;
      ctx.strokeStyle = activeRow.covered ? ok : err; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(mx - 9, my); ctx.lineTo(mx + 9, my); ctx.moveTo(mx, my - 9); ctx.lineTo(mx, my + 9); ctx.stroke();
    }
  };
  if (screen.screenshot && state.selectedSessionId) {
    const img = new Image();
    img.onload = () => { ctx.drawImage(img, 0, 0, rect.width, rect.height); renderOverlays(img.naturalWidth || 1920, img.naturalHeight || 1080); };
    img.onerror = () => { ctx.fillStyle = elevated; ctx.fillRect(0, 0, rect.width, rect.height); renderOverlays(1280, 720); };
    img.src = `/v1/sessions/${encodeURIComponent(state.selectedSessionId)}/blobs/${encodeURIComponent(screen.screenshot)}.png`;
  } else {
    let mw = 1280, mh = 720;
    for (const c of cands) { if (c.bbox) { mw = Math.max(mw, c.bbox[0] + c.bbox[2] + 40); mh = Math.max(mh, c.bbox[1] + c.bbox[3] + 40); } }
    if (inter.mouse) { mw = Math.max(mw, inter.mouse[0] + 60); mh = Math.max(mh, inter.mouse[1] + 60); }
    ctx.fillStyle = elevated; ctx.fillRect(0, 0, rect.width, rect.height);
    ctx.strokeStyle = border; ctx.strokeRect(0.5, 0.5, rect.width - 1, rect.height - 1);
    renderOverlays(mw, mh);
  }
  canvas.onclick = (e) => {
    const bounds = canvas.getBoundingClientRect();
    const x = ((e.clientX - bounds.left) / Math.max(1, bounds.width)) * lastSessionCoordSize[0];
    const y = ((e.clientY - bounds.top) / Math.max(1, bounds.height)) * lastSessionCoordSize[1];
    const hits = cands.filter((c) => { const b = c.bbox || [0, 0, 0, 0]; return x >= b[0] && x <= b[0] + b[2] && y >= b[1] && y <= b[1] + b[3]; });
    if (hits.length) { hits.sort((a, b) => (a.bbox[2] * a.bbox[3]) - (b.bbox[2] * b.bbox[3])); patchCurrentEvent({ target: hits[0].id, accepted: true }); }
  };
}

async function patchCurrentEvent(patch) {
  const rows = filteredSessionEvents(), activeRow = rows[state.selectedEventIdx];
  if (!activeRow || !state.selectedSessionId) return;
  try {
    await api(`/v1/sessions/${encodeURIComponent(state.selectedSessionId)}/events/${activeRow.idx}`, { method: 'PATCH', body: JSON.stringify(patch) });
    await loadSessionDetail(state.selectedSessionId);
    state.recall = await api('/v1/sessions/recall').catch(() => state.recall);
    updateChrome(); renderView();
  } catch (err) { showError('Could not update event', err.message); }
}

async function deleteCurrentEvent() {
  const rows = filteredSessionEvents(), activeRow = rows[state.selectedEventIdx];
  if (!activeRow || !state.selectedSessionId) return;
  try {
    await api(`/v1/sessions/${encodeURIComponent(state.selectedSessionId)}/events/${activeRow.idx}`, { method: 'DELETE' });
    await loadSessionDetail(state.selectedSessionId);
    state.recall = await api('/v1/sessions/recall').catch(() => state.recall);
    updateChrome(); renderView();
  } catch (err) { showError('Could not delete event', err.message); }
}

// ---- ACTIVITY VIEW -----------------------------------------------------

function renderActivity(root) {
  const items = state.history || [];
  root.innerHTML = `
    <h1 class="h-serif" >Activity</h1>
    <section class="oled on-dark" aria-label="Recent actions">
      <div class="silk">Recent</div>
      ${items.length ? `<ul class="log" tabindex="0" aria-label="Recent actions">${items.map((it) => `
        <li><span class="t">${esc(timeLabel(it.created_at))}</span>
        <span class="m">${esc(it.transcript || it.result || '')}${it.success === false ? '<br><span class="n">That didn’t work. Nothing was changed.</span>' : (it.target || it.result) && it.transcript ? `<br><span class="n">${esc(it.target || it.result)}</span>` : ''}</span></li>`).join('')}</ul>`
      : '<div style="padding:56px 0;text-align:center;color:var(--oled-muted);font-size:1.3rem">Nothing yet. Say “click” to try it.</div>'}
    </section>
    <div class="on-dark"><button id="act-manage" class="key quiet" type="button">Delete history in Settings</button></div>
  `;
  document.getElementById('act-manage').addEventListener('click', () => setView('settings'));
}

// ---- SETTINGS TWO-PANE SUB-NAVIGATION + 3D DISPLAY RIG EDITOR ----------

function platformSpecs({ includeHidden = false } = {}) {
  return (state.schema || []).filter((spec) => {
    if (spec.hidden && !includeHidden) return false;
    const plats = spec.platforms || ['all'];
    if (!(plats.includes('all') || plats.includes(state.host))) return false;
    if (spec.key === 'cam2_by_id' && state.config.camera_mode === 'mono') return false;
    if (!includeHidden && spec.visible_when && !state.config[spec.visible_when]) return false;
    return true;
  });
}

async function loadAudioDevices() {
  try {
    state.audioDevices = await api('/v1/audio/devices');
  } catch (err) {
    state.audioDevices = { devices: [], selected: null, error: err.message };
  }
}

async function loadCameraDevices() {
  try {
    state.cameraDevices = await api('/v1/cameras/devices');
  } catch (err) {
    state.cameraDevices = { devices: [], selected: {}, error: err.message };
  }
}

function renderSettings(root) {
  if (!state.settingsAdvanced) { renderSimpleSettings(root); return; }
  renderAdvancedSettings(root);
}

function setRow(label, help, control) {
  return `<div class="row-rule"><div class="txt"><strong>${esc(label)}</strong><small>${esc(help)}</small></div>${control}</div>`;
}
function setSwitch(key, label) {
  const on = Boolean(state.config[key]);
  return `<label class="sw"><input type="checkbox" role="switch" aria-label="${esc(label)}" data-setting-key="${esc(key)}" data-setting-type="bool" ${on ? 'checked' : ''}><span class="trk"></span><span class="st"></span></label>`;
}

const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
// Key names in the words the user's own keyboard prints (macOS: Control/Option/Command).
function keyLabel(code) {
  let t = String(code).replace(/^KEY_/, '').replace(/_/g, ' ').toLowerCase();
  const side = t.startsWith('left') ? 'Left ' : t.startsWith('right') ? 'Right ' : '';
  const base = t.replace(/^(left|right)/, '');
  const names = IS_MAC
    ? { ctrl: 'Control', alt: 'Option', meta: 'Command', shift: 'Shift' }
    : { ctrl: 'Ctrl', alt: 'Alt', meta: 'Super', shift: 'Shift' };
  return names[base] ? side + names[base] : t.replace(/^./, (c) => c.toUpperCase());
}

function renderSimpleSettings(root) {
  const always = Boolean(state.config.always_on_voice);
  const ptt = (state.schema || []).find((s) => s.key === 'ptt_hotkey');
  const pttVal = state.config.ptt_hotkey !== undefined ? state.config.ptt_hotkey : (ptt && ptt.default);
  const pttControl = ptt && ptt.options && ptt.options.length
    ? `<select data-setting-key="ptt_hotkey" data-setting-type="str" aria-label="Key to hold">${ptt.options.map((o) => `<option value="${esc(o)}" ${o === pttVal ? 'selected' : ''}>${esc(keyLabel(o))}</option>`).join('')}</select>`
    : '';
  root.innerHTML = `
    <h1 class="h-serif" >Settings</h1>
    <section class="chassis settings-chassis" aria-label="Settings">
      ${screws()}
      ${setRow('Listening', always ? '“Always” listens for your voice all the time.' : '“Hold a key” keeps the microphone off until you hold the key.',
        `<fieldset class="seg" style="min-width:0"><legend style="position:absolute;left:-9999px">Listening</legend>
          <label><input type="radio" name="listen" value="always" ${always ? 'checked' : ''}><span>Always</span></label>
          <label><input type="radio" name="listen" value="hold" ${always ? '' : 'checked'}><span>Hold a key</span></label></fieldset>`)}
      ${always ? '' : setRow('Key to hold', 'Hold this key while you speak.', pttControl)}
      ${setRow('Eyes', 'Camera and learning.', '<button id="set-open-eyes" class="key" type="button">Open Eyes</button>')}
      ${setRow('Show where I’m looking', 'A soft ring only. It never moves your mouse.', setSwitch('gaze_cursor_overlay', 'Show where I am looking'))}
      ${setRow('Click sounds', 'A soft click when listening starts and stops, and a tone when text is ready.', `<label class="sw"><input id="set-sounds" type="checkbox" role="switch" aria-label="Click sounds" ${soundsEnabled() ? 'checked' : ''}><span class="trk"></span><span class="st"></span></label>`)}
      ${setRow('Delete history', state.settingsNote || 'Removes the list of actions on the Activity page. This cannot be undone.', state.confirmDelete
        ? '<span class="row-gap"><button id="set-del-yes" class="btn btn-danger" type="button">Delete it</button><button id="set-del-no" class="key" type="button">Keep it</button></span>'
        : '<button id="set-del" class="key" type="button">Delete history…</button>')}
      ${setRow('Save clicks to improve accuracy', 'Off: nothing is kept. On: click positions and screen outlines are saved on this computer.', setSwitch('gaze_collect_enabled', 'Save clicks to improve accuracy'))}
    </section>
    <details class="dev on-dark"><summary>For developers</summary>
      <p class="muted" style="margin:0 0 12px">Models, cameras, AI providers and diagnostics.</p>
      <button id="set-more" class="key dk" type="button">More settings</button>
    </details>
  `;
  root.querySelectorAll('input[name="listen"]').forEach((el) => el.addEventListener('change', async () => {
    try {
      clearError();
      const res = await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action: 'set_config', arg: { always_on_voice: el.value === 'always' } }) });
      if (res.result && res.result.config) state.config = res.result.config; else state.config.always_on_voice = el.value === 'always';
      renderSettings(root);
    } catch (err) { showError('Could not change listening', err.message); }
  }));
  document.getElementById('set-open-eyes').addEventListener('click', () => setView('gaze'));
  const delBtn = document.getElementById('set-del');
  if (delBtn) delBtn.addEventListener('click', () => { state.confirmDelete = true; state.settingsNote = ''; renderSettings(root); });
  const delNo = document.getElementById('set-del-no');
  if (delNo) delNo.addEventListener('click', () => { state.confirmDelete = false; renderSettings(root); });
  const delYes = document.getElementById('set-del-yes');
  if (delYes) delYes.addEventListener('click', async () => {
    try {
      clearError();
      await api('/v1/history/clear', { method: 'POST', body: '{}' });
      state.history = [];
      state.confirmDelete = false;
      state.settingsNote = 'History deleted.';
      renderSettings(root);
    } catch (err) { showError('Could not delete history', err.message); }
  });
  document.getElementById('set-sounds').addEventListener('change', (e) => { setSoundsEnabled(e.target.checked); if (e.target.checked) playSound('start'); });
  document.getElementById('set-more').addEventListener('click', () => { state.settingsAdvanced = true; syncHash(); renderSettings(root); });
  root.querySelectorAll('[data-setting-key]').forEach((el) => el.addEventListener('change', async () => {
    const key = el.dataset.settingKey;
    const val = el.dataset.settingType === 'bool' ? el.checked : el.value;
    try {
      clearError();
      const res = await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action: 'set_config', arg: { [key]: val } }) });
      if (res.result && res.result.config) state.config = res.result.config;
      if (key === 'gaze_cursor_overlay') state.gaze = await api('/v1/gaze/overlay', { method: 'POST', body: JSON.stringify({ enabled: Boolean(val) }) });
    } catch (err) { showError(`Could not save ${key}`, err.message); }
  }));
}

function renderAdvancedSettings(root) {
  const specs = platformSpecs();
  const q = state.settingsQuery.trim().toLowerCase();
  const sections = ['Hardware', 'Intelligence', 'System'];

  const navHtml = sections.map((sec) => `
    <div class="nav-group">
      <div class="nav-heading">${esc(sec)}</div>
      ${SETTINGS_TABS.filter((t) => t.section === sec).map((t) => `
        <button class="nav-btn ${!q && state.settingsTab === t.id ? 'active' : ''}" data-set-tab="${esc(t.id)}" type="button">
          <span class="nav-label">${esc(t.label)}</span>
        </button>
      `).join('')}
    </div>
  `).join('');

  let paneHtml = '';
  if (q) {
    const matches = platformSpecs({ includeHidden: true }).filter((s) => `${s.label} ${s.help} ${s.key} ${s.group}`.toLowerCase().includes(q));
    paneHtml = `
      <div class="settings-card">
        <span class="eyebrow">Search results (${matches.length} on ${esc(state.host)})</span>
        ${matches.map((s) => renderSpecControl(s, state.config[s.key])).join('') || '<p class="muted">No matching settings for this platform.</p>'}
      </div>
    `;
  } else if (state.settingsTab === 'llm') {
    paneHtml = renderLlmSettingsPane(specs);
  } else if (state.settingsTab === 'advanced') {
    paneHtml = renderAdvancedSettingsPane(specs);
  } else if (state.settingsTab === 'system') {
    const env = (state.gaze && state.gaze.environment) || {};
    const model = state.models || {};
    paneHtml = `
      <div class="settings-card">
        <span class="eyebrow">Host Permissions (${esc(state.host)})</span>
        <div class="field-row">
          <div class="field-label">
            <strong>${state.host === 'macos' ? 'Input Monitoring (global click capture)' : 'Global click capture (/dev/input/event*)'}</strong>
            <small>${env.input_group_active ? 'Active and readable for passive click adaptation and session recording.' : (state.host === 'macos' ? 'Not allowed yet. Grant opens the macOS prompt or the exact System Settings pane.' : 'Locked: authorize via PolicyKit or run the manual command.')}</small>
          </div>
          ${env.input_group_active ? '<span class="badge ok">Active</span>' : '<button id="set-grant-input" class="btn btn-sm" type="button">Grant access</button>'}
        </div>
        <div class="field-row">
          <div class="field-label">
            <strong>Speech-to-text model (${esc(model.name || 'Parakeet TDT 0.6B v3')})</strong>
            <small>Status: ${esc(model.state || 'unknown')}</small>
          </div>
          ${model.ready ? '<span class="badge ok">Ready offline</span>' : '<button id="set-dl-model" class="btn btn-sm" type="button">Download</button>'}
        </div>
      </div>
    `;
  } else {
    const tabMeta = SETTINGS_TABS.find((t) => t.id === state.settingsTab);
    const groupSpecs = specs.filter((s) => tabMeta && s.group === tabMeta.group);
    paneHtml = `
      <div class="settings-card">
        <div class="row-between" style="margin-bottom:6px;">
          <span class="eyebrow">${esc(tabMeta ? tabMeta.label : 'Settings')} (${esc(state.host)})</span>
          <span class="telemetry">${groupSpecs.length} setting(s)</span>
        </div>
        ${groupSpecs.map((s) => renderSpecControl(s, state.config[s.key])).join('') || '<p class="muted">No platform settings in this group.</p>'}
      </div>
    `;
  }

  root.innerHTML = `
    <div class="settings-shell">
      <nav class="settings-nav" aria-label="Settings categories">
        <button id="settings-back-btn" class="settings-back key dk" type="button">&larr; Simple settings</button>
        <input id="settings-search" type="text" placeholder="Search settings..." value="${esc(state.settingsQuery)}">
        ${navHtml}
      </nav>
      <div class="settings-pane">
        ${paneHtml}
      </div>
    </div>
  `;

  document.getElementById('settings-back-btn').addEventListener('click', () => { state.settingsAdvanced = false; syncHash(); renderSettings(root); });
  document.getElementById('settings-search').addEventListener('input', (e) => {
    state.settingsQuery = e.target.value;
    renderSettings(root);
    const inp = document.getElementById('settings-search');
    if (inp) { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
  });
  root.querySelectorAll('[data-set-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.settingsQuery = '';
      state.settingsTab = btn.dataset.setTab; syncHash();
      renderSettings(root);
      if (state.settingsTab === 'llm' && state.llmProviders) {
        const aid = state.llmProviders.active_id;
        if (!state.llmOptions || state.llmOptions.id !== aid) loadLlmOptions(aid);
      } else if (state.settingsTab === 'voice') {
        loadAudioDevices().then(() => {
          if (state.view === 'settings' && state.settingsTab === 'voice') renderSettings(root);
        });
      } else if (state.settingsTab === 'cameras') {
        loadCameraDevices().then(() => {
          if (state.view === 'settings' && state.settingsTab === 'cameras') renderSettings(root);
        });
      }
    });
  });

  if (!q && state.settingsTab === 'voice' && !state.audioDevices) {
    loadAudioDevices().then(() => {
      if (state.view === 'settings' && state.settingsTab === 'voice') renderSettings(root);
    });
  }
  if (!q && state.settingsTab === 'cameras' && !state.cameraDevices) {
    loadCameraDevices().then(() => {
      if (state.view === 'settings' && state.settingsTab === 'cameras') renderSettings(root);
    });
  }

  if (!q && state.settingsTab === 'llm') {
    root.querySelectorAll('[data-llm-select]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          clearError();
          const res = await api('/v1/llm/select', {
            method: 'POST',
            body: JSON.stringify({ id: btn.dataset.llmSelect }),
          });
          state.llmProviders = res;
          if (res.config) state.config = res.config;
          renderSettings(root);
          loadLlmOptions(res.active_id);
        } catch (err) { showError('Could not switch AI provider', err.message); }
      });
    });
    const modelSel = document.getElementById('llm-model-select');
    if (modelSel) {
      modelSel.addEventListener('change', async () => {
        try {
          clearError();
          const res = await api('/v1/llm/configure', {
            method: 'POST',
            body: JSON.stringify({ model: modelSel.value }),
          });
          state.llmProviders = res;
          if (res.config) state.config = res.config;
          renderSettings(root);
        } catch (err) { showError('Could not set model', err.message); }
      });
    }
    root.querySelectorAll('[data-llm-effort]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          clearError();
          const res = await api('/v1/llm/configure', {
            method: 'POST',
            body: JSON.stringify({ reasoning_effort: btn.dataset.llmEffort }),
          });
          state.llmProviders = res;
          if (res.config) state.config = res.config;
          renderSettings(root);
        } catch (err) { showError('Could not set reasoning effort', err.message); }
      });
    });
    const refBtn = document.getElementById('llm-refresh-models');
    if (refBtn && state.llmProviders) {
      refBtn.addEventListener('click', () => loadLlmOptions(state.llmProviders.active_id, { force: true }));
    }
  }

  const grantBtn = document.getElementById('set-grant-input');
  if (grantBtn) grantBtn.addEventListener('click', requestInputPermission);
  const dlBtn = document.getElementById('set-dl-model');
  if (dlBtn) {
    dlBtn.addEventListener('click', async () => {
      await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action: 'models_download' }) });
      setView('settings');
    });
  }

  root.querySelectorAll('[data-setting-key]').forEach((el) => {
    el.addEventListener('change', async () => {
      const key = el.dataset.settingKey;
      const vtype = el.dataset.settingType;
      let val;
      if (vtype === 'bool') val = el.checked;
      else if (vtype === 'int') val = parseInt(el.value, 10);
      else if (vtype === 'float') val = parseFloat(el.value);
      else if (vtype === 'auto') val = el.value === '' ? null : /^\d+$/.test(el.value) ? parseInt(el.value, 10) : el.value;
      else val = el.value;
      try {
        clearError();
        const res = await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action: 'set_config', arg: { [key]: val } }) });
        if (res.result && res.result.config) state.config = res.result.config;
        if (key === 'display_mode' || key === 'display_connector') {
          const mode = key === 'display_mode' ? String(val) : String(state.config.display_mode || 'all');
          const connector = key === 'display_connector' ? String(val) : String(state.config.display_connector || '');
          state.gaze = await api('/v1/gaze/display-mode', { method: 'POST', body: JSON.stringify({ mode, connector }) });
        } else if (key === 'gaze_cursor_overlay') {
          state.gaze = await api('/v1/gaze/overlay', { method: 'POST', body: JSON.stringify({ enabled: Boolean(val) }) });
        } else if (key === 'dev_active_monitor_border') {
          state.gaze = await api('/v1/gaze/dev-border', { method: 'POST', body: JSON.stringify({ enabled: Boolean(val) }) });
        }
        const parents = new Set((state.schema || []).map((s) => s.visible_when).filter(Boolean));
        if (parents.has(key)) renderSettings(root);
      } catch (err) { showError(`Invalid value for ${key}`, err.message); }
    });
  });
}

function renderDisplaysRigPane() {
  const displays = (state.rig && state.rig.displays) || [];
  const autoRig = state.rig ? state.rig.auto_rig !== false : true;
  const meta = (state.rig && state.rig.rig_meta) || {};
  const clicksByDisp = meta.clicks_per_display || {};
  if (state.selectedRigIdx >= displays.length) state.selectedRigIdx = 0;
  const active = displays[state.selectedRigIdx] || null;

  return `
    <div class="settings-card" style="gap:14px;">
      <div class="row-between">
        <div>
          <span class="eyebrow">Automatic 3D Multi-Display Detection</span>
          <div class="telemetry">
            Keyless infers monitor order (including swapped screens), bezel gaps, distance, and yaw angles passively from your clicks. No manual setup required.
          </div>
        </div>
        <div class="row-gap">
          <span class="badge ${autoRig ? 'ok' : 'warn'}">${autoRig ? (meta.inferred ? 'Auto-learned' : 'Auto-detecting') : 'Manual override'}</span>
          ${meta.swapped ? '<span class="badge ok">Swap detected</span>' : ''}
          <button class="btn btn-sm" data-rig-preset="auto" type="button">Reset to auto</button>
        </div>
      </div>

      <div class="rig-canvas-wrap">
        <canvas id="rig-canvas"></canvas>
      </div>

      <div class="row-gap">
        ${displays.map((d) => `
          <span class="badge">${esc(d.connector)}: ${clicksByDisp[d.connector] || 0} clicks (${Math.round(d.cx_mm)}mm, ${d.yaw_deg} deg)</span>
        `).join('')}
      </div>

      <details style="border-top:1px solid var(--or-border-soft);padding-top:10px;">
        <summary class="eyebrow" style="cursor:pointer;user-select:none;">Manual geometry override (optional)</summary>
        <div style="display:flex;flex-direction:column;gap:12px;margin-top:12px;">
          <div class="row-between">
            <div class="seg-group">
              ${displays.map((d, i) => `
                <button class="seg-btn ${i === state.selectedRigIdx ? 'active' : ''}" data-rig-sel="${i}" type="button">
                  ${esc(d.connector)}
                </button>
              `).join('')}
            </div>
            <div class="row-gap">
              <button class="btn btn-sm" data-rig-preset="flat" type="button">Flat</button>
              <button class="btn btn-sm" data-rig-preset="curved" type="button">Curved arc</button>
              <button class="btn btn-sm" data-rig-preset="swap" type="button" ${displays.length < 2 ? 'disabled' : ''}>Swap left and right</button>
            </div>
          </div>
          ${active ? `
            <div class="rig-num-grid">
              <div class="rig-num-field"><label>Center X (mm)</label><input type="number" step="10" data-rig-field="cx_mm" value="${active.cx_mm}"></div>
              <div class="rig-num-field"><label>Center Y (mm)</label><input type="number" step="10" data-rig-field="cy_mm" value="${active.cy_mm}"></div>
              <div class="rig-num-field"><label>Distance Z (mm)</label><input type="number" step="10" min="200" data-rig-field="cz_mm" value="${active.cz_mm}"></div>
              <div class="rig-num-field"><label>Yaw angle (deg)</label><input type="number" step="1" min="-75" max="75" data-rig-field="yaw_deg" value="${active.yaw_deg}"></div>
              <div class="rig-num-field"><label>Pitch tilt (deg)</label><input type="number" step="1" min="-60" max="60" data-rig-field="pitch_deg" value="${active.pitch_deg}"></div>
              <div class="rig-num-field"><label>Roll (deg)</label><input type="number" step="1" min="-90" max="90" data-rig-field="roll_deg" value="${active.roll_deg}"></div>
              <div class="rig-num-field"><label>Width (mm)</label><input type="number" step="5" min="80" data-rig-field="width_mm" value="${active.width_mm}"></div>
              <div class="rig-num-field"><label>Height (mm)</label><input type="number" step="5" min="50" data-rig-field="height_mm" value="${active.height_mm}"></div>
              <div class="rig-num-field" style="justify-content:flex-end;">
                <button id="rig-save-btn" class="btn btn-primary btn-sm" type="button">Apply</button>
              </div>
            </div>
          ` : ''}
        </div>
      </details>
    </div>
  `;
}

function wireDisplaysRigEvents(root) {
  root.querySelectorAll('[data-rig-sel]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.selectedRigIdx = Number(btn.dataset.rigSel);
      renderSettings(root);
    });
  });

  root.querySelectorAll('[data-rig-preset]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        clearError();
        state.rig = await api('/v1/displays/rig/preset', {
          method: 'POST',
          body: JSON.stringify({ preset: btn.dataset.rigPreset }),
        });
        renderSettings(root);
      } catch (err) { showError('Could not apply preset', err.message); }
    });
  });

  root.querySelectorAll('[data-rig-field]').forEach((inp) => {
    inp.addEventListener('input', () => {
      const d = state.rig && state.rig.displays[state.selectedRigIdx];
      if (!d) return;
      const v = parseFloat(inp.value);
      if (Number.isFinite(v)) {
        d[inp.dataset.rigField] = v;
        drawRigCanvas();
      }
    });
  });

  const saveBtn = document.getElementById('rig-save-btn');
  if (saveBtn) {
    saveBtn.addEventListener('click', async () => {
      try {
        clearError();
        state.rig = await api('/v1/displays/rig', {
          method: 'POST',
          body: JSON.stringify(state.rig),
        });
        saveBtn.textContent = 'Applied';
        setTimeout(() => { saveBtn.textContent = 'Apply 3D Rig'; }, 1200);
        drawRigCanvas();
      } catch (err) { showError('Could not save 3D rig', err.message); }
    });
  }
}

function drawRigCanvas() {
  const canvas = document.getElementById('rig-canvas');
  if (!canvas || !state.rig) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * dpr); canvas.height = Math.floor(rect.height * dpr);
  const ctx = canvas.getContext('2d'); ctx.scale(dpr, dpr);

  const cs = getComputedStyle(document.documentElement);
  const border = cs.getPropertyValue('--or-border').trim();
  const borderSoft = cs.getPropertyValue('--or-border-soft').trim();
  const accent = cs.getPropertyValue('--or-accent').trim();
  const muted = cs.getPropertyValue('--or-text-muted').trim();
  const text = cs.getPropertyValue('--or-text').trim();

  ctx.clearRect(0, 0, rect.width, rect.height);

  // Top-down XZ projection: user eye/camera at bottom-center (0, 0), +Z goes UP on canvas, +X goes RIGHT
  const displays = state.rig.displays || [];
  let maxExtentX = 650, maxZ = 850;
  for (const d of displays) {
    maxExtentX = Math.max(maxExtentX, Math.abs(d.cx_mm) + d.width_mm * 0.65);
    maxZ = Math.max(maxZ, d.cz_mm + 200);
  }
  const scale = Math.min((rect.width * 0.44) / maxExtentX, (rect.height - 50) / maxZ);
  const toCanvas = (x_mm, z_mm) => [rect.width / 2 + x_mm * scale, rect.height - 26 - z_mm * scale];

  // Sightlines + eye origin
  const [ex, ey] = toCanvas(0, 0);
  ctx.strokeStyle = borderSoft;
  ctx.setLineDash([4, 4]);
  ctx.beginPath(); ctx.moveTo(ex, ey); ctx.lineTo(ex, 12); ctx.stroke();
  ctx.setLineDash([]);

  ctx.fillStyle = text;
  ctx.beginPath(); ctx.arc(ex, ey, 5, 0, Math.PI * 2); ctx.fill();
  ctx.font = '600 10px "MesloLGS Nerd Font Mono", monospace';
  ctx.fillStyle = muted; ctx.textAlign = 'center';
  ctx.fillText('EYES / CAM (0,0)', ex, ey + 16);

  displays.forEach((d, idx) => {
    const yawRad = (d.yaw_deg * Math.PI) / 180;
    const ux = Math.cos(yawRad);
    const uz = -Math.sin(yawRad);
    const half = d.width_mm * 0.5;
    const [x1, y1] = toCanvas(d.cx_mm - half * ux, d.cz_mm - half * uz);
    const [x2, y2] = toCanvas(d.cx_mm + half * ux, d.cz_mm + half * uz);
    const [cx, cy] = toCanvas(d.cx_mm, d.cz_mm);

    const isSel = idx === state.selectedRigIdx;
    // Ray from eye to monitor center
    ctx.strokeStyle = borderSoft;
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(ex, ey); ctx.lineTo(cx, cy); ctx.stroke();

    // Physical monitor slab
    ctx.strokeStyle = isSel ? accent : border;
    ctx.lineWidth = isSel ? 5 : 3.5;
    ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();

    ctx.fillStyle = isSel ? text : muted;
    ctx.textAlign = 'center';
    ctx.fillText(`${d.connector} (${d.yaw_deg} deg)`, cx, cy - 12);
  });
}



async function loadLlmOptions(presetId, { force = false } = {}) {
  if (!presetId) return;
  state.llmOptionsLoading = true;
  if (state.view === 'settings' && state.settingsTab === 'llm') renderView();
  try {
    state.llmOptions = await api(
      `/v1/llm/options?id=${encodeURIComponent(presetId)}${force ? '&force=1' : ''}`
    );
  } catch (err) {
    state.llmOptions = { id: presetId, models: [], efforts: [], error: err.message };
  } finally {
    state.llmOptionsLoading = false;
    if (state.view === 'settings' && state.settingsTab === 'llm') renderView();
  }
}

function renderLlmSettingsPane(specs) {
  const llm = state.llmProviders || { active_id: 'auto', active_model: '', active_effort: 'low', providers: [] };
  const providers = llm.providers || [];
  const opts = (state.llmOptions && state.llmOptions.id === llm.active_id) ? state.llmOptions : null;
  const models = (opts && opts.models) || [];
  const efforts = (opts && opts.efforts && opts.efforts.length)
    ? opts.efforts
    : [
        { value: 'low', name: 'Low' },
        { value: 'medium', name: 'Medium' },
        { value: 'high', name: 'High' },
      ];
  const curModel = llm.active_model || (opts && opts.current_model) || '';
  const curEffort = llm.active_effort || (opts && opts.current_effort) || 'low';

  let modelControl = '';
  if (state.llmOptionsLoading) {
    modelControl = '<span class="telemetry">Querying agent models...</span>';
  } else if (models.length > 0 && models.length <= 40) {
    modelControl = `
      <select id="llm-model-select" style="min-width:240px;">
        <option value="">Agent default${opts && opts.current_model ? ` (${esc(opts.current_model)})` : ''}</option>
        ${models.map((m) => `<option value="${esc(m.value)}" ${m.value === curModel ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}
      </select>
    `;
  } else {
    modelControl = `
      <input id="llm-model-select" list="llm-model-datalist" type="text" placeholder="Search ${models.length || ''} models..." value="${esc(curModel)}" style="min-width:280px;">
      <datalist id="llm-model-datalist">
        ${models.map((m) => `<option value="${esc(m.value)}">${esc(m.name)}</option>`).join('')}
      </datalist>
    `;
  }

  return `
    <div class="settings-card" style="gap:14px;">
      <div class="row-between">
        <div>
          <span class="eyebrow">AI Assistant & ACP Agents</span>
          <div class="telemetry">Select your agent, pin the exact model you want, and cap reasoning effort so voice commands stay fast and cheap.</div>
        </div>
        <button class="btn btn-primary btn-sm" data-llm-select="auto" type="button">Auto-detect best</button>
      </div>

      <div class="provider-grid">
        ${providers.map((p) => {
          const isSel = p.id === llm.active_id;
          return `
            <button class="provider-card ${isSel ? 'selected' : ''}" data-llm-select="${esc(p.id)}" type="button">
              <div class="provider-card-head">
                <strong>${esc(p.name)}</strong>
                <span class="badge ${p.ready ? 'ok' : ''}">${p.ready ? 'Ready' : 'Setup'}</span>
              </div>
              <small>${esc(p.description)}</small>
              <span class="telemetry">${esc(p.kind)}${isSel ? ' / ACTIVE' : ''}</span>
            </button>
          `;
        }).join('')}
      </div>

      <div style="border-top:1px solid var(--or-border-soft);padding-top:12px;display:flex;flex-direction:column;gap:8px;">
        <div class="field-row" style="padding:6px 0;">
          <div class="field-label">
            <strong>Model (${models.length ? `${models.length} available` : 'custom'})</strong>
            <small>${opts && opts.error ? esc(opts.error) : 'Pin a specific model so Keyless never burns an expensive default.'}</small>
          </div>
          <div class="row-gap">
            ${modelControl}
            <button id="llm-refresh-models" class="btn btn-sm" type="button" ${state.llmOptionsLoading ? 'disabled' : ''}>Refresh</button>
          </div>
        </div>
        <div class="field-row" style="padding:6px 0;">
          <div class="field-label">
            <strong>Reasoning effort</strong>
            <small>Controls thinking depth for ACP agents (Low is recommended for fast voice routing).</small>
          </div>
          <div class="seg-group">
            ${efforts.map((ef) => `
              <button class="seg-btn ${ef.value === curEffort ? 'active' : ''}" data-llm-effort="${esc(ef.value)}" type="button">
                ${esc(ef.name)}
              </button>
            `).join('')}
          </div>
        </div>
      </div>
    </div>
  `;
}

function renderAdvancedSettingsPane(specs) {
  const adv = specs.filter((s) => s.group === 'Advanced');
  const buckets = [
    {
      title: 'Camera & Exposure',
      keys: new Set(['frame_width', 'frame_height', 'fps', 'cam1_exposure', 'cam1_gain', 'cam2_exposure', 'cam2_gain', 'use_gpu']),
    },
    {
      title: 'Voice, Audio & Pop Trigger',
      keys: new Set(['transcript_overlay', 'pop_peak_floor', 'pop_min_rms', 'vad_aggressiveness', 'silence_ms']),
    },
  ];
  const assigned = new Set();
  buckets.forEach((b) => b.keys.forEach((k) => assigned.add(k)));

  const groups = [
    ...buckets.map((b) => ({ title: b.title, items: adv.filter((s) => b.keys.has(s.key)) })),
    { title: 'Runtime, Vision & Input', items: adv.filter((s) => !assigned.has(s.key)) },
  ].filter((g) => g.items.length > 0);

  return groups.map((g, idx) => `
    <details class="adv-disclosure" ${idx === 0 ? 'open' : ''}>
      <summary>
        <span class="eyebrow">${esc(g.title)}</span>
        <span class="telemetry">${g.items.length} setting(s)</span>
      </summary>
      <div style="margin-top:10px;">
        ${g.items.map((s) => renderSpecControl(s, state.config[s.key])).join('')}
      </div>
    </details>
  `).join('');
}

function microphoneControl(spec, currentVal) {
  const data = state.audioDevices;
  const sel = currentVal !== undefined ? currentVal : spec.default;
  if (!data) return '<span class="telemetry">Detecting microphones&hellip;</span>';
  if (data.error) return `<small class="error-text">${esc(data.error)}</small>`;
  if (!data.devices.length) return '<small class="error-text">No microphones found on this host.</small>';
  const nullOpt = `<option value="" ${sel === null || sel === undefined ? 'selected' : ''}>System default</option>`;
  const known = sel !== null && sel !== undefined && data.devices.some((d) => String(d.id) === String(sel));
  const customOpt = sel !== null && sel !== undefined && !known
    ? `<option value="${esc(sel)}" selected>${esc(sel)} (not detected)</option>` : '';
  const opts = data.devices.map((d) =>
    `<option value="${esc(d.id)}" ${String(d.id) === String(sel) ? 'selected' : ''}>${esc(d.name)}${d.default ? ' (system default)' : ''}</option>`
  ).join('');
  return `<select data-setting-key="${esc(spec.key)}" data-setting-type="auto" style="min-width:220px;">${nullOpt}${customOpt}${opts}</select>`;
}

function cameraControl(spec, currentVal) {
  const data = state.cameraDevices;
  const sel = String(currentVal !== undefined ? currentVal : spec.default);
  if (!data) return '<span class="telemetry">Detecting cameras&hellip;</span>';
  if (data.error) return `<small class="error-text">${esc(data.error)}</small>`;
  if (!data.devices.length) return '<small class="error-text">No cameras found on this host.</small>';
  const options = data.devices.map((d) =>
    `<option value="${esc(d.id)}" ${d.id === sel ? 'selected' : ''}>${esc(d.name)}</option>`
  ).join('');
  const known = data.devices.some((d) => d.id === sel);
  return `<select data-setting-key="${esc(spec.key)}" data-setting-type="str" style="min-width:220px;">${known ? options : `<option value="${esc(sel)}" selected>${esc(sel)} (not detected)</option>` + options}</select>`;
}

function renderSpecControl(spec, currentVal) {
  const val = currentVal !== undefined ? currentVal : spec.default;
  const badge = spec.apply === 'restart' ? ' <span class="badge">restart</span>' : '';
  let inputHtml = '';
  if (spec.control === 'toggle' || spec.value_type === 'bool') {
    inputHtml = `<input type="checkbox" data-setting-key="${esc(spec.key)}" data-setting-type="bool" ${val ? 'checked' : ''}>`;
  } else if (spec.control === 'microphone') {
    inputHtml = microphoneControl(spec, val);
  } else if (spec.control === 'camera') {
    inputHtml = cameraControl(spec, val);
  } else if (spec.options && spec.options.length) {
    inputHtml = `<select data-setting-key="${esc(spec.key)}" data-setting-type="str">${spec.options.map((opt) => `<option value="${esc(opt)}" ${opt === val ? 'selected' : ''}>${esc(opt)}</option>`).join('')}</select>`;
  } else if (spec.value_type === 'int' || spec.value_type === 'float') {
    inputHtml = `<input type="number" data-setting-key="${esc(spec.key)}" data-setting-type="${esc(spec.value_type)}" value="${esc(val)}" ${spec.minimum != null ? `min="${spec.minimum}"` : ''} ${spec.maximum != null ? `max="${spec.maximum}"` : ''} ${spec.value_type === 'float' ? 'step="0.05"' : ''} style="width:96px;">`;
  } else {
    inputHtml = `<input type="text" data-setting-key="${esc(spec.key)}" data-setting-type="str" value="${esc(val ?? '')}" style="width:220px;">`;
  }
  return `
    <div class="field-row">
      <div class="field-label"><strong>${esc(spec.label)}${badge}</strong><small>${esc(spec.help || '')}</small></div>
      ${inputHtml}
    </div>
  `;
}

// ---- SHARED ACTIONS & SSE STREAMS --------------------------------------

async function toggleListening() {
  try {
    clearError();
    const action = state.status.state === 'listening' ? 'pause' : 'start';
    playSound(action === 'start' ? 'start' : 'stop');
    await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action }) });
    await refreshCore();
    renderView();
  } catch (err) { showError('Engine control failed', err.message); }
}

async function toggleRecording() {
  try {
    clearError();
    if (state.gaze && state.gaze.recording) {
      state.gaze = await api('/v1/sessions/record/stop', { method: 'POST', body: '{}' });
      await loadSessionsList();
    } else {
      state.gaze = await api('/v1/sessions/record/start', { method: 'POST', body: JSON.stringify({ save_screenshots: true, use_ocr: true }) });
    }
    updateChrome();
    renderView();
  } catch (err) {
    const p = err.payload || {};
    showError(p.needs_input_permission ? 'Global click capture is locked' : 'Recording failed', err.message, {
      command: state.host === 'macos' ? '' : (p.manual_command || ''), showGrant: Boolean(p.needs_input_permission),
    });
  }
}

const PERMISSION_LABELS = {
  camera: 'Camera', microphone: 'Microphone', input_monitoring: 'Input Monitoring',
  accessibility: 'Accessibility', screen_capture: 'Screen Recording',
};

const PERMISSION_INFO = {
  camera: ['Camera', 'Sees where you look. On only while Eyes is on.'],
  input_monitoring: ['Input Monitoring', 'Learns from your natural clicks.'],
  accessibility: ['Accessibility', 'Lets Keyless click and type for you.'],
  screen_capture: ['Screen Recording', 'Finds buttons and links on screen.'],
};

function renderSetupCard(allSteps, host) {
  // Accessibility already covers input events on macOS; Input Monitoring is never requested.
  const steps = host === 'macos' ? allSteps.filter((s) => s.id !== 'input_monitoring') : allSteps;
  const card = document.getElementById('setup-card');
  const missing = steps.filter((s) => s.state !== 'granted');
  const restart = steps.some((s) => s.needs_restart);
  if (!missing.length && !restart) { card.hidden = true; return; }
  const done = steps.length - missing.length;
  const firstOpen = restart ? null : missing[0] && missing[0].id;
  const rows = steps.map((s) => {
    const [name, why] = PERMISSION_INFO[s.id] || [s.id, ''];
    const ok = s.state === 'granted';
    const action = ok ? `<span class="setup-ok">${s.needs_restart ? 'Allowed, needs restart' : 'Allowed'}</span>`
      : `<button class="setup-allow${s.id === firstOpen ? ' is-primary' : ''}" type="button" data-step="${esc(s.id)}">${s.state === 'denied' ? 'Open Settings' : 'Allow'}</button>`;
    return `<li class="setup-row${ok ? ' is-done' : ''}">
      <span class="setup-mark" aria-hidden="true"></span>
      <span class="setup-text"><strong>${esc(name)}</strong><small>${esc(why)}</small></span>${action}</li>`;
  }).join('');
  card.innerHTML = `<header class="setup-head"><div><strong>Finish setup</strong><small>${done} of ${steps.length} allowed</small></div>
    <button class="error-close" type="button" id="setup-dismiss" aria-label="Dismiss">&times;</button></header>
    <div class="setup-bar"><span style="width:${Math.round(100 * done / steps.length)}%"></span></div>
    <ul class="setup-list">${rows}</ul>
    ${restart ? '<button class="setup-restart is-primary" type="button" id="setup-restart">Restart Keyless to apply</button>' : ''}`;
  card.hidden = false;
  card.querySelector('#setup-dismiss').addEventListener('click', () => { card.hidden = true; clearInterval(state.setupPoll); });
  const rb = card.querySelector('#setup-restart');
  if (rb) rb.addEventListener('click', restartKeyless);
  card.querySelectorAll('.setup-allow').forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try { await api('/v1/permissions/setup/request', { method: 'POST', body: { id: btn.dataset.step } }); } catch (_err) { /* shown by refresh */ }
    btn.disabled = false;
    refreshSetupCard();
  }));
}

async function restartKeyless() {
  const btn = document.getElementById('setup-restart');
  if (btn) { btn.disabled = true; btn.textContent = 'Restarting...'; }
  try { await api('/v1/app/restart', { method: 'POST', body: {} }); } catch (_err) { /* connection drops as it restarts */ }
  for (let i = 0; i < 40; i++) {
    await new Promise((res) => setTimeout(res, 500));
    try { await api('/v1/status'); await api('/v1/start', { method: 'POST', body: {} }).catch(() => {}); location.reload(); return; } catch (_err) { /* still down */ }
  }
}

async function refreshSetupCard() {
  try {
    const res = await api('/v1/permissions/setup');
    renderSetupCard(res.steps || [], res.host);
    if (document.getElementById('setup-card').hidden) clearInterval(state.setupPoll);
  } catch (_err) { /* self-test is advisory */ }
}

function runStartupSelfTest() {
  refreshSetupCard();
  clearInterval(state.setupPoll);
  state.setupPoll = setInterval(refreshSetupCard, 3000);
}

async function requestInputPermission() {
  try {
    const res = await api('/v1/permissions/input', { method: 'POST', body: '{}' });
    if (res.ok) { clearError(); await refreshCore(); renderView(); }
    else if (state.host === 'macos') { showError('Allow Keyless in System Settings', res.message || 'Input Monitoring is needed.'); }
    else { showError('Could not grant input access', res.message || 'Authorization failed', { command: res.manual_command || '', showGrant: true }); }
  } catch (err) { showError('Permission request failed', err.message); }
}

function connectStreams() {
  try {
    const evSrc = new EventSource('/v1/events');
    evSrc.addEventListener('state', async () => {
      await refreshCore();
      if (state.view === 'home') renderView();
    });
  } catch {}

  try {
    const gazeSrc = new EventSource('/v1/gaze/stream');
    gazeSrc.addEventListener('gaze', (evt) => {
      try {
        const delta = JSON.parse(evt.data);
        if (!state.gaze) state.gaze = delta;
        else {
          const prevPts = (state.gaze.stats && state.gaze.stats.sample_points) || [];
          state.gaze = { ...state.gaze, ...delta };
          if (delta.stats) {
            state.gaze.stats = { ...delta.stats, sample_points: delta.sample_points || prevPts };
          }
        }
        if (delta.rig) {
          state.rig = delta.rig;
          const chips = document.getElementById('gaze-rig-chips');
          if (chips && state.rig.displays) {
            chips.innerHTML = state.rig.displays.map((d) =>
              `<span class="telemetry">${esc(d.connector)} ${d.yaw_deg >= 0 ? '+' : ''}${Number(d.yaw_deg || 0).toFixed(1)} deg</span>`
            ).join(' &nbsp;|&nbsp; ');
          }
          const rStat = document.getElementById('gaze-rig-status');
          if (rStat) {
            const isAuto = state.rig.auto_rig !== false;
            rStat.textContent = isAuto ? (state.rig.rig_meta && state.rig.rig_meta.inferred ? 'Auto' : 'Learning') : 'Manual';
          }
        }
        const pred = state.gaze.prediction;
        if (state.gaze.running && pred && pred.face_detected && pred.kinematics !== 'blink_hold' && pred.kinematics !== 'recovery') {
          state.gazeTrail.push([pred.x, pred.y]);
          if (state.gazeTrail.length > 20) state.gazeTrail.shift();
        }
        updateChrome();
        if (state.view === 'home') updateHomeScreen();
        if (state.view === 'gaze') {
          drawAttitudeDial();
          const st = state.gaze.stats || {};
          const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
          setTxt('gaze-coords', pred && pred.face_detected ? `X ${String(Math.round(pred.x)).padStart(4, '0')}  Y ${String(Math.round(pred.y)).padStart(4, '0')}` : 'X ----  Y ----');
          setTxt('gaze-fps', st.measured_fps ? String(st.measured_fps) : '--');
          setTxt('gaze-frame-counts', `${st.frames_read || 0} frames / ${st.faces_detected || 0} faces`);
          setTxt('gaze-adapt-state', st.using_ridge ? 'Learned' : 'Starting out');
          setTxt('gaze-adapt-count', `${st.samples || 0} clicks learned`);
          setTxt('gaze-overlay-readout', state.gaze.overlay_active ? 'On' : 'Off');
          setTxt('gaze-kin', pred ? moveWord(pred.kinematics) : 'Waiting');
          setTxt('gaze-suppressed', `${st.blinks_suppressed || 0} blinks and ${st.outliers_suppressed || 0} jumps ignored`);
          setTxt('gaze-disp-badge', pred && pred.display ? `${pred.display}${pred.in_gap ? ' (GAP)' : ''}` : '3D RIG');
          setTxt('att-yaw', `Turn ${pred ? `${(pred.yaw * 57.3).toFixed(1)}°` : '--'}`);
          setTxt('att-pitch', `Tilt ${pred ? `${(pred.pitch * 57.3).toFixed(1)}°` : '--'}`);
          setTxt('att-roll', `Lean ${pred ? `${(pred.roll * 57.3).toFixed(1)}°` : '--'}`);
          setTxt('att-blink', `Eyes ${pred && pred.blinking ? 'closed' : 'open'}`);
          const led = document.getElementById('gaze-live-led');
          if (led) led.className = 'led ' + (state.gaze.running ? (pred && pred.face_detected ? 'ok' : 'warn') : '');
        }
      } catch {}
    });
  } catch {}
}

function initEvents() {
  document.querySelectorAll('[data-view]').forEach((btn) => {
    btn.addEventListener('click', (e) => { e.preventDefault(); setView(btn.dataset.view); });
  });
  document.getElementById('error-dismiss-btn').addEventListener('click', clearError);
  document.getElementById('error-grant-btn').addEventListener('click', requestInputPermission);
  document.getElementById('error-cmd-copy').addEventListener('click', (e) => {
    copyText(document.getElementById('error-cmd-text').textContent, e.currentTarget);
  });
  document.addEventListener('keydown', (e) => {
    if (state.view !== 'sessions') return;
    if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (e.key === 'a' || e.key === 'A') patchCurrentEvent({ accepted: true });
    else if (e.key === 'r' || e.key === 'R') patchCurrentEvent({ accepted: false });
    else if (e.key === 'Delete') deleteCurrentEvent();
  });
}

(async function boot() {
  initThemeAndSidebar();
  initEvents();
  await refreshCore();
  const start = viewFromHash();
  await setView(start.view, { settingsTab: start.settingsTab });
  window.addEventListener('hashchange', () => {
    const next = viewFromHash();
    if (next.view !== state.view) setView(next.view, { settingsTab: next.settingsTab });
  });
  runStartupSelfTest();
  connectStreams();
  initVoiceHud();
  if (await Onboarding.shouldAutoOpen()) onboarding.open('hello');
})();
