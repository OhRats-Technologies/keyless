import { Viewport3D } from '/assets/viewport3d.js';
import { Onboarding } from '/assets/onboarding.js';
import { initVoiceHud } from '/assets/voice-hud.js';
import { icon } from '/assets/icons.js';
import { liveSource } from '/assets/live.js';

const viewport3d = new Viewport3D();
const onboarding = new Onboarding({ onClose: () => { refreshCore().then(() => renderView()); } });
let rafId = null;

// Keyless Precision Instrument UI - Unified Multi-Display 3D Monocular + Binocular Gaze & Voice

const state = {
  view: 'home',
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
  settingsMode: 'simple',
  deleteState: 'idle',
  settingsNote: '',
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
  // Callers may pass a plain object; fetch would send it as "[object Object]".
  const encoded = opts.body === undefined || typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    ...opts,
    body: encoded,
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

function permissionFix(message) {
  const text = String(message || '');
  if (/camera/i.test(text)) return { id: 'camera', label: 'Allow camera' };
  if (/microphone|audio input/i.test(text)) return { id: 'microphone', label: 'Allow microphone' };
  if (/screen recording|screen capture/i.test(text)) return { id: 'screen_capture', label: 'Allow screen recording' };
  if (/accessibility|input monitoring|not authorized|permission|denied|tcc/i.test(text)) {
    return { id: 'accessibility', label: 'Allow access' };
  }
  return null;
}

function showError(title, message, { command = '', showGrant = false, action = null } = {}) {
  const fix = action || permissionFix(message);
  const body = String(message || '').trim();
  document.getElementById('error-title').textContent = title;
  document.getElementById('error-body').textContent = fix
    ? body
    : body ? `${body.replace(/[.\s]+$/, '')}. Try again.` : 'Try again.';
  const grantBtn = document.getElementById('error-grant-btn');
  grantBtn.hidden = !showGrant || Boolean(fix);
  grantBtn.textContent = state.host === 'macos' ? 'Open System Settings' : 'Grant input access';
  const actions = grantBtn.parentElement;
  actions.querySelectorAll('[data-error-action]').forEach((btn) => btn.remove());
  if (fix) {
    const btn = document.createElement('button');
    btn.className = 'btn btn-primary btn-sm';
    btn.type = 'button';
    btn.dataset.errorAction = fix.id;
    btn.textContent = fix.label;
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api('/v1/permissions/setup/request', { method: 'POST', body: { id: fix.id } });
        clearError();
        await refreshCore();
        renderView();
      } catch (err) {
        btn.disabled = false;
        showError('Could not allow access', err.message);
      }
    });
    actions.prepend(btn);
  }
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

function initResizeRedraw() {
  window.addEventListener('resize', () => {
    if (state.view === 'gaze') drawGazeCanvas();
    if (state.view === 'sessions') drawSessionCanvas();
  });
}

const VOICE_COPY = {
  listening: {
    dot: 'ok', chip: 'Voice on', heading: 'Listening', button: 'Listening. Press to pause.',
    body: () => 'Say “click”, “scroll down” or “undo that”.',
  },
  paused: {
    dot: 'warn', chip: 'Voice paused', heading: 'Paused', button: 'Paused. Press to start listening.',
    body: () => 'Press the big button to start again.',
  },
  error: {
    dot: 'err', chip: 'Needs attention', heading: 'Something went wrong', button: 'Press to start listening.',
    body: (detail) => esc(detail || 'Open Settings, then More settings, for details.'),
  },
  stopped: {
    dot: '', chip: 'Not started', heading: 'Not started', button: 'Press to start listening.',
    body: () => 'Press the big button to start listening.',
  },
};

function voiceCopy() {
  return VOICE_COPY[state.status.state] || VOICE_COPY.stopped;
}

function updateChrome() {
  const copy = voiceCopy();
  document.getElementById('sidebar-dot').className = 'led ' + copy.dot;
  document.getElementById('sidebar-state').textContent = copy.chip;
  document.getElementById('side-status').title = copy.chip;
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
  const h = state.view === 'settings' && state.settingsMode === 'advanced' ? `settings/${state.settingsTab}` : state.view;
  if (location.hash !== '#' + h) history.replaceState(null, '', '#' + h);
}

function viewFromHash() {
  const [view, tab] = location.hash.slice(1).split('/');
  return VIEWS.includes(view) ? { view, settingsTab: tab || null } : { view: 'home', settingsTab: null };
}

