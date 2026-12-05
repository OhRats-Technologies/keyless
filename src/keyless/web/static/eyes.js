// Eyes: one live preview of where you are looking, one switch, a short list.
import { icon } from '/assets/icons.js';

const esc = (v) => String(v ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');

let view = null;
let busy = false;
let busyOn = false;
let startError = '';
let actionError = '';
let perm = null;
let permSig = '';
let permBusy = false;
let permTimer = null;
let overlayPref = null;
let configAsked = false;
let confirmForget = false;
let presenceKey = '';
let layoutSig = '';
let rafId = null;

const api = (...args) => view.ctx.api(...args);
const gazeState = () => view.ctx.state.gaze || {};

function monitorsFor() {
  const g = gazeState();
  const fromGaze = (g.display && g.display.monitors) || [];
  if (fromGaze.length) return fromGaze;
  const rig = (view.ctx.state.rig && view.ctx.state.rig.displays) || [];
  if (rig.length) return rig;
  return [{ x: 0, y: 0, width: (g.display && g.display.width) || 1920, height: (g.display && g.display.height) || 1080, is_primary: true }];
}

function cameraStep() {
  return ((perm && perm.steps) || []).find((s) => s.id === 'camera') || null;
}

function permissionMissing() {
  const cam = cameraStep();
  return Boolean(cam && cam.state !== 'granted');
}

function layoutSignature() {
  const g = gazeState();
  const monitors = monitorsFor();
  return [
    Boolean(g.running),
    Number((g.stats && g.stats.samples) || 0) > 0 ? 1 : 0,
    monitors.length,
    (g.display_mode || 'all') === 'selected' ? g.display_connector || '' : 'all',
    permissionMissing() ? 1 : 0,
  ].join('|');
}

function syncOverlayInput() {
  const input = document.getElementById('eyes-overlay');
  if (input && overlayPref !== null) input.checked = overlayPref;
}

async function loadConfig() {
  try {
    const cfg = await api('/v1/config');
    if (overlayPref === null) {
      overlayPref = Boolean(cfg.gaze_cursor_overlay);
      syncOverlayInput();
    }
  } catch { configAsked = false; }
}

async function loadPermissions() {
  if (permBusy || !view) return;
  permBusy = true;
  try {
    const res = await api('/v1/permissions/setup');
    const sig = JSON.stringify(res);
    if (sig !== permSig) {
      permSig = sig;
      perm = res;
      if (view) paint();
    }
  } catch { /* the card stays as it was */ }
  finally { permBusy = false; }
}

function ensurePermissionPoll() {
  if (permTimer === null) permTimer = setInterval(loadPermissions, 3000);
  if (perm === null) loadPermissions();
}

function powerCard(running) {
  const checked = busy ? busyOn : running;
  const label = busy ? (busyOn ? 'Starting Eyes' : 'Stopping Eyes') : running ? 'Turn Eyes off' : 'Turn Eyes on';
  return `<div class="eyes-power ${running ? 'on' : ''} ${busy ? 'busy' : ''}" ${busy ? 'aria-busy="true"' : ''}>
    <span class="eyes-power-ic">${icon(running ? 'eye' : 'eyeOff')}</span>
    <span class="eyes-power-name">Eyes</span>
    <label class="eyes-switch lg" title="${label}">
      <input id="eyes-power" type="checkbox" role="switch" aria-label="Eyes" ${checked ? 'checked' : ''} ${busy ? 'disabled' : ''}>
      <span class="eyes-track" aria-hidden="true"></span>
    </label>
  </div>`;
}

function permissionCard(cam) {
  const denied = cam && cam.state === 'denied';
  return `<div class="eyes-card">
    <div class="eyes-row" title="Eyes needs the camera">
      <span class="eyes-row-ic">${icon('camera')}</span>
      <span class="eyes-row-name">Camera</span>
      <button class="eyes-btn primary" type="button" data-eyes-allow>${denied ? 'Open Settings' : 'Allow'}</button>
    </div>
  </div>`;
}

function forgetRow(samples) {
  if (confirmForget) {
    return `<div class="eyes-row">
      <span class="eyes-row-ic">${icon('trash')}</span>
      <span class="eyes-row-name">Forget ${samples} learned click${samples === 1 ? '' : 's'}?</span>
      <button class="eyes-btn danger" type="button" data-eyes-forget-yes>Forget</button>
      <button class="eyes-btn" type="button" data-eyes-forget-no>Keep</button>
    </div>`;
  }
  return `<div class="eyes-row">
    <span class="eyes-row-ic">${icon('trash')}</span>
    <span class="eyes-row-name">Forget learned clicks</span>
    <button class="eyes-btn" type="button" data-eyes-forget>Forget</button>
  </div>`;
}

function controlsCard() {
  const g = gazeState();
  const monitors = monitorsFor();
  const samples = Number((g.stats && g.stats.samples) || 0);
  const overlayOn = overlayPref === null ? Boolean(g.overlay_active) : overlayPref;
  const selected = (g.display_mode || 'all') === 'selected' ? g.display_connector || '' : 'all';
  const multi = monitors.length > 1;
  const screenRow = multi ? `<div class="eyes-row">
    <span class="eyes-row-ic">${icon('flat')}</span>
    <span class="eyes-row-name">Screens</span>
    <select id="eyes-screens" class="eyes-select" aria-label="Screens to track">
      <option value="all" ${selected === 'all' ? 'selected' : ''}>All (${monitors.length})</option>
      ${monitors.map((m) => `<option value="${esc(m.connector)}" ${selected === m.connector ? 'selected' : ''}>${esc(m.connector)}</option>`).join('')}
    </select>
  </div>` : '';
  return `<div class="eyes-card">
    <label class="eyes-row">
      <span class="eyes-row-ic">${icon('ring')}</span>
      <span class="eyes-row-name">Show ring</span>
      <span class="eyes-switch">
        <input id="eyes-overlay" type="checkbox" role="switch" aria-label="Show ring on screen" ${overlayOn ? 'checked' : ''}>
        <span class="eyes-track" aria-hidden="true"></span>
      </span>
    </label>
    ${screenRow}
    ${samples > 0 ? forgetRow(samples) : ''}
  </div>`;
}

function errorCard(title, message, retry) {
  return `<div class="eyes-error" role="alert">
    ${icon('alert')}
    <div class="eyes-error-text">${title ? `<strong>${esc(title)}</strong>` : ''}<p>${esc(message)}</p></div>
    ${retry ? '<button class="eyes-btn" type="button" data-eyes-retry>Try again</button>' : '<button class="eyes-btn" type="button" data-eyes-dismiss aria-label="Dismiss">Dismiss</button>'}
  </div>`;
}

function detailsCard() {
  const g = gazeState();
  const st = g.stats || {};
  const pred = g.prediction;
  const fps = st.measured_fps ? `${st.measured_fps} fps` : '--';
  const head = pred && pred.face_detected && Number.isFinite(pred.yaw)
    ? `${Math.round(pred.yaw * 57.3)} ${Math.round(pred.pitch * 57.3)} ${Math.round(pred.roll * 57.3)}`
    : '--';
  return `<details class="eyes-more">
    <summary aria-label="Details" title="Details">${icon('gauge')}</summary>
    <dl class="eyes-dl">
      <div><dt>Camera</dt><dd data-eyes-detail="mode">${esc(g.mode || st.mode || '--')}</dd></div>
      <div><dt>Rate</dt><dd data-eyes-detail="fps">${esc(fps)}</dd></div>
      <div><dt>Frames</dt><dd data-eyes-detail="frames">${esc(String(st.frames_read ?? '--'))}</dd></div>
      <div><dt>Learned</dt><dd data-eyes-detail="samples">${esc(String(st.samples ?? 0))}</dd></div>
      <div><dt>Latency</dt><dd data-eyes-detail="latency">${st.latency_ms != null ? `${esc(String(st.latency_ms))} ms` : '--'}</dd></div>
      <div><dt>Head</dt><dd data-eyes-detail="head">${esc(head)}</dd></div>
    </dl>
  </details>`;
}

function paint() {
  if (!view) return;
  const root = view.root;
  const g = gazeState();
  const running = Boolean(g.running);
  const missing = permissionMissing();
  root.innerHTML = `<div class="eyes-view">
    <section class="eyes-preview" aria-label="Your screens">
      <canvas id="eyes-canvas" role="img" aria-label="Your screens. A ring marks where you are looking."></canvas>
      <div id="eyes-state" class="eyes-state" hidden></div>
    </section>
    <aside class="eyes-side">
      ${missing ? permissionCard(cameraStep()) : powerCard(running)}
      ${startError ? errorCard('Eyes could not start', startError, true) : ''}
      ${missing ? '' : controlsCard()}
      ${actionError ? errorCard('', actionError, false) : ''}
      ${detailsCard()}
    </aside>
  </div>`;
  wire();
  presenceKey = '';
  syncPresence();
  layoutSig = layoutSignature();
  eyesDraw();
}

function wire() {
  const power = document.getElementById('eyes-power');
  if (power) power.addEventListener('change', attemptToggle);
  const overlay = document.getElementById('eyes-overlay');
  if (overlay) overlay.addEventListener('change', toggleOverlay);
  const screens = document.getElementById('eyes-screens');
  if (screens) screens.addEventListener('change', changeScreens);
  const allow = document.querySelector('[data-eyes-allow]');
  if (allow) allow.addEventListener('click', () => askCamera(allow));
  const retry = document.querySelector('[data-eyes-retry]');
  if (retry) retry.addEventListener('click', attemptToggle);
  const dismiss = document.querySelector('[data-eyes-dismiss]');
  if (dismiss) dismiss.addEventListener('click', () => { actionError = ''; paint(); });
  const forget = document.querySelector('[data-eyes-forget]');
  if (forget) forget.addEventListener('click', () => { confirmForget = true; paint(); });
  const forgetYes = document.querySelector('[data-eyes-forget-yes]');
  if (forgetYes) forgetYes.addEventListener('click', forgetClicks);
  const forgetNo = document.querySelector('[data-eyes-forget-no]');
  if (forgetNo) forgetNo.addEventListener('click', () => { confirmForget = false; paint(); });
}

async function attemptToggle() {
  if (!view || busy) return;
  busyOn = !gazeState().running;
  busy = true;
  startError = '';
  actionError = '';
  paint();
  try {
    await view.ctx.toggleEyes();
  } catch (err) {
    startError = String(err.message || err);
  }
  view.ctx.clearError();
  try {
    const status = await api('/v1/gaze/status');
    view.ctx.state.gaze = status;
    if (busyOn && !status.running && status.last_error) startError = String(status.last_error);
  } catch { /* the switch shows the last known state */ }
  busy = false;
  paint();
}

async function askCamera(button) {
  button.disabled = true;
  actionError = '';
  try {
    await api('/v1/permissions/setup/request', { method: 'POST', body: { id: 'camera' } });
  } catch (err) {
    actionError = String(err.message || err);
  }
  await loadPermissions();
  if (view) paint();
}

async function toggleOverlay(event) {
  const next = Boolean(event.target.checked);
  overlayPref = next;
  actionError = '';
  try {
    const res = await api('/v1/gaze/overlay', { method: 'POST', body: { enabled: next } });
    if (gazeState().running && res) view.ctx.state.gaze = res;
  } catch (err) {
    overlayPref = !next;
    actionError = String(err.message || err);
  }
  paint();
}

async function changeScreens(event) {
  const value = event.target.value;
  const body = value === 'all' ? { mode: 'all', connector: '' } : { mode: 'selected', connector: value };
  actionError = '';
  try {
    view.ctx.state.gaze = await api('/v1/gaze/display-mode', { method: 'POST', body });
  } catch (err) {
    actionError = String(err.message || err);
  }
  paint();
}

async function forgetClicks() {
  actionError = '';
  try {
    view.ctx.state.gaze = await api('/v1/gaze/reset', { method: 'POST', body: {} });
    confirmForget = false;
    view.ctx.state.gazeTrail = [];
  } catch (err) {
    actionError = String(err.message || err);
  }
  paint();
}

function syncPresence() {
  const el = document.getElementById('eyes-state');
  if (!el) { presenceKey = ''; return; }
  const g = gazeState();
  const running = Boolean(g.running);
  const seen = running && g.prediction && g.prediction.face_detected;
  let key = 'seen';
  let content = '';
  let label = 'Tracking';
  if (busy) {    key = busyOn ? 'starting' : 'stopping';
    content = '<span class="eyes-spinner"></span>';
    label = busyOn ? 'Starting Eyes' : 'Stopping Eyes';
  } else if (permissionMissing()) {
    key = 'permission';
    content = icon('eyeOff');
    label = 'Camera permission needed';
  } else if (!running) {
    key = 'off';
    content = icon('eyeOff');
    label = 'Eyes off';
  } else if (!seen) {
    key = 'face';
    content = icon('faceMissing');
    label = 'Face not seen';
  }
  if (key === presenceKey) return;
  presenceKey = key;
  el.hidden = key === 'seen';
  el.className = 'eyes-state' + (key === 'face' ? ' warn' : '');
  el.innerHTML = content;
  el.setAttribute('aria-label', label);
  el.title = label;
}

function setDetail(name, value) {
  const el = document.querySelector(`[data-eyes-detail="${name}"]`);
  if (el) el.textContent = value;
}

function updateDetails() {
  const g = gazeState();
  const st = g.stats || {};
  const pred = g.prediction;
  setDetail('fps', st.measured_fps ? `${st.measured_fps} fps` : '--');
  setDetail('frames', String(st.frames_read ?? '--'));
  setDetail('samples', String(st.samples ?? 0));
  setDetail('latency', st.latency_ms != null ? `${st.latency_ms} ms` : '--');
  setDetail('mode', g.mode || st.mode || '--');
  setDetail('head', pred && pred.face_detected && Number.isFinite(pred.yaw)
    ? `${Math.round(pred.yaw * 57.3)} ${Math.round(pred.pitch * 57.3)} ${Math.round(pred.roll * 57.3)}`
    : '--');
}

function palette() {
  const cs = getComputedStyle(document.documentElement);
  const read = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
  return {
    screen: read('--oled', '#0a0e0d'), muted: read('--oled-muted', '#a3b5ac'),
    ring: read('--lamp', '#6fe0a8'), text: read('--oled-text', '#e6f0ea'),
  };
}

function roundRect(ctx, x, y, w, h, r) {
  const radius = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

export function eyesDraw() {
  const canvas = document.getElementById('eyes-canvas');
  if (!canvas || !view) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const width = Math.floor(rect.width * dpr);
  const height = Math.floor(rect.height * dpr);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, rect.width, rect.height);

  const p = palette();
  const g = gazeState();
  const monitors = monitorsFor();
  const minX = Math.min(...monitors.map((m) => m.x || 0));
  const minY = Math.min(...monitors.map((m) => m.y || 0));
  const maxX = Math.max(...monitors.map((m) => (m.x || 0) + (m.width || 1)));
  const maxY = Math.max(...monitors.map((m) => (m.y || 0) + (m.height || 1)));
  const spanX = Math.max(1, maxX - minX);
  const spanY = Math.max(1, maxY - minY);
  const pad = Math.max(26, Math.min(rect.width, rect.height) * 0.09);
  const scale = Math.min((rect.width - pad * 2) / spanX, (rect.height - pad * 2) / spanY);
  const ox = (rect.width - spanX * scale) / 2 - minX * scale;
  const oy = (rect.height - spanY * scale) / 2 - minY * scale;

  const selectedMode = (g.display_mode || 'all') === 'selected';
  const tracked = g.display_connector || '';
  for (const m of monitors) {
    const mx = ox + (m.x || 0) * scale;
    const my = oy + (m.y || 0) * scale;
    const mw = Math.max(2, (m.width || 1) * scale);
    const mh = Math.max(2, (m.height || 1) * scale);
    const dim = selectedMode && m.connector !== tracked;
    ctx.globalAlpha = dim ? 0.34 : 1;
    ctx.fillStyle = p.screen;
    roundRect(ctx, mx, my, mw, mh, Math.min(12, mw * 0.03, mh * 0.06));
    ctx.fill();
    ctx.globalAlpha = dim ? 0.07 : 0.045;
    ctx.fillStyle = p.text;
    ctx.fill();
    ctx.strokeStyle = p.muted;
    ctx.globalAlpha = dim ? 0.2 : 0.55;
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.globalAlpha = 1;
  }

  const pred = g.prediction;
  if (!g.running || !pred || !pred.face_detected) return;

  const trail = view.ctx.state.gazeTrail || [];
  if (trail.length > 1) {
    for (let i = 1; i < trail.length; i += 1) {
      ctx.globalAlpha = (i / trail.length) * 0.4;
      ctx.strokeStyle = p.ring;
      ctx.lineWidth = 1.5 + (i / trail.length) * 1.4;
      ctx.beginPath();
      ctx.moveTo(ox + trail[i - 1][0] * scale, oy + trail[i - 1][1] * scale);
      ctx.lineTo(ox + trail[i][0] * scale, oy + trail[i][1] * scale);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }

  const gx = ox + pred.x * scale;
  const gy = oy + pred.y * scale;
  const radius = Math.max(12, Math.min(28, Math.min(rect.width, rect.height) * 0.05));
  const hold = pred.blinking || pred.kinematics === 'blink_hold' || pred.kinematics === 'recovery';
  ctx.globalAlpha = hold ? 0.4 : 0.14;
  ctx.fillStyle = p.ring;
  ctx.beginPath();
  ctx.arc(gx, gy, radius, 0, Math.PI * 2);
  ctx.fill();
  ctx.globalAlpha = hold ? 0.45 : 0.95;
  ctx.strokeStyle = p.ring;
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  ctx.arc(gx, gy, radius, 0, Math.PI * 2);
  ctx.stroke();
  ctx.globalAlpha = 1;
  ctx.fillStyle = p.text;
  ctx.beginPath();
  ctx.arc(gx, gy, 2.6, 0, Math.PI * 2);
  ctx.fill();
}

export function eyesFrame() {
  if (!view) return;
  syncPresence();
  updateDetails();
  if (layoutSignature() !== layoutSig) {
    paint();
    return;
  }
  eyesDraw();
}

export function eyesStart() {
  ensurePermissionPoll();
  if (rafId !== null) return;
  const tick = () => {
    if (!document.getElementById('eyes-canvas')) { rafId = null; return; }
    rafId = requestAnimationFrame(tick);
    if (!document.hidden) eyesDraw();
  };
  rafId = requestAnimationFrame(tick);
}

export function eyesStop() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (permTimer !== null) {
    clearInterval(permTimer);
    permTimer = null;
  }
}

export function renderEyes(root, ctx) {
  view = { root, ctx };
  if (!configAsked) {
    configAsked = true;
    loadConfig();
  }
  ensurePermissionPoll();
  paint();
}
