// Eyes: one live preview of where you are looking, one switch, a short list.
import { EMPTY_GAZE } from './gaze.js';
import { icon } from './icons.js';
import type {
  ApiOptions,
  AppConfig,
  DisplayMonitor,
  DisplayRig,
  GazePrediction,
  GazeStatus,
  PermissionStep,
  PermissionsSetup,
  SamplePoint,
} from './types.js';

export interface EyesState {
  gaze: GazeStatus | null;
  rig: DisplayRig | null;
  gazeTrail: SamplePoint[];
}

export interface EyesContext {
  state: EyesState;
  api: <T>(path: string, opts?: ApiOptions) => Promise<T>;
  toggleEyes: () => Promise<void>;
  clearError: () => void;
}

interface EyesView {
  root: HTMLElement;
  ctx: EyesContext;
}

type Presence =
  | {key: 'seen'; hidden: true; content: ''; label: 'Tracking'; warn: false}
  | {key: 'starting' | 'stopping'; hidden: false; content: string; label: string; warn: false}
  | {key: 'permission' | 'off' | 'face'; hidden: false; content: string; label: string; warn: boolean};

const esc = (value: unknown): string =>
  String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

function query<T extends Element>(root: ParentNode, selector: string): T | null {
  return root.querySelector<T>(selector);
}

let view: EyesView | null = null;
let busy = false;
let busyOn = false;
let startError = '';
let actionError = '';
let perm: PermissionsSetup | null = null;
let permSig = '';
let permBusy = false;
let permTimer: number | null = null;
let overlayPref: boolean | null = null;
let configAsked = false;
let confirmForget = false;
let presenceKey = '';
let layoutSig = '';
let rafId: number | null = null;

function gazeState(): GazeStatus {
  return view?.ctx.state.gaze ?? EMPTY_GAZE;
}

function api<T>(path: string, opts?: ApiOptions): Promise<T> {
  const current = view;
  if (!current) return Promise.reject(new Error('Eyes view is not mounted'));
  return current.ctx.api<T>(path, opts);
}

function monitorsFor(): DisplayMonitor[] {
  const g = gazeState();
  const fromGaze = g.display.monitors;
  if (fromGaze.length) return fromGaze;
  const rig = view?.ctx.state.rig?.displays ?? [];
  if (rig.length) return rig;
  return [{
    x: 0,
    y: 0,
    width: g.display.width || 1920,
    height: g.display.height || 1080,
    connector: '',
    scale: 1,
    is_primary: true,
  }];
}

function cameraStep(): PermissionStep | null {
  return perm?.steps.find((step) => step.id === 'camera') ?? null;
}

function permissionMissing(): boolean {
  const cam = cameraStep();
  return Boolean(cam && cam.state !== 'granted');
}

function layoutSignature(): string {
  const g = gazeState();
  const monitors = monitorsFor();
  return [
    Boolean(g.running),
    Number(g.stats?.samples ?? 0) > 0 ? 1 : 0,
    monitors.length,
    g.display_mode === 'selected' ? g.display_connector : 'all',
    permissionMissing() ? 1 : 0,
  ].join('|');
}

function syncOverlayInput(): void {
  const input = document.getElementById('eyes-overlay') as HTMLInputElement | null;
  if (input && overlayPref !== null) input.checked = overlayPref;
}

async function loadConfig(): Promise<void> {
  try {
    const cfg = await api<AppConfig>('/v1/config');
    if (overlayPref === null) {
      overlayPref = Boolean(cfg.gaze_cursor_overlay);
      syncOverlayInput();
    }
  } catch {
    configAsked = false;
  }
}

async function loadPermissions(): Promise<void> {
  if (permBusy || !view) return;
  permBusy = true;
  try {
    const res = await api<PermissionsSetup>('/v1/permissions/setup');
    const sig = JSON.stringify(res);
    if (sig !== permSig) {
      permSig = sig;
      perm = res;
      if (view) paint();
    }
  } catch {
    // The card stays as it was.
  } finally {
    permBusy = false;
  }
}