async function setView(view, { settingsTab = null } = {}) {
  if (!VIEWS.includes(view)) view = 'home';
  if (view === 'settings' && state.view !== 'settings') {
    state.deleteState = 'idle';
    state.settingsNote = '';
    if (!settingsTab) state.settingsMode = 'simple';
  }
  state.view = view;
  if (settingsTab) { state.settingsTab = settingsTab; state.settingsMode = 'advanced'; }
  syncHash();

  document.querySelectorAll('.side-link').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === view);
    if (btn.dataset.view === view) btn.setAttribute('aria-current', 'page'); else btn.removeAttribute('aria-current');
  });

  if (view === 'sessions') {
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

function eyesGlyph(on, seen) {
  if (!on) return { name: 'eyeOff', cls: '', label: 'Eyes off' };
  if (!seen) return { name: 'faceMissing', cls: 'warn', label: 'Face not in view' };
  return null;
}

function updateHomeScreen() {
  const g = state.gaze || {};
  const pred = g.prediction;
  const ring = document.getElementById('home-ring');
  const glyph = document.getElementById('home-glyph');
  if (!ring || !glyph) return;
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
  const gl = eyesGlyph(on, seen);
  const key = gl ? gl.name : '';
  if (glyph.dataset.key !== key) {
    glyph.dataset.key = key;
    glyph.className = 'screen-glyph ' + (gl ? gl.cls : '');
    glyph.innerHTML = gl ? icon(gl.name) : '';
    glyph.title = gl ? gl.label : '';
  }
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
  const copy = voiceCopy();
  const g = state.gaze || {};
  const pred = g.prediction || null;
  const listening = st === 'listening';
  const eyesOn = Boolean(g.running);
  const seen = eyesOn && pred && pred.face_detected;
  const gl = eyesGlyph(eyesOn, seen);

  root.innerHTML = `
    <div class="home-grid">
      <section class="chassis" aria-label="Voice">
        ${screws()}
        <div class="ring-wrap">${ledRing(listening ? 12 : 0, listening ? 5 : 0)}
          <button id="home-primary" class="big-btn ${listening ? 'on' : 'off'}" type="button" aria-label="${copy.button}" title="${copy.button}">${micSvg(listening ? '#fff' : '#1f2421', !listening)}</button>
        </div>
        ${st === 'error' ? `<p class="home-error" role="alert">${icon('alert')}<span>${copy.body(state.status.detail)}</span></p>` : ''}
        <label class="sw eyes-sw" title="Eyes">
          ${icon('eye', 'sw-ic')}
          <input id="home-eyes" type="checkbox" role="switch" aria-label="Eyes" ${eyesOn ? 'checked' : ''}><span class="trk"></span>
        </label>
      </section>
      <section class="oled home-screen" aria-label="Where you are looking">
        <svg id="home-screen" viewBox="0 0 380 230" width="100%" role="img" aria-label="Your screen. A green ring marks where you are looking.">
          <rect x="8" y="8" width="364" height="214" rx="10" fill="#0e1312" stroke="#2c3a36"/>
          <rect x="8" y="8" width="364" height="26" rx="10" fill="#1b2623"/>
          <rect x="24" y="56" width="300" height="8" rx="4" fill="#26322f"/><rect x="24" y="74" width="250" height="8" rx="4" fill="#26322f"/><rect x="24" y="92" width="280" height="8" rx="4" fill="#26322f"/>
          <rect x="24" y="150" width="90" height="38" rx="9" fill="#1e2a27"/><rect x="128" y="150" width="110" height="38" rx="9" fill="#1e2a27"/><rect x="252" y="150" width="100" height="38" rx="9" fill="#1e2a27"/>
          <g id="home-ring" ${seen ? '' : 'hidden'}>
            <circle id="home-ring-a" cx="190" cy="115" r="22" fill="none" stroke="#6fe0a8" stroke-width="3"/>
            <circle id="home-ring-b" cx="190" cy="115" r="30" fill="none" stroke="#6fe0a8" stroke-width="1.5" opacity=".4"/>
          </g>
        </svg>
        <div id="home-glyph" class="screen-glyph ${gl ? gl.cls : ''}" data-key="${gl ? gl.name : ''}" title="${gl ? gl.label : ''}">${gl ? icon(gl.name) : ''}</div>
        <button id="home-open-eyes" class="icon-key" type="button" aria-label="Open Eyes" title="Open Eyes">${icon('expand')}</button>
      </section>
    </div>
    `;
  document.getElementById('home-primary').addEventListener('click', toggleListening);
  document.getElementById('home-eyes').addEventListener('change', toggleEyes);
  document.getElementById('home-open-eyes').addEventListener('click', () => setView('gaze'));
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
    if (state.view !== 'gaze') {
      rafId = null;
      return;
    }
    rafId = requestAnimationFrame(tick);
    if (document.hidden) return;
    if (state.viewportMode === '2d') {
      drawGazeCanvas();
    } else {
      const canvas = document.getElementById('gaze-canvas');
      if (canvas) {
        viewport3d.render(canvas, state.gaze, state.rig, state.gazeTrail, getCanvasPalette());
      }
    }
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
  const rigDisplays = (state.rig && state.rig.displays) || [];
  const multi = monitors.length > 1;
  const iconBtn = (attrs, name, label, extra = '') => `<button class="icon-key ${extra}" type="button" ${attrs} aria-label="${label}" title="${label}">${icon(name)}</button>`;
  const segIcon = (attr, val, active, name, label, disabled = false) =>
    `<button class="seg-btn seg-icon ${active ? 'active' : ''}" ${attr}="${val}" type="button" aria-label="${label}" title="${label}" aria-pressed="${active}" ${disabled ? 'disabled' : ''}>${icon(name)}</button>`;
  const headTitle = () => pred ? `Turn ${(pred.yaw * 57.3).toFixed(0)}°, tilt ${(pred.pitch * 57.3).toFixed(0)}°, lean ${(pred.roll * 57.3).toFixed(0)}°` : 'Head position';

  root.innerHTML = `
    <div class="deck deck-gaze">
      <div class="deck-main">
        <div class="viewport-bar">
          <div class="row-gap">
            <span class="led ${running ? (pred && pred.face_detected ? 'ok' : 'warn') : ''}" id="gaze-live-led" title="${running ? (pred && pred.face_detected ? 'Face in view' : 'Face not in view') : 'Eyes off'}"></span>
            <div class="seg-group">
              ${segIcon('data-vp-mode', '3d', state.viewportMode === '3d', 'cube', 'Room view')}
              ${segIcon('data-vp-mode', 'top', state.viewportMode === 'top', 'topDown', 'From above')}
              ${segIcon('data-vp-mode', '2d', state.viewportMode === '2d', 'flat', 'Flat')}
            </div>
          </div>
          <button id="gaze-toggle-btn" class="icon-key power ${running ? 'lit' : ''}" type="button" role="switch" aria-checked="${running}" aria-label="Eyes" title="${running ? 'Turn off Eyes' : 'Turn on Eyes'}">${icon(running ? 'eye' : 'eyeOff')}</button>
        </div>

        <div class="viewport-stage">
          <div class="viewport-canvas-wrap">
            <canvas id="gaze-canvas"></canvas>
          </div>
        </div>

        <div class="telemetry-strip">
          <div class="telemetry-cell" title="Camera frames per second">
            ${icon('gauge')}<span class="big-readout" id="gaze-fps">${stats.measured_fps ? `${stats.measured_fps}` : '--'}</span>
          </div>
          <div class="telemetry-cell" title="Clicks learned">
            ${icon('click')}<span class="big-readout" id="gaze-adapt-count">${samples}</span>
            <div class="seg-meter">${pips}</div>
          </div>
        </div>
      </div>

      <aside class="deck-rail">
        <section class="panel-section rail-row">
          ${hasStereo ? `<div class="seg-group">
            ${segIcon('data-cam-mode', 'auto', state.cameraMode === 'auto', 'auto', 'Auto', running)}
            ${segIcon('data-cam-mode', 'mono', state.cameraMode === 'mono', 'camera', 'One camera', running)}
            ${segIcon('data-cam-mode', 'stereo', state.cameraMode === 'stereo', 'cameras', 'Two cameras', running)}
          </div>` : `<span class="rail-ic" title="${cams.length ? esc(cams[0].name) : 'No webcam'}">${icon('camera')}</span>`}
          <button id="gaze-overlay-btn" class="icon-key ${overlayOn ? 'lit' : ''}" type="button" role="switch" aria-checked="${overlayOn}" aria-label="Ring on screen" title="Ring on screen" ${!running ? 'disabled' : ''}>${icon('ring')}</button>
        </section>

        ${multi ? `<section class="panel-section">
          <select id="gaze-screen-select" aria-label="Screens to track">
            <option value="all" ${screenValue === 'all' ? 'selected' : ''}>All screens (${monitors.length})</option>
            ${monitors.map((m) => `<option value="${esc(m.connector)}" ${screenValue === m.connector ? 'selected' : ''}>${esc(m.connector)}</option>`).join('')}
          </select>
          <div class="row-gap">
            ${iconBtn('data-rig-preset="flat"', 'flat', 'Flat layout')}
            ${iconBtn('data-rig-preset="curved"', 'curved', 'Curved layout')}
            ${iconBtn('data-rig-preset="swap"', 'swap', 'Swap left and right')}
            ${iconBtn('data-rig-preset="auto"', 'reset', 'Learn layout automatically')}
          </div>
          ${rigDisplays.length ? (() => {
            if (state.selectedRigIdx >= rigDisplays.length) state.selectedRigIdx = 0;
            const ad = rigDisplays[state.selectedRigIdx];
            return `<details class="rig-tune">
              <summary aria-label="Adjust layout by hand" title="Adjust layout by hand">${icon('tune')}</summary>
              <div class="seg-group">
                ${rigDisplays.map((d, i) => `<button class="seg-btn ${i === state.selectedRigIdx ? 'active' : ''}" data-rig-sel="${i}" type="button">${esc(d.connector)}</button>`).join('')}
              </div>
              <div class="rig-num-grid">
                <div class="rig-num-field"><label>Sideways (mm)</label><input type="number" step="10" data-rig-field="cx_mm" value="${ad.cx_mm}"></div>
                <div class="rig-num-field"><label>Distance (mm)</label><input type="number" step="10" min="200" data-rig-field="cz_mm" value="${ad.cz_mm}"></div>
                <div class="rig-num-field"><label>Turn (degrees)</label><input type="number" step="1" min="-75" max="75" data-rig-field="yaw_deg" value="${ad.yaw_deg}"></div>
              </div>
              <button id="rig-save-btn" class="btn btn-sm" type="button">Apply</button>
            </details>`;
          })() : ''}
        </section>` : ''}

        <section class="panel-section rail-center">
          <canvas id="attitude-canvas" class="attitude-dial" width="120" height="120" title="${headTitle()}" role="img" aria-label="${headTitle()}"></canvas>
        </section>

        <section class="panel-section rail-row">
          ${iconBtn(`id="gaze-undo-btn" ${!running || samples === 0 ? 'disabled' : ''}`, 'undo', 'Undo last click')}
          ${iconBtn(`id="gaze-reset-btn" ${!running || samples === 0 ? 'disabled' : ''}`, 'trash', 'Forget all clicks')}
        </section>
      </aside>
    </div>
  `;

  root.querySelectorAll('[data-cam-mode]').forEach((btn) => {
    btn.addEventListener('click', () => { state.cameraMode = btn.dataset.camMode; renderGaze(root); });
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
        state.gaze = await api('/v1/gaze/start', {
          method: 'POST',
          body: JSON.stringify({ camera_mode: state.cameraMode, min_clicks: 5, ridge_alpha: 0.01, adapt_clicks: true }),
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
  document.getElementById('gaze-undo-btn').addEventListener('click', async () => {
    state.gaze = await api('/v1/gaze/undo', { method: 'POST', body: '{}' });
    renderGaze(root);
  });
  document.getElementById('gaze-reset-btn').addEventListener('click', async () => {
    state.gaze = await api('/v1/gaze/reset', { method: 'POST', body: '{}' });
    state.gazeTrail = [];
    renderGaze(root);
  });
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
        <strong>Recall</strong>
        <span class="badge ${r.gate_met ? 'ok' : r.clicks > 0 ? 'warn' : ''}">
          ${r.overall_recall != null ? `${(r.overall_recall * 100).toFixed(1)}% (${r.hits}/${r.clicks})` : 'No data'}
        </span>
      </div>
      <div class="row-gap">
        <button id="sess-sample-btn" class="btn btn-sm" type="button">Create sample</button>
        <button id="sess-export-btn" class="btn btn-sm btn-primary" type="button" ${state.sessions.length ? '' : 'disabled'}>Export</button>
      </div>
    </div>
    <div class="sessions-deck">
      <div class="sessions-col">
        <div class="panel-section" style="padding:12px 14px;">
          <div class="row-between">
            <strong>Sessions</strong>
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
          `).join('') || '<span class="muted" style="padding:12px;">No sessions</span>'}
        </div>
      </div>
      <div class="sessions-col" style="background:var(--or-bg);">
        <div class="viewport-bar">
          <strong>Inspector</strong>
          <span class="telemetry">${activeRow ? `#${activeRow.idx} | ${esc(screen.app || 'unknown')} | ${(screen.candidates || []).length} boxes` : 'No event'}</span>
        </div>
        <div class="viewport-stage">
          <div class="viewport-canvas-wrap"><canvas id="session-canvas" style="cursor:crosshair;"></canvas></div>
        </div>
        <div class="telemetry-strip">
          <div class="telemetry-cell"><span class="telemetry">top1</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics.top1)}</span></div>
          <div class="telemetry-cell"><span class="telemetry">baseline_top1</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics.baseline_top1)}</span></div>
          <div class="telemetry-cell"><span class="telemetry">hit@50px</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics['hit@50px'])}</span></div>
          <div class="telemetry-cell"><span class="telemetry">recall@3</span><span class="telemetry">${fmtMetric(state.sessionDetail && state.sessionDetail.metrics && state.sessionDetail.metrics['candidate_recall@3'])}</span></div>
        </div>
      </div>
      <div class="sessions-col">
        <div class="panel-section" style="padding:12px 14px;">
          <div class="row-between">
            <strong>Events</strong>
            <select id="sess-filter" aria-label="Event filter">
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
          }).join('') || '<span class="muted" style="padding:12px;">No events</span>'}
        </div>
        <div class="panel-section" style="border-top:1px solid var(--or-border-soft);padding:14px;">
          <div class="telemetry">Target: ${esc(inter.target || 'none')}</div>
          <div class="telemetry">Accepted: ${esc(String(inter.accepted))}</div>
          <div class="row-gap">
            <button id="ev-accept-btn" class="btn btn-sm" type="button" ${activeRow ? '' : 'disabled'}>Accept (A)</button>
            <button id="ev-reject-btn" class="btn btn-sm" type="button" ${activeRow ? '' : 'disabled'}>Reject (R)</button>
            <button id="ev-clear-btn" class="btn btn-sm" type="button" ${activeRow ? '' : 'disabled'}>Clear</button>
            <button id="ev-del-btn" class="btn btn-sm btn-danger" type="button" ${activeRow ? '' : 'disabled'}>Delete</button>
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

let commandsCache = null;

async function loadCommands() {
  if (!commandsCache) {
    const res = await api('/v1/commands').catch(() => null);
    if (!res) return;
    commandsCache = res.categories || [];
  }
  const body = document.getElementById('commands-body');
  const details = document.getElementById('commands-ref');
  if (!body || !details) return;
  if (!commandsCache.length) { details.hidden = true; return; }
  body.innerHTML = commandsCache.map((cat) => `
    <div>
      <div class="telemetry">${esc(cat.title)}</div>
      ${(cat.commands || []).map((cmd) => `<div class="field-row"><div class="field-label"><strong>${esc(cmd.phrase)}</strong><small>${esc(cmd.description || '')}</small></div></div>`).join('')}
    </div>`).join('');
}

function activityOutcome(item) {
  if (item.success === false) return { name: 'alert', label: 'Failed', color: 'var(--or-negative)' };
  if (String(item.route || '') === 'undo' || /^undo\b/i.test(String(item.transcript || ''))) {
    return { name: 'undo', label: 'Undone', color: 'var(--or-warning)' };
  }
  return { name: 'check', label: 'Done', color: 'var(--or-positive)' };
}

function activityTime(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
}

function activityRow(item) {
  const outcome = activityOutcome(item);
  const heard = String(item.transcript || '').trim() || String(item.result || '').trim();
  const done = String(item.target || item.result || '').trim();
  const detail = done && done !== heard ? `<br><span class="n">${esc(done)}</span>` : '';
  return `<li><span role="img" aria-label="${outcome.label}" title="${outcome.label}" style="display:inline-flex;color:${outcome.color}">${icon(outcome.name)}</span>
        <span class="m" style="flex:1 1 120px;min-width:0">${esc(heard)}${detail}</span>
        <time class="t" datetime="${esc(item.created_at || '')}">${esc(activityTime(item.created_at))}</time></li>`;
}