function ensurePermissionPoll(): void {
  if (permTimer === null) permTimer = window.setInterval(() => { void loadPermissions(); }, 3000);
  if (perm === null) void loadPermissions();
}

function powerCard(running: boolean): string {
  const checked = busy ? busyOn : running;
  const label = busy
    ? (busyOn ? 'Starting Eyes' : 'Stopping Eyes')
    : running ? 'Turn Eyes off' : 'Turn Eyes on';
  return `<div class="eyes-power ${running ? 'on' : ''} ${busy ? 'busy' : ''}" ${busy ? 'aria-busy="true"' : ''}>
    <span class="eyes-power-ic">${icon(running ? 'eye' : 'eyeOff')}</span>
    <span class="eyes-power-name">Eyes</span>
    <label class="eyes-switch lg" title="${label}">
      <input id="eyes-power" type="checkbox" role="switch" aria-label="Eyes" ${checked ? 'checked' : ''} ${busy ? 'disabled' : ''}>
      <span class="eyes-track" aria-hidden="true"></span>
    </label>
  </div>`;
}

function permissionCard(cam: PermissionStep | null): string {
  const denied = cam?.state === 'denied';
  return `<div class="eyes-card">
    <div class="eyes-row" title="Eyes needs the camera">
      <span class="eyes-row-ic">${icon('camera')}</span>
      <span class="eyes-row-name">Camera</span>
      <button class="eyes-btn primary" type="button" data-eyes-allow>${denied ? 'Open Settings' : 'Allow'}</button>
    </div>
  </div>`;
}