function renderActivity(root) {
  const items = state.history || [];
  root.innerHTML = `
    <section class="oled" aria-label="Activity">
      <details id="commands-ref">
        <summary style="cursor:pointer;padding:8px 0">Commands</summary>
        <div id="commands-body"></div>
      </details>
      ${items.length
        ? `<ul class="log" aria-label="Recent actions">${items.map(activityRow).join('')}</ul>`
        : '<div class="muted" style="padding:48px 0;text-align:center">No activity yet</div>'}
    </section>
  `;
  loadCommands();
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
  if (state.settingsMode !== 'advanced') { renderSimpleSettings(root); return; }
  renderAdvancedSettings(root);
}

function setRow(label, help, control) {
  return `<div class="field-row"${help ? ` title="${esc(help)}"` : ''}><div class="field-label"><strong>${esc(label)}</strong></div>${control}</div>`;
}
function setSwitch(key, label) {
  const on = Boolean(state.config[key]);
  return `<label class="sw" title="${esc(label)}"><input type="checkbox" role="switch" aria-label="${esc(label)}" data-setting-key="${esc(key)}" data-setting-type="bool" ${on ? 'checked' : ''}><span class="trk"></span></label>`;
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
    <div class="settings-pane" aria-label="Settings">
      <section class="settings-card">
        <h2 class="h-serif">Listening</h2>
        ${setRow('Mode', 'Always listens, or only while you hold a key.',
          `<fieldset class="seg" style="min-width:0"><legend style="position:absolute;left:-9999px">Listening</legend>
            <label><input type="radio" name="listen" value="always" ${always ? 'checked' : ''}><span>Always</span></label>
            <label><input type="radio" name="listen" value="hold" ${always ? '' : 'checked'}><span>While held</span></label></fieldset>`)}
        ${always ? '' : setRow('Key', 'Hold this key while you speak.', pttControl)}
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Sound</h2>
        ${setRow('Click sounds', 'A click when listening starts and stops.', setSwitch('sound_effects', 'Click sounds'))}
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Privacy</h2>
        ${setRow('Save clicks', 'Stores click positions and screen outlines on this computer.', setSwitch('gaze_collect_enabled', 'Save clicks to improve accuracy'))}
        ${setRow('History', 'Removes every action from Activity. This cannot be undone.', state.deleteState === 'confirm'
          ? '<span class="row-gap"><button id="set-del-yes" class="btn btn-danger btn-sm" type="button">Delete</button><button id="set-del-no" class="key" type="button">Cancel</button></span>'
          : '<button id="set-del" class="key" type="button">Delete</button>')}
        ${state.settingsNote ? `<p class="telemetry" style="margin:4px 0 0">${esc(state.settingsNote)}</p>` : ''}
      </section>
    </div>
    <button id="set-more" class="key quiet" type="button">More settings</button>
  `;
  root.querySelectorAll('input[name="listen"]').forEach((el) => el.addEventListener('change', async () => {
    try {
      clearError();
      const res = await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action: 'set_config', arg: { always_on_voice: el.value === 'always' } }) });
      if (res.result && res.result.config) state.config = res.result.config; else state.config.always_on_voice = el.value === 'always';
      renderSettings(root);
    } catch (err) { showError('Could not change listening', err.message); }
  }));
  const delBtn = document.getElementById('set-del');
  if (delBtn) delBtn.addEventListener('click', () => { state.deleteState = 'confirm'; state.settingsNote = ''; renderSettings(root); });
  const delNo = document.getElementById('set-del-no');
  if (delNo) delNo.addEventListener('click', () => { state.deleteState = 'idle'; renderSettings(root); });
  const delYes = document.getElementById('set-del-yes');
  if (delYes) delYes.addEventListener('click', async () => {
    try {
      clearError();
      await api('/v1/history/clear', { method: 'POST', body: '{}' });
      state.history = [];
      state.deleteState = 'deleted';
      state.settingsNote = 'History deleted.';
      renderSettings(root);
    } catch (err) { showError('Could not delete history', err.message); }
  });
  document.getElementById('set-more').addEventListener('click', () => { state.settingsMode = 'advanced'; syncHash(); renderSettings(root); });
  root.querySelectorAll('[data-setting-key]').forEach((el) => el.addEventListener('change', async () => {
    const key = el.dataset.settingKey;
    const val = el.dataset.settingType === 'bool' ? el.checked : el.value;
    try {
      clearError();
      const res = await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action: 'set_config', arg: { [key]: val } }) });
      if (res.result && res.result.config) state.config = res.result.config;
      if (key === 'gaze_cursor_overlay') state.gaze = await api('/v1/gaze/overlay', { method: 'POST', body: JSON.stringify({ enabled: Boolean(val) }) });
    } catch (err) {
      const label = (state.schema || []).find((s) => s.key === key)?.label || 'setting';
      showError(`Could not save ${label}`, err.message);
    }
  }));
}

function renderAdvancedSettings(root) {
  const specs = platformSpecs();
  const q = state.settingsQuery.trim().toLowerCase();
  const sections = ['Hardware', 'Intelligence', 'System'];

  const navHtml = sections.map((sec) => `
    <div class="nav-group">
      <div class="telemetry" style="padding:10px 6px 2px">${esc(sec)}</div>
      ${SETTINGS_TABS.filter((t) => t.section === sec).map((t) => `
        <button class="nav-btn ${!q && state.settingsTab === t.id ? 'active' : ''}" data-set-tab="${esc(t.id)}" type="button">
          <span class="nav-label">${esc(t.label)}</span>
        </button>
      `).join('')}
    </div>
  `).join('');

  let paneHtml = '';
  if (q) {
    const matches = platformSpecs({ includeHidden: true }).filter((s) => `${s.label} ${s.help_text} ${s.key} ${s.group}`.toLowerCase().includes(q));
    paneHtml = `
      <section class="settings-card">
        <h2 class="h-serif">Results</h2>
        ${matches.map((s) => renderSpecControl(s, state.config[s.key])).join('') || '<p class="muted">No matches</p>'}
      </section>
    `;
  } else if (state.settingsTab === 'llm') {
    paneHtml = renderLlmSettingsPane(specs);
  } else if (state.settingsTab === 'advanced') {
    paneHtml = renderAdvancedSettingsPane(specs);
  } else if (state.settingsTab === 'system') {
    const env = (state.gaze && state.gaze.environment) || {};
    const model = state.models || {};
    const granted = Boolean(env.input_group_active);
    paneHtml = `
      <section class="settings-card">
        <h2 class="h-serif">Permissions</h2>
        <div class="field-row" title="${state.host === 'macos' ? 'Lets Keyless click and type for you.' : 'Lets Keyless capture clicks for learning.'}">
          <div class="field-label"><strong>${state.host === 'macos' ? 'Accessibility' : 'Input access'}</strong></div>
          ${granted ? `<span class="setup-ok" title="Allowed" aria-label="Allowed">${icon('check')}</span>` : '<button id="set-grant-input" class="btn btn-sm" type="button">Allow</button>'}
        </div>
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Speech</h2>
        <div class="field-row" title="${esc(model.name || 'Parakeet TDT 0.6B v3')}">
          <div class="field-label"><strong>Speech model</strong></div>
          ${model.ready ? `<span class="setup-ok" title="Ready" aria-label="Ready">${icon('check')}</span>` : '<button id="set-dl-model" class="btn btn-sm" type="button">Download</button>'}
        </div>
      </section>
    `;
  } else {
    const tabMeta = SETTINGS_TABS.find((t) => t.id === state.settingsTab);
    const groupSpecs = specs.filter((s) => tabMeta && s.group === tabMeta.group);
    paneHtml = `
      <section class="settings-card">
        <h2 class="h-serif">${esc(tabMeta ? tabMeta.label : 'Settings')}</h2>
        ${groupSpecs.map((s) => renderSpecControl(s, state.config[s.key])).join('') || '<p class="muted">Nothing here</p>'}
      </section>
    `;
  }

  root.innerHTML = `
    <div class="settings-shell">
      <nav class="settings-nav" aria-label="Settings categories">
        <button id="settings-back-btn" class="key dk" type="button" aria-label="Back to settings" title="Back to settings" style="width:100%">${icon('undo')}</button>
        <input id="settings-search" type="text" placeholder="Search" value="${esc(state.settingsQuery)}" aria-label="Search settings">
        ${navHtml}
      </nav>
      <div class="settings-pane">
        ${paneHtml}
      </div>
    </div>
  `;

  document.getElementById('settings-back-btn').addEventListener('click', () => { state.settingsMode = 'simple'; syncHash(); renderSettings(root); });
  root.querySelectorAll('.adv-disclosure').forEach((el) => {
    const mark = el.querySelector('.adv-mark');
    const sync = () => { if (mark) mark.style.transform = el.open ? 'rotate(90deg)' : ''; };
    el.addEventListener('toggle', sync);
    sync();
  });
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
    modelControl = '<span class="telemetry">Loading</span>';
  } else if (models.length > 0 && models.length <= 40) {
    modelControl = `
      <select id="llm-model-select" aria-label="Model" style="min-width:240px;">
        <option value="">Default${opts && opts.current_model ? ` (${esc(opts.current_model)})` : ''}</option>
        ${models.map((m) => `<option value="${esc(m.value)}" ${m.value === curModel ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}
      </select>
    `;
  } else {
    modelControl = `
      <input id="llm-model-select" list="llm-model-datalist" type="text" aria-label="Model" placeholder="Search models" value="${esc(curModel)}" style="min-width:280px;">
      <datalist id="llm-model-datalist">
        ${models.map((m) => `<option value="${esc(m.value)}">${esc(m.name)}</option>`).join('')}
      </datalist>
    `;
  }

  return `
    <section class="settings-card">
      <h2 class="h-serif">Agent</h2>
      <div class="provider-grid">
        <button class="provider-card ${llm.active_id === 'auto' ? 'selected' : ''}" data-llm-select="auto" type="button">
          <div class="provider-card-head"><strong>Automatic</strong></div>
          <small>Best available provider.</small>
        </button>
        ${providers.map((p) => `
          <button class="provider-card ${p.id === llm.active_id ? 'selected' : ''}" data-llm-select="${esc(p.id)}" type="button">
            <div class="provider-card-head">
              <strong>${esc(p.name)}</strong>
              ${p.ready ? `<span class="setup-ok" title="Ready" aria-label="Ready">${icon('check')}</span>` : ''}
            </div>
            <small>${esc(p.description)}</small>
          </button>
        `).join('')}
      </div>
      <div class="field-row" title="Pin the model used for voice commands.">
        <div class="field-label"><strong>Model</strong></div>
        <div class="row-gap">
          ${modelControl}
          <button id="llm-refresh-models" class="icon-key" type="button" aria-label="Refresh models" title="Refresh models" ${state.llmOptionsLoading ? 'disabled aria-busy="true"' : ''}>${icon('reset')}</button>
        </div>
      </div>
      ${opts && opts.error ? `<p class="telemetry">${esc(opts.error)}</p>` : ''}
      <div class="field-row" title="Deeper reasoning is slower.">
        <div class="field-label"><strong>Reasoning effort</strong></div>
        <div class="seg-group">
          ${efforts.map((ef) => `
            <button class="seg-btn ${ef.value === curEffort ? 'active' : ''}" data-llm-effort="${esc(ef.value)}" type="button" aria-pressed="${ef.value === curEffort}">
              ${esc(ef.name)}
            </button>
          `).join('')}
        </div>
      </div>
    </section>
  `;
}

function renderAdvancedSettingsPane(specs) {
  const adv = specs.filter((s) => s.group === 'Advanced');
  const buckets = [
    {
      title: 'Camera',
      keys: new Set(['frame_width', 'frame_height', 'fps', 'cam1_exposure', 'cam1_gain', 'cam2_exposure', 'cam2_gain', 'use_gpu']),
    },
    {
      title: 'Voice',
      keys: new Set(['transcript_overlay', 'pop_peak_floor', 'pop_min_rms', 'vad_aggressiveness', 'silence_ms']),
    },
  ];
  const assigned = new Set();
  buckets.forEach((b) => b.keys.forEach((k) => assigned.add(k)));

  const groups = [
    ...buckets.map((b) => ({ title: b.title, items: adv.filter((s) => b.keys.has(s.key)) })),
    { title: 'Runtime', items: adv.filter((s) => !assigned.has(s.key)) },
  ].filter((g) => g.items.length > 0);

  return groups.map((g, idx) => `
    <details class="adv-disclosure" ${idx === 0 ? 'open' : ''}>
      <summary><strong>${esc(g.title)}</strong><span class="adv-mark" aria-hidden="true" style="display:inline-flex">${icon('chevron')}</span></summary>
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
  const restart = spec.apply === 'restart'
    ? `<span class="telemetry" title="Restart to apply" aria-label="Restart to apply" style="display:inline-flex;align-items:center;margin-left:6px">${icon('reset')}</span>` : '';
  let inputHtml = '';
  if (spec.control === 'toggle' || spec.value_type === 'bool') {
    inputHtml = `<input type="checkbox" role="switch" aria-label="${esc(spec.label)}" data-setting-key="${esc(spec.key)}" data-setting-type="bool" ${val ? 'checked' : ''}>`;
  } else if (spec.control === 'microphone') {
    inputHtml = microphoneControl(spec, val);
  } else if (spec.control === 'camera') {
    inputHtml = cameraControl(spec, val);
  } else if (spec.options && spec.options.length) {
    inputHtml = `<select data-setting-key="${esc(spec.key)}" data-setting-type="str" aria-label="${esc(spec.label)}">${spec.options.map((opt) => `<option value="${esc(opt)}" ${opt === val ? 'selected' : ''}>${esc(opt)}</option>`).join('')}</select>`;
  } else if (spec.value_type === 'int' || spec.value_type === 'float') {
    inputHtml = `<input type="number" data-setting-key="${esc(spec.key)}" data-setting-type="${esc(spec.value_type)}" aria-label="${esc(spec.label)}" value="${esc(val)}" ${spec.minimum != null ? `min="${spec.minimum}"` : ''} ${spec.maximum != null ? `max="${spec.maximum}"` : ''} ${spec.value_type === 'float' ? 'step="0.05"' : ''} style="width:96px;">`;
  } else {
    inputHtml = `<input type="text" data-setting-key="${esc(spec.key)}" data-setting-type="str" aria-label="${esc(spec.label)}" value="${esc(val ?? '')}" style="width:220px;">`;
  }
  return `
    <div class="field-row"${spec.help_text ? ` title="${esc(spec.help_text)}"` : ''}>
      <div class="field-label"><strong>${esc(spec.label)}${restart}</strong></div>
      ${inputHtml}
    </div>
  `;
}

// ---- SHARED ACTIONS & SSE STREAMS --------------------------------------

async function toggleListening() {
  try {
    clearError();
    const action = state.status.state === 'listening' ? 'pause' : 'start';
    await api('/v1/ui/action', { method: 'POST', body: JSON.stringify({ action }) });
    await refreshCore();
    renderView();
  } catch (err) { showError('Engine control failed', err.message); }
}

const PERMISSION_INFO = {
  camera: ['Camera', 'Sees where you look. On only while Eyes is on.', 'camera'],
  microphone: ['Microphone', 'Hears your voice commands.', 'mic'],
  accessibility: ['Accessibility', 'Lets Keyless click and type for you.', 'click'],
  screen_capture: ['Screen Recording', 'Finds buttons and links on screen.', 'flat'],
};

function renderSetupCard(steps) {
  const card = document.getElementById('setup-card');
  // Rebuilding on every poll would swap the buttons out from under a click in progress.
  const key = JSON.stringify(steps.map((s) => [s.id, s.state, s.needs_restart]));
  if (card.dataset.key === key) return;
  card.dataset.key = key;
  const missing = steps.filter((s) => s.state !== 'granted');
  const restart = steps.some((s) => s.needs_restart);
  if (!missing.length && !restart) { card.hidden = true; return; }
  const done = steps.length - missing.length;
  const firstOpen = restart ? null : missing[0] && missing[0].id;
  const rows = steps.filter((s) => s.state !== 'granted').map((s) => {
    const [name, why, glyph] = PERMISSION_INFO[s.id] || [s.id, '', 'alert'];
    const action = `<button class="setup-allow${s.id === firstOpen ? ' is-primary' : ''}" type="button" data-step="${esc(s.id)}">${s.state === 'denied' ? 'Open Settings' : 'Allow'}</button>`;
    return `<li class="setup-row" title="${esc(why)}">${icon(glyph, 'setup-ic')}<strong class="setup-text">${esc(name)}</strong>${action}</li>`;
  }).join('');
  card.innerHTML = `<header class="setup-head"><strong>Finish setup</strong>
    <button class="error-close" type="button" id="setup-dismiss" aria-label="Dismiss">&times;</button></header>
    <div class="setup-bar" role="progressbar" aria-label="${done} of ${steps.length} allowed" aria-valuenow="${done}" aria-valuemax="${steps.length}"><span style="width:${Math.round(100 * done / steps.length)}%"></span></div>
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
    renderSetupCard(res.steps || []);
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
    liveSource('/v1/events', (evSrc) => evSrc.addEventListener('state', async () => {
      await refreshCore();
      if (state.view === 'home') renderView();
    }));
  } catch {}

  try {
    liveSource('/v1/gaze/stream', (gazeSrc) => gazeSrc.addEventListener('gaze', (evt) => {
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
          setTxt('gaze-fps', st.measured_fps ? String(st.measured_fps) : '--');
          setTxt('gaze-adapt-count', String(st.samples || 0));
          const dial = document.getElementById('attitude-canvas');
          if (dial && pred) {
            const t = `Turn ${(pred.yaw * 57.3).toFixed(0)}°, tilt ${(pred.pitch * 57.3).toFixed(0)}°, lean ${(pred.roll * 57.3).toFixed(0)}°`;
            dial.title = t; dial.setAttribute('aria-label', t);
          }
          const led = document.getElementById('gaze-live-led');
          if (led) {
            led.className = 'led ' + (state.gaze.running ? (pred && pred.face_detected ? 'ok' : 'warn') : '');
            led.title = state.gaze.running ? (pred && pred.face_detected ? 'Face in view' : 'Face not in view') : 'Eyes off';
          }
        }
      } catch {}
    }));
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
  initResizeRedraw();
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
  if (await Onboarding.shouldAutoOpen()) onboarding.open();
})();