function forgetRow(samples: number): string {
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

function controlsCard(): string {
  const g = gazeState();
  const monitors = monitorsFor();
  const samples = Number(g.stats?.samples ?? 0);
  const overlayOn = overlayPref === null ? Boolean(g.overlay_active) : overlayPref;
  const selected = g.display_mode === 'selected' ? g.display_connector : 'all';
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

function errorCard(title: string, message: string, retry: boolean): string {
  return `<div class="eyes-error" role="alert">
    ${icon('alert')}
    <div class="eyes-error-text">${title ? `<strong>${esc(title)}</strong>` : ''}<p>${esc(message)}</p></div>
    ${retry ? '<button class="eyes-btn" type="button" data-eyes-retry>Try again</button>' : '<button class="eyes-btn" type="button" data-eyes-dismiss aria-label="Dismiss">Dismiss</button>'}
  </div>`;
}

function headAngles(pred: GazePrediction | null): string {
  if (!pred || !pred.face_detected || !Number.isFinite(pred.yaw)) return '--';
  return `${Math.round(pred.yaw * 57.3)} ${Math.round(pred.pitch * 57.3)} ${Math.round(pred.roll * 57.3)}`;
}

function detailsCard(): string {
  const g = gazeState();
  const st = g.stats ?? {};
  const pred = g.prediction;
  const fps = st.measured_fps ? `${st.measured_fps} fps` : '--';
  return `<details class="eyes-more">
    <summary aria-label="Details" title="Details">${icon('gauge')}</summary>
    <dl class="eyes-dl">
      <div><dt>Camera</dt><dd data-eyes-detail="mode">${esc(g.mode || st.mode || '--')}</dd></div>
      <div><dt>Rate</dt><dd data-eyes-detail="fps">${esc(fps)}</dd></div>
      <div><dt>Frames</dt><dd data-eyes-detail="frames">${esc(String(st.frames_read ?? '--'))}</dd></div>
      <div><dt>Learned</dt><dd data-eyes-detail="samples">${esc(String(st.samples ?? 0))}</dd></div>
      <div><dt>Latency</dt><dd data-eyes-detail="latency">${st.latency_ms != null ? `${esc(String(st.latency_ms))} ms` : '--'}</dd></div>
      <div><dt>Head</dt><dd data-eyes-detail="head">${esc(headAngles(pred))}</dd></div>
    </dl>
  </details>`;
}

function paint(): void {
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

function wire(): void {
  if (!view) return;
  const root = view.root;
  query<HTMLInputElement>(root, '#eyes-power')?.addEventListener('change', () => { void attemptToggle(); });
  query<HTMLInputElement>(root, '#eyes-overlay')?.addEventListener('change', (event) => { void toggleOverlay(event); });
  query<HTMLSelectElement>(root, '#eyes-screens')?.addEventListener('change', (event) => { void changeScreens(event); });
  query<HTMLButtonElement>(root, '[data-eyes-allow]')?.addEventListener('click', (event) => {
    const button = event.currentTarget as HTMLButtonElement;
    void askCamera(button);
  });
  query<HTMLButtonElement>(root, '[data-eyes-retry]')?.addEventListener('click', () => { void attemptToggle(); });
  query<HTMLButtonElement>(root, '[data-eyes-dismiss]')?.addEventListener('click', () => { actionError = ''; paint(); });
  query<HTMLButtonElement>(root, '[data-eyes-forget]')?.addEventListener('click', () => { confirmForget = true; paint(); });
  query<HTMLButtonElement>(root, '[data-eyes-forget-yes]')?.addEventListener('click', () => { void forgetClicks(); });
  query<HTMLButtonElement>(root, '[data-eyes-forget-no]')?.addEventListener('click', () => { confirmForget = false; paint(); });
}

async function attemptToggle(): Promise<void> {
  if (!view || busy) return;
  busyOn = !gazeState().running;
  busy = true;
  startError = '';
  actionError = '';
  paint();
  try {
    await view.ctx.toggleEyes();
  } catch (error) {
    startError = error instanceof Error ? error.message : String(error);
  }
  view.ctx.clearError();
  try {
    const status = await api<GazeStatus>('/v1/gaze/status');
    view.ctx.state.gaze = status;
    if (busyOn && !status.running && status.last_error) startError = status.last_error;
  } catch {
    // The switch shows the last known state.
  }
  busy = false;
  paint();
}

async function askCamera(button: HTMLButtonElement): Promise<void> {
  button.disabled = true;
  actionError = '';
  try {
    await api('/v1/permissions/setup/request', { method: 'POST', body: { id: 'camera' } });
  } catch (error) {
    actionError = error instanceof Error ? error.message : String(error);
  }
  await loadPermissions();
  if (view) paint();
}

async function toggleOverlay(event: Event): Promise<void> {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  const next = target.checked;
  overlayPref = next;
  actionError = '';
  try {
    const res = await api<GazeStatus>('/v1/gaze/overlay', { method: 'POST', body: { enabled: next } });
    if (gazeState().running && view) view.ctx.state.gaze = res;
  } catch (error) {
    overlayPref = !next;
    actionError = error instanceof Error ? error.message : String(error);
  }
  paint();
}

async function changeScreens(event: Event): Promise<void> {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  const value = target.value;
  const body = value === 'all' ? { mode: 'all', connector: '' } : { mode: 'selected', connector: value };
  actionError = '';
  try {
    if (view) view.ctx.state.gaze = await api<GazeStatus>('/v1/gaze/display-mode', { method: 'POST', body });
  } catch (error) {
    actionError = error instanceof Error ? error.message : String(error);
  }
  paint();
}

async function forgetClicks(): Promise<void> {
  actionError = '';
  try {
    if (view) {
      view.ctx.state.gaze = await api<GazeStatus>('/v1/gaze/reset', { method: 'POST', body: {} });
      view.ctx.state.gazeTrail = [];
    }
    confirmForget = false;
  } catch (error) {
    actionError = error instanceof Error ? error.message : String(error);
  }
  paint();
}

function presenceState(): Presence {
  const g = gazeState();
  const running = Boolean(g.running);
  const seen = running && Boolean(g.prediction?.face_detected);
  if (busy) {
    return busyOn
      ? { key: 'starting', hidden: false, content: '<span class="eyes-spinner"></span>', label: 'Starting Eyes', warn: false }
      : { key: 'stopping', hidden: false, content: '<span class="eyes-spinner"></span>', label: 'Stopping Eyes', warn: false };
  }
  if (permissionMissing()) {
    return { key: 'permission', hidden: false, content: icon('eyeOff'), label: 'Camera permission needed', warn: false };
  }
  if (!running) {
    return { key: 'off', hidden: false, content: icon('eyeOff'), label: 'Eyes off', warn: false };
  }
  if (!seen) {
    return { key: 'face', hidden: false, content: icon('faceMissing'), label: 'Face not seen', warn: true };
  }
  return { key: 'seen', hidden: true, content: '', label: 'Tracking', warn: false };
}

function syncPresence(): void {
  const el = document.getElementById('eyes-state');
  if (!el) {
    presenceKey = '';
    return;
  }
  const state = presenceState();
  if (state.key === presenceKey) return;
  presenceKey = state.key;
  el.hidden = state.hidden;
  el.className = `eyes-state${state.warn ? ' warn' : ''}`;
  el.innerHTML = state.content;
  el.setAttribute('aria-label', state.label);
  el.title = state.label;
}

function setDetail(name: string, value: string): void {
  const el = document.querySelector(`[data-eyes-detail="${name}"]`);
  if (el) el.textContent = value;
}

function updateDetails(): void {
  const g = gazeState();
  const st = g.stats ?? {};
  setDetail('fps', st.measured_fps ? `${st.measured_fps} fps` : '--');
  setDetail('frames', String(st.frames_read ?? '--'));
  setDetail('samples', String(st.samples ?? 0));
  setDetail('latency', st.latency_ms != null ? `${st.latency_ms} ms` : '--');
  setDetail('mode', g.mode || st.mode || '--');
  setDetail('head', headAngles(g.prediction));
}

function palette(): {screen: string; muted: string; ring: string; text: string} {
  const cs = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string): string => cs.getPropertyValue(name).trim() || fallback;
  return {
    screen: read('--oled', '#0a0e0d'),
    muted: read('--oled-muted', '#a3b5ac'),
    ring: read('--lamp', '#6fe0a8'),
    text: read('--oled-text', '#e6f0ea'),
  };
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  const radius = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

export function eyesDraw(): void {
  const canvas = document.getElementById('eyes-canvas') as HTMLCanvasElement | null;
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
  if (!ctx) return;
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

  const selectedMode = g.display_mode === 'selected';
  const tracked = g.display_connector;
  for (const monitor of monitors) {
    const mx = ox + (monitor.x || 0) * scale;
    const my = oy + (monitor.y || 0) * scale;
    const mw = Math.max(2, (monitor.width || 1) * scale);
    const mh = Math.max(2, (monitor.height || 1) * scale);
    const dim = selectedMode && monitor.connector !== tracked;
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

  const trail = view.ctx.state.gazeTrail ?? [];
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

export function eyesFrame(): void {
  if (!view) return;
  syncPresence();
  updateDetails();
  if (layoutSignature() !== layoutSig) {
    paint();
    return;
  }
  eyesDraw();
}

export function eyesStart(): void {
  ensurePermissionPoll();
  if (rafId !== null) return;
  const tick = (): void => {
    if (!document.getElementById('eyes-canvas')) {
      rafId = null;
      return;
    }
    rafId = requestAnimationFrame(tick);
    if (!document.hidden) eyesDraw();
  };
  rafId = requestAnimationFrame(tick);
}

export function eyesStop(): void {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (permTimer !== null) {
    window.clearInterval(permTimer);
    permTimer = null;
  }
}

export function renderEyes(root: HTMLElement, ctx: EyesContext): void {
  view = { root, ctx };
  if (!configAsked) {
    configAsked = true;
    void loadConfig();
  }
  ensurePermissionPoll();
  paint();
}
