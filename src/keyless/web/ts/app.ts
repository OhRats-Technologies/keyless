// The app shell: one route at a time, one control-plane client, five views.
import { eyesDraw, eyesFrame, eyesStart, eyesStop, renderEyes } from './eyes.js';
import { mergeGaze } from './gaze.js';
import { bindTrace, renderTrace } from './activity-trace.js';
import {
  renderDebugView,
  setDebugSnapshot,
  startDebugStream,
  stopDebugStream,
} from './debug.js';
import { icon, type IconName } from './icons.js';
import { liveSource } from './live.js';
import { Onboarding } from './onboarding.js';
import { initVoiceHud } from './voice-hud.js';
import type {
  ApiOptions,
  AgentDebugSnapshot,
  AppConfig,
  CameraMode,
  CommandCategory,
  CommandsResponse,
  ConfigSchema,
  ConfigValue,
  DeleteState,
  DisplayRig,
  EventFilter,
  GazeDelta,
  GazeStatus,
  HistoryEntry,
  HistoryResponse,
  Host,
  InputPermissionResult,
  LlmOptions,
  LlmProviders,
  ModelSnapshot,
  ModelsResponse,
  PermissionId,
  PermissionRequestResult,
  PermissionStep,
  PermissionsSetup,
  RecallSummary,
  Route,
  SamplePoint,
  SessionDetail,
  SessionEvent,
  SessionExport,
  SessionList,
  SessionPatch,
  SessionSelection,
  SessionSummary,
  SettingSpec,
  SettingsPane,
  SettingsTab,
  SettingsTabSpec,
  UiActionResult,
  ViewKind,
  VoiceStatus,
} from './types.js';

const SETTINGS_TABS: readonly SettingsTabSpec[] = [
  { id: 'general', label: 'General' },
  { id: 'llm', label: 'AI' },
  { id: 'commands', label: 'Commands' },
];
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
const VIEW_KINDS: readonly ViewKind[] = ['home', 'gaze', 'sessions', 'activity', 'debug', 'settings'];

const EMPTY_RECALL: RecallSummary = {
  sessions: 0,
  clicks: 0,
  hits: 0,
  overall_recall: null,
  gate_met: false,
  per_app: [],
};

interface AppState {
  route: Route;
  host: Host;
  status: VoiceStatus;
  gaze: GazeStatus | null;
  cameraMode: CameraMode;
  gazeTrail: SamplePoint[];
  recall: RecallSummary | null;
  sessions: SessionSummary[];
  selection: SessionSelection;
  eventFilter: EventFilter;
  history: HistoryEntry[];
  config: AppConfig;
  schema: SettingSpec[];
  models: ModelSnapshot | null;
  llmProviders: LlmProviders | null;
  llmOptions: LlmOptions | null;
  llmOptionsLoading: boolean;
  rig: DisplayRig | null;
  deleteState: DeleteState;
  note: string;
  commands: CommandCategory[] | null;
  setupPoll: number | null;
  activityOpen: Set<string>;
  activityLimit: number;
  activityTimer: number | null;
}

const state: AppState = {
  route: { kind: 'home' },
  host: IS_MAC ? 'macos' : 'linux',
  status: { state: 'stopped', detail: '' },
  gaze: null,
  cameraMode: 'auto',
  gazeTrail: [],
  recall: null,
  sessions: [],
  selection: { kind: 'none' },
  eventFilter: 'all',
  history: [],
  config: {},
  schema: [],
  models: null,
  llmProviders: null,
  llmOptions: null,
  llmOptionsLoading: false,
  rig: null,
  deleteState: 'idle',
  note: '',
  commands: null,
  setupPoll: null,
  activityOpen: new Set<string>(),
  activityLimit: 25,
  activityTimer: null,
};


// ---- control plane client ----------------------------------------------

function payloadError(payload: unknown, status: number): string {
  if (typeof payload === 'object' && payload !== null && 'error' in payload) {
    const error = (payload as { error: unknown }).error;
    if (typeof error === 'string' && error) return error;
  }
  return `HTTP ${status}`;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function api<T>(path: string, opts: ApiOptions = {}): Promise<T> {
  // Callers may pass a plain object; fetch would send it as "[object Object]".
  const body =
    opts.body === undefined || typeof opts.body === 'string'
      ? opts.body
      : JSON.stringify(opts.body);
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), 8000);
  let res: Response;
  try {
    res = await fetch(path, {
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      ...opts,
      body,
      signal: ctrl.signal,
    });
  } finally {
    window.clearTimeout(timer);
  }
  let payload: unknown = {};
  try {
    payload = await res.json();
  } catch {
    payload = {};
  }
  if (!res.ok) throw new Error(payloadError(payload, res.status));
  return payload as T;
}

// ---- DOM helpers -------------------------------------------------------

function byId(id: string): HTMLElement | null {
  return document.getElementById(id);
}

function query<T extends Element>(root: ParentNode, selector: string): T | null {
  return root.querySelector<T>(selector);
}

function esc(value: unknown): string {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function isViewKind(value: string): value is ViewKind {
  return (VIEW_KINDS as readonly string[]).includes(value);
}

function isSettingsTab(value: string): value is SettingsTab {
  return SETTINGS_TABS.some((tab) => tab.id === value);
}

function isEventFilter(value: string): value is EventFilter {
  return value === 'all' || value === 'clicks' || value === 'missed' || value === 'rejected';
}

// ---- errors: inline, next to the control that failed -------------------

type ErrorFix =
  | { label: string; id: PermissionId }
  | { label: string; run: () => Promise<unknown> };

interface ShowErrorOptions {
  command?: string;
  showGrant?: boolean;
  action?: ErrorFix;
}

function permissionFix(message: string): ErrorFix | null {
  if (/camera/i.test(message)) return { id: 'camera', label: 'Allow camera' };
  if (/microphone|audio input/i.test(message)) return { id: 'microphone', label: 'Allow microphone' };
  if (/screen recording|screen capture/i.test(message)) {
    return { id: 'screen_capture', label: 'Allow screen recording' };
  }
  if (/accessibility|input monitoring|not authorized|permission|denied|tcc/i.test(message)) {
    return { id: 'accessibility', label: 'Allow access' };
  }
  return null;
}

function showError(title: string, message: string, options: ShowErrorOptions = {}): void {
  const callout = byId('error-callout');
  const titleEl = byId('error-title');
  const bodyEl = byId('error-body');
  if (!callout || !titleEl || !bodyEl) return;
  const fix = options.action ?? permissionFix(message);
  titleEl.textContent = title;
  bodyEl.textContent = message.trim();
  const grantBtn = byId('error-grant-btn');
  const actions = grantBtn?.parentElement;
  if (grantBtn) {
    grantBtn.hidden = !options.showGrant || Boolean(fix);
    grantBtn.textContent = state.host === 'macos' ? 'Open System Settings' : 'Grant input access';
  }
  actions?.querySelectorAll('[data-error-action]').forEach((button) => button.remove());
  if (fix && actions) {
    const button = document.createElement('button');
    button.className = 'btn btn-primary btn-sm';
    button.type = 'button';
    button.dataset.errorAction = 'id' in fix ? fix.id : 'action';
    button.textContent = fix.label;
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        if ('run' in fix) await fix.run();
        else await api('/v1/permissions/setup/request', { method: 'POST', body: { id: fix.id } });
        clearError();
        await refreshCore();
        renderView();
      } catch (error) {
        button.disabled = false;
        showError('Could not allow access', errorMessage(error));
      }
    });
    actions.prepend(button);
  }
  const cmdWrap = byId('error-cmd-wrap');
  const cmdText = byId('error-cmd-text');
  if (cmdWrap && cmdText) {
    cmdText.textContent = options.command ?? '';
    cmdWrap.hidden = !options.command;
  }
  callout.hidden = false;
}

function clearError(): void {
  const callout = byId('error-callout');
  if (callout) callout.hidden = true;
}

async function copyText(text: string, button: HTMLElement | null): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    if (button) {
      const previous = button.textContent;
      button.textContent = 'Copied';
      setTimeout(() => {
        button.textContent = previous;
      }, 1400);
    }
  } catch {
    showError('Clipboard unavailable', text);
  }
}

// ---- chrome ------------------------------------------------------------

interface VoiceCopy {
  dot: string;
  chip: string;
  button: string;
  body: (detail: string) => string;
}

const VOICE_COPY: Record<VoiceStatus['state'], VoiceCopy> = {
  listening: {
    dot: 'ok',
    chip: 'Voice on',
    button: 'Listening. Press to pause.',
    body: () => 'Say “click”, “scroll down” or “undo that”.',
  },
  paused: {
    dot: 'warn',
    chip: 'Voice paused',
    button: 'Paused. Press to start listening.',
    body: () => 'Press the big button to start again.',
  },
  error: {
    dot: 'err',
    chip: 'Needs attention',
    button: 'Press to start listening.',
    body: (detail) => esc(detail || 'Open Settings, then More settings, for details.'),
  },
  stopped: {
    dot: '',
    chip: 'Not started',
    button: 'Press to start listening.',
    body: () => 'Press the big button to start listening.',
  },
};

type HandsFreeMode = 'voice' | 'wake' | 'silent';

function currentControlMode(): HandsFreeMode {
  if (Boolean(state.config['silent_blink_mode'])) return 'silent';
  if (Boolean(state.config['wake_word_enabled'])) return 'wake';
  return 'voice';
}

function controlModePatch(mode: HandsFreeMode): Record<string, boolean> {
  if (mode === 'silent') {
    return { always_on_voice: false, wake_word_enabled: false, silent_blink_mode: true };
  }
  if (mode === 'wake') {
    return { always_on_voice: true, wake_word_enabled: true, silent_blink_mode: false };
  }
  return { always_on_voice: true, wake_word_enabled: false, silent_blink_mode: false };
}

async function setControlMode(mode: HandsFreeMode): Promise<void> {
  const wasListening = state.status.state === 'listening';
  const patch = controlModePatch(mode);
  const res = await api<UiActionResult>('/v1/ui/action', {
    method: 'POST',
    body: { action: 'set_config', arg: patch },
  });
  if (res.result?.config) state.config = res.result.config;
  else Object.assign(state.config, patch);
  if (mode === 'silent' && !state.gaze?.running) {
    await api('/v1/gaze/start', { method: 'POST', body: {} }).catch(() => {});
  }
  if (wasListening) {
    await api('/v1/ui/action', { method: 'POST', body: { action: 'pause' } }).catch(() => {});
    await api('/v1/ui/action', { method: 'POST', body: { action: 'start' } }).catch(() => {});
  }
  await refreshCore();
}

function voiceCopy(status: VoiceStatus): VoiceCopy {
  const mode = currentControlMode();
  if (status.state === 'listening' && mode === 'silent') {
    return {
      dot: 'ok',
      chip: 'Silent mode',
      button: 'Pause silent mode',
      body: () => 'Mic & TTS off. Long blink: Yes · Head L/R: Next/Navigate · Head U/D: Scroll.',
    };
  }
  if (status.state === 'listening' && mode === 'wake') {
    return {
      dot: 'ok',
      chip: 'Wake word',
      button: 'Pause listening',
      body: () => 'Say "Hey Keyless" followed by any natural request.',
    };
  }
  return VOICE_COPY[status.state];
}

function updateChrome(): void {
  const copy = voiceCopy(state.status);
  const dot = byId('sidebar-dot');
  if (dot) dot.className = `led ${copy.dot}`;
  const label = byId('sidebar-state');
  if (label) label.textContent = copy.chip;
  const wrap = byId('side-status');
  if (wrap) wrap.title = copy.chip;
}

async function refreshCore(): Promise<void> {
  const [status, gaze, llm] = await Promise.all([
    api<VoiceStatus>('/v1/status').catch(() => state.status),
    api<GazeStatus>('/v1/gaze/status').catch(() => state.gaze),
    api<LlmProviders>('/v1/llm/providers').catch(() => state.llmProviders),
  ]);
  state.status = status;
  state.gaze = gaze;
  state.llmProviders = llm;
  if (gaze?.rig) state.rig = gaze.rig;
  updateChrome();
}

// ---- routes: hash, sidebar, view ---------------------------------------

function routeFromHash(): Route {
  const [view, tab] = location.hash.slice(1).split('/');
  if (view === 'settings') {
    return {
      kind: 'settings',
      pane: { tab: tab && isSettingsTab(tab) ? tab : 'general' },
    };
  }
  return view && isViewKind(view) && view !== 'settings' ? { kind: view } : { kind: 'home' };
}

function sidebarRoute(value: string | undefined): Route | null {
  if (value === 'settings') return { kind: 'settings', pane: { tab: 'general' } };
  return value && isViewKind(value) && value !== 'settings' ? { kind: value } : null;
}

function syncHash(): void {
  const route = state.route;
  const hash =
    route.kind === 'settings' && route.pane.tab !== 'general'
      ? `settings/${route.pane.tab}`
      : route.kind;
  if (location.hash !== `#${hash}`) history.replaceState(null, '', `#${hash}`);
}

function syncSideLinks(kind: ViewKind): void {
  document.querySelectorAll<HTMLElement>('.side-link').forEach((button) => {
    const active = button.dataset.view === kind;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
}

let navSeq = 0;

async function goTo(route: Route): Promise<void> {
  const seq = ++navSeq;
  if (route.kind === 'settings' && state.route.kind !== 'settings') {
    state.deleteState = 'idle';
    state.note = '';
  }
  state.route = route;
  syncHash();
  syncSideLinks(route.kind);
  // Render immediately so switching tabs never blocks on backend probes.
  renderView();

  if (route.kind === 'sessions') {
    await loadSessionsList();
  } else if (route.kind === 'gaze') {
    await refreshCore();
  } else if (route.kind === 'activity') {
    const history = await api<HistoryResponse>('/v1/history?limit=100').catch(() => ({
      actions: [],
    }));
    if (seq !== navSeq) return;
    state.history = history.actions;
  } else if (route.kind === 'debug') {
    const snap = await api<AgentDebugSnapshot>('/v1/debug/agent?limit=100').catch(() => null);
    if (seq !== navSeq) return;
    setDebugSnapshot(snap);
  } else if (route.kind === 'settings') {
    const [config, schema, models, llm] = await Promise.all([
      api<AppConfig>('/v1/config').catch(() => state.config),
      api<ConfigSchema>('/v1/config/schema').catch(() => ({
        schema_version: 1,
        host: state.host,
        settings: state.schema,
      })),
      api<ModelsResponse>('/v1/models').catch(() => null),
      api<LlmProviders>('/v1/llm/providers').catch(() => state.llmProviders),
    ]);
    if (seq !== navSeq) return;
    state.config = config;
    state.host = schema.host;
    state.schema = schema.settings;
    state.models = models ? models.model : state.models;
    state.llmProviders = llm;
    if (
      state.route.kind === 'settings' &&
      state.route.pane.tab === 'llm' &&
      llm &&
      (!state.llmOptions || state.llmOptions.id !== llm.active_id)
    ) {
      void loadLlmOptions(llm.active_id);
    }
  }
  if (seq === navSeq) renderView();
}

function renderView(): void {
  if (state.route.kind !== 'gaze') eyesStop();
  if (state.route.kind !== 'debug') stopDebugStream();
  const root = byId('view-root');
  if (!root) return;
  const route = state.route;
  if (route.kind === 'home') renderHome(root);
  else if (route.kind === 'gaze') renderGaze(root);
  else if (route.kind === 'sessions') renderSessions(root);
  else if (route.kind === 'activity') renderActivity(root);
  else if (route.kind === 'debug') {
    renderDebugView(root);
    startDebugStream(root);
  } else renderSettings(root, route.pane);
}

function initResizeRedraw(): void {
  window.addEventListener('resize', () => {
    if (state.route.kind === 'gaze') eyesDraw();
    if (state.route.kind === 'sessions') drawSessionCanvas();
  });
}

// ---- HOME: one key, one screen ----------------------------------------

function ledRing(lit: number, pulse: number): string {
  let out = '';
  for (let i = 0; i < 28; i += 1) {
    const a = ((-225 + i * (270 / 27)) * Math.PI) / 180;
    const x = (130 + 118 * Math.cos(a)).toFixed(1);
    const y = (130 + 118 * Math.sin(a)).toFixed(1);
    if (i < lit) out += `<circle class="lr-dot lit" cx="${x}" cy="${y}" r="4.4"/>`;
    else if (i < lit + pulse)
      out += `<circle class="lr-dot pulse" style="animation-delay:${((i - lit) * 0.12).toFixed(2)}s" cx="${x}" cy="${y}" r="4.4"/>`;
    else out += `<circle class="lr-dot" cx="${x}" cy="${y}" r="3"/>`;
  }
  return `<svg viewBox="0 0 260 260" aria-hidden="true">${out}</svg>`;
}

function micSvg(off: boolean): string {
  return `<svg class="mic-glyph${off ? ' off' : ''}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/><path class="mic-slash" pathLength="1" d="M4 4l16 16"/></svg>`;
}

interface Glyph {
  name: IconName;
  cls: string;
  label: string;
}

function eyesGlyph(on: boolean, seen: boolean): Glyph | null {
  if (!on) return { name: 'eyeOff', cls: '', label: 'Eyes off' };
  if (!seen) return { name: 'faceMissing', cls: 'warn', label: 'Face not in view' };
  return null;
}

function updateHomeScreen(): void {
  const gaze = state.gaze;
  const prediction = gaze?.prediction ?? null;
  const ring = byId('home-ring');
  const glyph = byId('home-glyph');
  if (!ring || !glyph) return;
  const on = Boolean(gaze?.running);
  const seen = on && Boolean(prediction?.face_detected);
  const width = gaze?.display.width ?? 1920;
  const height = gaze?.display.height ?? 1080;
  ring.toggleAttribute('hidden', !seen);
  if (seen && prediction) {
    const cx = 8 + Math.min(1, Math.max(0, prediction.x / width)) * 364;
    const cy = 8 + Math.min(1, Math.max(0, prediction.y / height)) * 214;
    for (const id of ['home-ring-a', 'home-ring-b']) {
      const circle = byId(id);
      if (!circle) continue;
      circle.setAttribute('cx', cx.toFixed(1));
      circle.setAttribute('cy', cy.toFixed(1));
    }
  }
  const current = eyesGlyph(on, seen);
  const key = current ? current.name : '';
  if (glyph.dataset.key !== key) {
    glyph.dataset.key = key;
    glyph.className = `screen-glyph ${current ? current.cls : ''}`;
    glyph.innerHTML = current ? icon(current.name) : '';
    glyph.title = current ? current.label : '';
  }
}

// Turning Eyes on is also how camera access is asked for: the switch never just fails.
async function cameraReady(): Promise<boolean> {
  const camera = async (): Promise<PermissionStep | undefined> => {
    const setup = await api<PermissionsSetup>('/v1/permissions/setup');
    return setup.steps.find((step) => step.id === 'camera');
  };
  const first = await camera();
  if (!first || first.state === 'granted') return true;
  const asked = await api<PermissionRequestResult>('/v1/permissions/setup/request', {
    method: 'POST',
    body: { id: 'camera' },
  });
  void refreshPermissionGate();
  if (asked.outcome === 'granted') return true;
  if (asked.outcome !== 'prompted') return false;
  for (let attempt = 0; attempt < 60; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    const now = await camera();
    if (!now || now.state === 'granted') return true;
    if (now.state === 'denied') return false;
  }
  return false;
}

async function toggleEyes(): Promise<void> {
  try {
    clearError();
    if (state.gaze?.running) {
      state.gaze = await api<GazeStatus>('/v1/gaze/stop', { method: 'POST', body: {} });
      state.gazeTrail = [];
    } else if (await cameraReady()) {
      state.gaze = await api<GazeStatus>('/v1/gaze/start', {
        method: 'POST',
        body: {
          camera_mode: state.cameraMode,
          min_clicks: 5,
          ridge_alpha: 0.01,
          adapt_clicks: true,
        },
      });
    } else {
      void refreshPermissionGate();
      showError(
        'Camera is off for Keyless',
        'Turn on Keyless under Privacy & Security, Camera, then try again.',
        {
          action: {
            label: 'Open Settings',
            run: () =>
              api('/v1/permissions/setup/request', { method: 'POST', body: { id: 'camera' } }),
          },
        },
      );
    }
    updateChrome();
    renderView();
  } catch (error) {
    showError('Eyes could not turn on', errorMessage(error));
    renderView();
  }
}

function renderHome(root: HTMLElement): void {
  const status = state.status;
  const copy = voiceCopy(status);
  const mode = currentControlMode();
  const gaze = state.gaze;
  const prediction = gaze?.prediction ?? null;
  const listening = status.state === 'listening';
  const eyesOn = Boolean(gaze?.running);
  const seen = eyesOn && Boolean(prediction?.face_detected);
  const glyph = eyesGlyph(eyesOn, seen);

  const modeHint =
    mode === 'silent'
      ? 'Mic & TTS off. Long blink: Yes · Head L/R: Next/Navigate · Head U/D: Scroll.'
      : mode === 'wake'
        ? 'Hands-free wake word. Say "Hey Keyless" then speak naturally.'
        : 'Always listening — speak naturally anytime, no push-to-talk key.';

  const kept = root.querySelector<HTMLButtonElement>('#home-primary');
  root.innerHTML = `
    <div class="home-grid">
      <section class="chassis home-control" aria-label="Hands-free control">
        <div class="home-status-pill">
          <span class="led ${copy.dot}"></span>
          <span>${esc(copy.chip)}</span>
        </div>
        <div class="ring-wrap">${ledRing(listening ? 12 : 0, listening ? 5 : 0)}
          <button id="home-primary" class="big-btn ${listening ? 'on' : 'off'}" type="button" aria-label="${esc(copy.button)}" title="${esc(copy.button)}">${micSvg(!listening)}</button>
        </div>
        <p class="home-subtitle">${esc(modeHint)}</p>
        ${status.state === 'error' ? `<p class="home-error" role="alert">${icon('alert')}<span>${copy.body(status.detail)}</span></p>` : ''}
        <div class="seg-group home-mode-bar" role="radiogroup" aria-label="Control mode">
          <button class="seg-btn ${mode === 'voice' ? 'active' : ''}" type="button" data-home-mode="voice">Voice</button>
          <button class="seg-btn ${mode === 'wake' ? 'active' : ''}" type="button" data-home-mode="wake">Wake word</button>
          <button class="seg-btn ${mode === 'silent' ? 'active' : ''}" type="button" data-home-mode="silent">Silent</button>
        </div>
        <label class="sw eyes-sw" title="Eye tracking">
          ${icon('eye', 'sw-ic')}
          <span class="eyes-sw-label">Eye tracking</span>
          <input id="home-eyes" type="checkbox" role="switch" aria-label="Eye tracking" ${eyesOn ? 'checked' : ''}><span class="trk"></span>
        </label>
      </section>
      <section class="oled home-screen" aria-label="Where you are looking">
        <div class="home-screen-head">
          <span class="eyebrow">Live gaze preview</span>
          <span class="telemetry">${seen ? 'Tracking' : eyesOn ? 'Looking for face' : 'Eyes off'}</span>
        </div>
        <svg id="home-screen" viewBox="0 0 380 230" width="100%" role="img" aria-label="Your screen. A green ring marks where you are looking.">
          <rect x="8" y="8" width="364" height="214" rx="12" fill="#0d1117" stroke="rgba(255,255,255,0.08)"/>
          <rect x="8" y="8" width="364" height="26" rx="12" fill="#161c24"/>
          <rect x="24" y="56" width="300" height="8" rx="4" fill="#1f2733"/><rect x="24" y="74" width="250" height="8" rx="4" fill="#1f2733"/><rect x="24" y="92" width="280" height="8" rx="4" fill="#1f2733"/>
          <rect x="24" y="150" width="90" height="38" rx="9" fill="#18202a"/><rect x="128" y="150" width="110" height="38" rx="9" fill="#18202a"/><rect x="252" y="150" width="100" height="38" rx="9" fill="#18202a"/>
          <g id="home-ring" ${seen ? '' : 'hidden'}>
            <circle id="home-ring-a" cx="190" cy="115" r="22" fill="none" stroke="#34d399" stroke-width="3"/>
            <circle id="home-ring-b" cx="190" cy="115" r="30" fill="none" stroke="#34d399" stroke-width="1.5" opacity=".4"/>
          </g>
        </svg>
        <div id="home-glyph" class="screen-glyph ${glyph ? glyph.cls : ''}" data-key="${glyph ? glyph.name : ''}" title="${glyph ? glyph.label : ''}">${glyph ? icon(glyph.name) : ''}</div>
      </section>
    </div>
    `;
  let primary = query<HTMLButtonElement>(root, '#home-primary');
  if (primary && kept) {
    const next = primary;
    next.replaceWith(kept);
    void kept.offsetWidth;
    kept.className = next.className;
    kept.title = next.title;
    kept.setAttribute('aria-label', next.getAttribute('aria-label') ?? '');
    kept.querySelector('svg')?.setAttribute('class', next.querySelector('svg')?.getAttribute('class') ?? '');
    primary = kept;
  }
  if (primary && !primary.dataset.bound) {
    primary.dataset.bound = '1';
    primary.addEventListener('click', () => {
      void toggleListening();
    });
  }
  root.querySelectorAll<HTMLButtonElement>('[data-home-mode]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const m = btn.dataset.homeMode as HandsFreeMode | undefined;
      if (!m || m === currentControlMode()) return;
      try {
        clearError();
        await setControlMode(m);
        renderView();
      } catch (err) {
        showError('Could not switch mode', errorMessage(err));
      }
    });
  });
  query<HTMLInputElement>(root, '#home-eyes')?.addEventListener('change', () => {
    void toggleEyes();
  });
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) eyesStop();
  else if (state.route.kind === 'gaze') eyesStart();
});

// ---- EYES: one live preview, one switch, a short list ------------------

function renderGaze(root: HTMLElement): void {
  renderEyes(root, { state, api, toggleEyes, clearError });
  eyesStart();
}

// ---- SESSIONS WORKBENCH ------------------------------------------------

async function loadSessionsList(): Promise<void> {
  const [list, recall] = await Promise.all([
    api<SessionList>('/v1/sessions').catch(() => ({ sessions_dir: '', sessions: [] })),
    api<RecallSummary>('/v1/sessions/recall').catch(() => null),
  ]);
  state.sessions = list.sessions;
  state.recall = recall;
  updateChrome();
  const first = state.sessions[0];
  if (!first) {
    state.selection = { kind: 'none' };
    return;
  }
  const current = state.selection;
  const keptId = current.kind === 'session' ? current.sessionId : null;
  const sessionId =
    keptId && state.sessions.some((session) => session.session_id === keptId)
      ? keptId
      : first.session_id;
  state.selection = { kind: 'session', sessionId, detail: null, eventIndex: 0 };
  await loadSessionDetail(sessionId);
}

async function loadSessionDetail(sessionId: string): Promise<void> {
  const detail = await api<SessionDetail>(`/v1/sessions/${encodeURIComponent(sessionId)}`).catch(
    () => null,
  );
  state.selection = { kind: 'session', sessionId, detail, eventIndex: 0 };
}

interface SessionEventRow {
  idx: number;
  ev: SessionEvent;
  covered: boolean;
}

function filteredSessionEvents(): SessionEventRow[] {
  const selection = state.selection;
  const events = selection.kind === 'session' ? (selection.detail?.events ?? []) : [];
  const rows: SessionEventRow[] = [];
  events.forEach((ev, idx) => {
    const interaction = ev.interaction ?? {};
    const kind = interaction.kind ?? 'frame';
    const mouse = interaction.mouse ?? null;
    const candidates = ev.screen?.candidates ?? [];
    const covered = Boolean(
      mouse &&
        candidates.some(
          (candidate) =>
            mouse[0] >= candidate.bbox[0] &&
            mouse[0] <= candidate.bbox[0] + candidate.bbox[2] &&
            mouse[1] >= candidate.bbox[1] &&
            mouse[1] <= candidate.bbox[1] + candidate.bbox[3],
        ),
    );
    if (state.eventFilter === 'clicks' && kind !== 'click') return;
    if (state.eventFilter === 'missed' && (kind !== 'click' || covered)) return;
    if (state.eventFilter === 'rejected' && interaction.accepted !== false) return;
    rows.push({ idx, ev, covered });
  });
  return rows;
}

function activeEventRow(rows: SessionEventRow[]): SessionEventRow | null {
  const selection = state.selection;
  if (selection.kind !== 'session') return null;
  return rows[Math.min(selection.eventIndex, rows.length - 1)] ?? null;
}

function setEventIndex(index: number): void {
  const selection = state.selection;
  if (selection.kind !== 'session') return;
  state.selection = { ...selection, eventIndex: index };
}

function fmtMetric(value: number | null | undefined): string {
  return value == null ? 'n/a' : Number(value).toFixed(3);
}

function renderSessions(root: HTMLElement): void {
  const recall = state.recall ?? EMPTY_RECALL;
  const rows = filteredSessionEvents();
  const selection = state.selection;
  const position =
    selection.kind === 'session' ? Math.min(selection.eventIndex, Math.max(0, rows.length - 1)) : 0;
  const activeRow = rows[position] ?? null;
  const activeEvent = activeRow ? activeRow.ev : null;
  const interaction = activeEvent?.interaction ?? {};
  const screen = activeEvent?.screen ?? {};
  const selectedId = selection.kind === 'session' ? selection.sessionId : null;
  const metrics = selection.kind === 'session' ? selection.detail?.metrics : undefined;

  root.innerHTML = `
    <div class="viewport-bar">
      <div class="row-gap">
        <strong>Recall</strong>
        <span class="badge ${recall.gate_met ? 'ok' : recall.clicks > 0 ? 'warn' : ''}">
          ${recall.overall_recall != null ? `${(recall.overall_recall * 100).toFixed(1)}% (${recall.hits}/${recall.clicks})` : 'No data'}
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
            <button id="sess-del-btn" class="btn btn-sm" type="button" ${selectedId ? '' : 'disabled'}>Delete</button>
          </div>
        </div>
        <div class="list-scroll">
          ${state.sessions.map((session) => `
            <button class="list-item ${session.session_id === selectedId ? 'selected' : ''}" data-sid="${esc(session.session_id)}" type="button">
              <strong style="font-family:var(--or-font-mono);font-size:0.76rem;">${esc(session.session_id.slice(0, 14))}</strong>
              <span class="telemetry">${session.click_count} clicks (${session.recall != null ? `${Math.round(session.recall * 100)}%` : '--'})</span>
              <span class="telemetry">${esc(session.apps.slice(0, 2).join(', ') || 'no apps')}</span>
            </button>
          `).join('') || '<span class="muted" style="padding:12px;">No sessions</span>'}
        </div>
      </div>
      <div class="sessions-col" style="background:var(--or-bg);">
        <div class="viewport-bar">
          <strong>Inspector</strong>
          <span class="telemetry">${activeRow ? `#${activeRow.idx} | ${esc(screen.app ?? 'unknown')} | ${(screen.candidates ?? []).length} boxes` : 'No event'}</span>
        </div>
        <div class="viewport-stage">
          <div class="viewport-canvas-wrap"><canvas id="session-canvas" style="cursor:crosshair;"></canvas></div>
        </div>
        <div class="telemetry-strip">
          <div class="telemetry-cell"><span class="telemetry">top1</span><span class="telemetry">${fmtMetric(metrics?.top1)}</span></div>
          <div class="telemetry-cell"><span class="telemetry">baseline_top1</span><span class="telemetry">${fmtMetric(metrics?.baseline_top1)}</span></div>
          <div class="telemetry-cell"><span class="telemetry">hit@50px</span><span class="telemetry">${fmtMetric(metrics?.['hit@50px'])}</span></div>
          <div class="telemetry-cell"><span class="telemetry">recall@3</span><span class="telemetry">${fmtMetric(metrics?.['candidate_recall@3'])}</span></div>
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
            const it = row.ev.interaction ?? {};
            const tag = it.accepted === true ? 'OK' : it.accepted === false ? 'REJ' : 'NEW';
            const hit = it.kind === 'click' ? (row.covered ? ' [HIT]' : ' [MISS]') : '';
            return `<button class="list-item ${pos === position ? 'selected' : ''}" data-pos="${pos}" type="button"><span class="telemetry">#${String(row.idx).padStart(3, '0')} ${esc(it.kind ?? 'frame')} ${tag}${hit}</span></button>`;
          }).join('') || '<span class="muted" style="padding:12px;">No events</span>'}
        </div>
        <div class="panel-section" style="border-top:1px solid var(--or-border-soft);padding:14px;">
          <div class="telemetry">Target: ${esc(interaction.target ?? 'none')}</div>
          <div class="telemetry">Accepted: ${esc(String(interaction.accepted))}</div>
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

  query<HTMLButtonElement>(root, '#sess-sample-btn')?.addEventListener('click', async () => {
    await api('/v1/sessions/sample', { method: 'POST', body: {} });
    await loadSessionsList();
    renderSessions(root);
  });
  query<HTMLButtonElement>(root, '#sess-export-btn')?.addEventListener('click', async () => {
    try {
      const res = await api<SessionExport>('/v1/sessions/export', { method: 'POST', body: {} });
      showError(
        'Exported session-level split',
        `Saved train/val/test JSONL files to ${res.out_dir}`,
        { command: res.out_dir },
      );
    } catch (error) {
      showError('Export failed', errorMessage(error));
    }
  });
  query<HTMLButtonElement>(root, '#sess-del-btn')?.addEventListener('click', async () => {
    if (!selectedId || !confirm(`Delete session ${selectedId}?`)) return;
    await api(`/v1/sessions/${encodeURIComponent(selectedId)}`, { method: 'DELETE' });
    state.selection = { kind: 'none' };
    await loadSessionsList();
    renderSessions(root);
  });
  root.querySelectorAll<HTMLButtonElement>('[data-sid]').forEach((button) => {
    button.addEventListener('click', async () => {
      const sessionId = button.dataset.sid;
      if (!sessionId) return;
      await loadSessionDetail(sessionId);
      renderSessions(root);
    });
  });
  query<HTMLSelectElement>(root, '#sess-filter')?.addEventListener('change', (event) => {
    const target = event.target;
    if (!(target instanceof HTMLSelectElement) || !isEventFilter(target.value)) return;
    state.eventFilter = target.value;
    setEventIndex(0);
    renderSessions(root);
  });
  root.querySelectorAll<HTMLButtonElement>('[data-pos]').forEach((button) => {
    button.addEventListener('click', () => {
      setEventIndex(Number(button.dataset.pos));
      renderSessions(root);
    });
  });
  if (activeRow) {
    query<HTMLButtonElement>(root, '#ev-accept-btn')?.addEventListener('click', () => {
      void patchCurrentEvent({ accepted: true });
    });
    query<HTMLButtonElement>(root, '#ev-reject-btn')?.addEventListener('click', () => {
      void patchCurrentEvent({ accepted: false });
    });
    query<HTMLButtonElement>(root, '#ev-clear-btn')?.addEventListener('click', () => {
      void patchCurrentEvent({ target: null });
    });
    query<HTMLButtonElement>(root, '#ev-del-btn')?.addEventListener('click', () => {
      void deleteCurrentEvent();
    });
  }
  drawSessionCanvas();
}

let lastSessionCoordSize: SamplePoint = [1280, 720];

function drawSessionCanvas(): void {
  const canvas = byId('session-canvas');
  if (!(canvas instanceof HTMLCanvasElement)) return;
  const rows = filteredSessionEvents();
  const activeRow = activeEventRow(rows);
  const event = activeRow ? activeRow.ev : null;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * dpr);
  canvas.height = Math.floor(rect.height * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.scale(dpr, dpr);
  const style = getComputedStyle(document.documentElement);
  const read = (name: string): string => style.getPropertyValue(name).trim();
  const elevated = read('--or-surface-elevated');
  const border = read('--or-border');
  const muted = read('--or-text-muted');
  const ok = read('--or-positive');
  const err = read('--or-negative');
  const warn = read('--or-warning');
  ctx.clearRect(0, 0, rect.width, rect.height);
  if (!event) {
    ctx.fillStyle = muted;
    ctx.font = '600 12px "MesloLGS Nerd Font Mono", monospace';
    ctx.textAlign = 'center';
    ctx.fillText('SELECT AN EVENT TO INSPECT CANDIDATES', rect.width / 2, rect.height / 2);
    return;
  }
  const screen = event.screen ?? {};
  const candidates = screen.candidates ?? [];
  const interaction = event.interaction ?? {};
  const prediction = event.prediction ?? {};

  const renderOverlays = (width: number, height: number): void => {
    lastSessionCoordSize = [width, height];
    const sx = rect.width / Math.max(1, width);
    const sy = rect.height / Math.max(1, height);
    for (const candidate of candidates) {
      const box = candidate.bbox;
      const isTarget = Boolean(interaction.target) && candidate.id === interaction.target;
      ctx.strokeStyle = isTarget ? ok : muted;
      ctx.lineWidth = isTarget ? 2 : 1;
      ctx.fillStyle = isTarget ? 'rgba(67, 183, 119, 0.2)' : 'rgba(130, 125, 118, 0.08)';
      ctx.fillRect(box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy);
      ctx.strokeRect(box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy);
    }
    if (prediction.pixel) {
      ctx.strokeStyle = warn;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(prediction.pixel[0] * sx, prediction.pixel[1] * sy, 7, 0, Math.PI * 2);
      ctx.stroke();
    }
    if (interaction.mouse) {
      const mx = interaction.mouse[0] * sx;
      const my = interaction.mouse[1] * sy;
      ctx.strokeStyle = activeRow?.covered ? ok : err;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(mx - 9, my);
      ctx.lineTo(mx + 9, my);
      ctx.moveTo(mx, my - 9);
      ctx.lineTo(mx, my + 9);
      ctx.stroke();
    }
  };

  const selection = state.selection;
  if (screen.screenshot && selection.kind === 'session') {
    const sessionId = selection.sessionId;
    const image = new Image();
    image.onload = () => {
      ctx.drawImage(image, 0, 0, rect.width, rect.height);
      renderOverlays(image.naturalWidth || 1920, image.naturalHeight || 1080);
    };
    image.onerror = () => {
      ctx.fillStyle = elevated;
      ctx.fillRect(0, 0, rect.width, rect.height);
      renderOverlays(1280, 720);
    };
    image.src = `/v1/sessions/${encodeURIComponent(sessionId)}/blobs/${encodeURIComponent(screen.screenshot)}.png`;
  } else {
    let width = 1280;
    let height = 720;
    for (const candidate of candidates) {
      width = Math.max(width, candidate.bbox[0] + candidate.bbox[2] + 40);
      height = Math.max(height, candidate.bbox[1] + candidate.bbox[3] + 40);
    }
    if (interaction.mouse) {
      width = Math.max(width, interaction.mouse[0] + 60);
      height = Math.max(height, interaction.mouse[1] + 60);
    }
    ctx.fillStyle = elevated;
    ctx.fillRect(0, 0, rect.width, rect.height);
    ctx.strokeStyle = border;
    ctx.strokeRect(0.5, 0.5, rect.width - 1, rect.height - 1);
    renderOverlays(width, height);
  }
  canvas.onclick = (click: MouseEvent) => {
    const bounds = canvas.getBoundingClientRect();
    const x = ((click.clientX - bounds.left) / Math.max(1, bounds.width)) * lastSessionCoordSize[0];
    const y = ((click.clientY - bounds.top) / Math.max(1, bounds.height)) * lastSessionCoordSize[1];
    const hits = candidates.filter(
      (candidate) =>
        x >= candidate.bbox[0] &&
        x <= candidate.bbox[0] + candidate.bbox[2] &&
        y >= candidate.bbox[1] &&
        y <= candidate.bbox[1] + candidate.bbox[3],
    );
    if (!hits.length) return;
    hits.sort((a, b) => a.bbox[2] * a.bbox[3] - b.bbox[2] * b.bbox[3]);
    void patchCurrentEvent({ target: hits[0].id, accepted: true });
  };
}

async function patchCurrentEvent(patch: SessionPatch): Promise<void> {
  const row = activeEventRow(filteredSessionEvents());
  const selection = state.selection;
  if (!row || selection.kind !== 'session') return;
  try {
    await api(`/v1/sessions/${encodeURIComponent(selection.sessionId)}/events/${row.idx}`, {
      method: 'PATCH',
      body: patch,
    });
    await loadSessionDetail(selection.sessionId);
    state.recall = await api<RecallSummary>('/v1/sessions/recall').catch(() => state.recall);
    updateChrome();
    renderView();
  } catch (error) {
    showError('Could not update event', errorMessage(error));
  }
}

async function deleteCurrentEvent(): Promise<void> {
  const row = activeEventRow(filteredSessionEvents());
  const selection = state.selection;
  if (!row || selection.kind !== 'session') return;
  try {
    await api(`/v1/sessions/${encodeURIComponent(selection.sessionId)}/events/${row.idx}`, {
      method: 'DELETE',
    });
    await loadSessionDetail(selection.sessionId);
    state.recall = await api<RecallSummary>('/v1/sessions/recall').catch(() => state.recall);
    updateChrome();
    renderView();
  } catch (error) {
    showError('Could not delete event', errorMessage(error));
  }
}

// ---- ACTIVITY VIEW -----------------------------------------------------

async function loadCommands(): Promise<void> {
  if (state.commands) return;
  const res = await api<CommandsResponse>('/v1/commands').catch(() => null);
  state.commands = res?.categories ?? [];
  if (state.route.kind === 'settings' && state.route.pane.tab === 'commands') renderView();
}

function renderCommandsPane(): string {
  if (!state.commands) {
    void loadCommands();
    return '';
  }
  return state.commands
    .map(
      (cat) => `
      <section class="settings-card">
        <h2 class="h-serif">${esc(cat.title)}</h2>
        ${(cat.commands || [])
          .map(
            (cmd) =>
              `<div class="field-row"><div class="field-label"><strong>${esc(cmd.phrase)}</strong><small>${esc(cmd.description || '')}</small></div></div>`,
          )
          .join('')}
      </section>`,
    )
    .join('');
}

function watchActivity(): void {
  if (state.activityTimer !== null) return;
  state.activityTimer = window.setInterval(() => {
    if (state.route.kind !== 'activity') {
      if (state.activityTimer !== null) {
        clearInterval(state.activityTimer);
        state.activityTimer = null;
        state.activityLimit = 25;
      }
      return;
    }
    if (document.hidden) return;
    void api<HistoryResponse>('/v1/history?limit=100')
      .then((hist) => {
        if (state.route.kind !== 'activity') return;
        const next = hist.actions || [];
        if (next[0]?.id === state.history[0]?.id && next.length === state.history.length) return;
        state.history = next;
        renderView();
      })
      .catch(() => {});
  }, 1500);
}

function renderActivity(root: HTMLElement): void {
  const items = state.history;
  root.innerHTML = `
    <section class="oled" aria-label="Activity">
      ${
        items.length
          ? renderTrace(items, { open: state.activityOpen, limit: state.activityLimit })
          : '<div class="muted" style="padding:48px 0;text-align:center">No activity yet</div>'
      }
    </section>
  `;
  bindTrace(root, state.activityOpen, () => {
    state.activityLimit += 25;
    renderView();
  });
  watchActivity();
}

// ---- simplified Settings (General / AI / Commands) ---------------------

function setRow(label: string, help: string, control: string): string {
  return `<div class="field-row"${help ? ` title="${esc(help)}"` : ''}><div class="field-label"><strong>${esc(label)}</strong></div>${control}</div>`;
}

function setSwitch(key: string, label: string): string {
  const on = Boolean(state.config[key]);
  return `<label class="sw" title="${esc(label)}"><input type="checkbox" role="switch" aria-label="${esc(label)}" data-setting-key="${esc(key)}" data-setting-type="bool" ${on ? 'checked' : ''}><span class="trk"></span></label>`;
}


async function loadLlmOptions(presetId: string, { force = false }: { force?: boolean } = {}): Promise<void> {
  if (!presetId) return;
  state.llmOptionsLoading = true;
  if (state.route.kind === 'settings' && state.route.pane.tab === 'llm') renderView();
  try {
    state.llmOptions = await api<LlmOptions>(
      `/v1/llm/options?id=${encodeURIComponent(presetId)}${force ? '&force=1' : ''}`,
    );
  } catch (err) {
    state.llmOptions = {
      id: presetId,
      models: [],
      efforts: [],
      current_model: '',
      current_effort: '',
      error: errorMessage(err),
    };
  } finally {
    state.llmOptionsLoading = false;
    if (state.route.kind === 'settings' && state.route.pane.tab === 'llm') renderView();
  }
}

function renderLlmSettingsPane(): string {
  const llm = state.llmProviders ?? {
    active_id: 'auto',
    active_model: '',
    active_effort: 'low',
    active_preset: 'openai',
    keyring_available: true,
    recommended_id: 'water',
    providers: [],
    presets: [],
  };
  const providers = llm.providers || [];
  const activeProv = providers.find((p) => p.id === llm.active_id);
  const opts = state.llmOptions && state.llmOptions.id === llm.active_id ? state.llmOptions : null;
  const models = opts?.models ?? [];
  const efforts =
    opts?.efforts && opts.efforts.length
      ? opts.efforts
      : [
          { value: 'low', name: 'Low' },
          { value: 'medium', name: 'Medium' },
          { value: 'high', name: 'High' },
        ];
  const curModel = llm.active_model || opts?.current_model || '';
  const curEffort = llm.active_effort || opts?.current_effort || 'low';
  const hasCurInList = Boolean(curModel && models.some((m) => m.value === curModel));
  const needsKey = Boolean(activeProv?.needs_api_key || llm.active_id === 'gemini');
  const hasKey = Boolean(activeProv?.has_api_key);
  const keyAvail = llm.keyring_available !== false;

  let modelControl = '';
  if (state.llmOptionsLoading) {
    modelControl = '<span class="telemetry">Loading models…</span>';
  } else {
    const selectHtml = models.length
      ? `<select id="llm-model-select" aria-label="Model" style="min-width:240px;">
          ${!curModel ? '<option value="" selected>Provider default</option>' : ''}
          ${curModel && !hasCurInList ? `<option value="${esc(curModel)}" selected>${esc(curModel)} (custom)</option>` : ''}
          ${models.map((m) => `<option value="${esc(m.value)}" ${m.value === curModel ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}
        </select>`
      : '';
    modelControl = `
      ${selectHtml}
      <input id="llm-model-custom" type="text" aria-label="Custom model ID" placeholder="Or type model ID (e.g. OhRats/Qwen3.5-9B-Water)" value="${esc(curModel)}" style="min-width:220px;">
      <button id="llm-model-save" class="btn btn-sm" type="button">Apply</button>
    `;
  }

  const presetRow =
    llm.active_id === 'openai_compat' && (llm.presets?.length ?? 0) > 0
      ? `<div class="field-row">
          <div class="field-label"><strong>API preset</strong><small>Endpoint compatible with OpenAI chat completions.</small></div>
          <select id="llm-preset-select" aria-label="API preset" style="min-width:220px;">
            ${(llm.presets || []).map((pr) => `<option value="${esc(pr.id)}" ${pr.id === llm.active_preset ? 'selected' : ''}>${esc(pr.name)}</option>`).join('')}
          </select>
        </div>`
      : '';

  const apiKeyRow = needsKey
    ? `<div class="field-row">
        <div class="field-label">
          <strong>API key</strong>
          <small>${hasKey ? 'Stored in your OS keychain (or environment). Enter a new key to replace it.' : 'Stored securely in your OS keychain — never written to settings.json.'}</small>
        </div>
        <div class="row-gap">
          ${hasKey ? '<span class="badge ok">Saved</span>' : ''}
          <input id="llm-api-key" type="password" autocomplete="off" aria-label="API key" placeholder="${keyAvail ? 'Paste API key…' : 'OS keychain unavailable'}" ${keyAvail ? '' : 'disabled'} style="min-width:220px;">
          <button id="llm-save-key" class="btn btn-primary btn-sm" type="button" ${keyAvail ? '' : 'disabled'}>Save key</button>
        </div>
      </div>`
    : '';

  return `
    <section class="settings-card">
      <h2 class="h-serif">AI Provider</h2>
      <div class="provider-grid">
        <button class="provider-card ${llm.active_id === 'auto' ? 'selected' : ''}" data-llm-select="auto" type="button">
          <div class="provider-card-head"><strong>Automatic</strong></div>
          <small>Best available provider.</small>
        </button>
        ${providers
          .map(
            (p) => `
          <button class="provider-card ${p.id === llm.active_id ? 'selected' : ''}" data-llm-select="${esc(p.id)}" type="button">
            <div class="provider-card-head">
              <strong>${esc(p.name)}</strong>
              ${p.ready ? `<span class="setup-ok" title="Ready" aria-label="Ready">${icon('check')}</span>` : ''}
            </div>
            <small>${esc(p.description)}</small>
          </button>
        `,
          )
          .join('')}
      </div>
      ${presetRow}
      ${apiKeyRow}
      <div class="field-row" title="Pin the exact model used for natural-language routing.">
        <div class="field-label"><strong>Model</strong><small>Pick a detected model or enter any exact model ID.</small></div>
        <div class="row-gap">
          ${modelControl}
          <button id="llm-refresh-models" class="icon-key" type="button" aria-label="Refresh models" title="Refresh models" ${state.llmOptionsLoading ? 'disabled aria-busy="true"' : ''}>${icon('reset')}</button>
        </div>
      </div>
      ${opts?.error ? `<p class="telemetry">${esc(opts.error)}</p>` : ''}
      <div class="field-row" title="Deeper reasoning is slower.">
        <div class="field-label"><strong>Reasoning effort</strong></div>
        <div class="seg-group">
          ${efforts
            .map(
              (ef) => `
            <button class="seg-btn ${ef.value === curEffort ? 'active' : ''}" data-llm-effort="${esc(ef.value)}" type="button" aria-pressed="${ef.value === curEffort}">
              ${esc(ef.name)}
            </button>
          `,
            )
            .join('')}
        </div>
      </div>
    </section>
  `;
}

function renderSettings(root: HTMLElement, pane: SettingsPane): void {
  const tab = pane.tab;
  const tabsHtml = `
    <div class="seg-group" role="tablist" aria-label="Settings sections" style="align-self:flex-start">
      ${SETTINGS_TABS.map(
        (t) =>
          `<button class="seg-btn ${tab === t.id ? 'active' : ''}" role="tab" aria-selected="${tab === t.id}" data-set-tab="${esc(t.id)}" type="button">${esc(t.label)}</button>`,
      ).join('')}
    </div>
  `;

  let bodyHtml = '';
  if (tab === 'llm') {
    bodyHtml = renderLlmSettingsPane();
  } else if (tab === 'commands') {
    bodyHtml = renderCommandsPane();
  } else {
    const mode = currentControlMode();
    const model = state.models;
    bodyHtml = `
      <section class="settings-card">
        <h2 class="h-serif">Hands-free Control</h2>
        ${setRow(
          'Mode',
          '100% hands-free — no push-to-talk key needed. Switch between always-on voice, wake word, or public silent mode.',
          `<fieldset class="seg" style="min-width:0"><legend style="position:absolute;left:-9999px">Control mode</legend>
            <label><input type="radio" name="listen" value="voice" ${mode === 'voice' ? 'checked' : ''}><span>Voice</span></label>
            <label><input type="radio" name="listen" value="wake" ${mode === 'wake' ? 'checked' : ''}><span>Wake word</span></label>
            <label><input type="radio" name="listen" value="silent" ${mode === 'silent' ? 'checked' : ''}><span>Silent</span></label></fieldset>`,
        )}
        ${mode === 'silent' ? setRow('Head angles', 'Head L: Next · Head R: Navigate · Head U/D: Scroll.', setSwitch('head_gestures_enabled', 'Head angles')) : ''}
        ${setRow('Click sounds', 'Subtle earcon when listening starts and stops.', setSwitch('sound_effects', 'Click sounds'))}
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Speech &amp; Setup</h2>
        <div class="field-row" title="${esc(model?.name || 'Parakeet unified offline speech')}">
          <div class="field-label"><strong>Offline speech model</strong><small>Runs privately on your machine.</small></div>
          ${model?.ready ? `<span class="badge ok">Ready</span>` : '<button id="set-dl-model" class="btn btn-primary btn-sm" type="button">Download</button>'}
        </div>
        ${setRow('Setup wizard', 'Revisit mode choice, system permissions, and AI setup.', '<button id="set-run-setup" class="btn btn-sm" type="button">Run setup</button>')}
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Privacy</h2>
        ${setRow('Save clicks', 'Stores click positions and screen outlines locally on this computer.', setSwitch('gaze_collect_enabled', 'Save clicks to improve accuracy'))}
        ${setRow(
          'History',
          'Removes every action from Activity. This cannot be undone.',
          state.deleteState === 'confirm'
            ? '<span class="row-gap"><button id="set-del-yes" class="btn btn-danger btn-sm" type="button">Delete</button><button id="set-del-no" class="btn btn-sm" type="button">Cancel</button></span>'
            : '<button id="set-del" class="btn btn-sm" type="button">Delete</button>',
        )}
        ${state.note ? `<p class="telemetry" style="margin:4px 0 0">${esc(state.note)}</p>` : ''}
      </section>
    `;
  }

  root.innerHTML = `
    <div class="settings-pane" aria-label="Settings">
      ${tabsHtml}
      ${bodyHtml}
    </div>
  `;

  root.querySelectorAll<HTMLButtonElement>('[data-set-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = btn.dataset.setTab ?? 'general';
      const nextTab: SettingsTab = isSettingsTab(next) ? next : 'general';
      state.route = { kind: 'settings', pane: { tab: nextTab } };
      syncHash();
      renderSettings(root, { tab: nextTab });
      if (nextTab === 'llm' && state.llmProviders) {
        const aid = state.llmProviders.active_id;
        if (!state.llmOptions || state.llmOptions.id !== aid) void loadLlmOptions(aid);
      }
    });
  });

  if (tab === 'llm') {
    if (
      state.llmProviders &&
      (!state.llmOptions || state.llmOptions.id !== state.llmProviders.active_id) &&
      !state.llmOptionsLoading
    ) {
      void loadLlmOptions(state.llmProviders.active_id);
    }
    root.querySelectorAll<HTMLButtonElement>('[data-llm-select]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          clearError();
          const res = await api<LlmProviders & { config?: AppConfig }>('/v1/llm/select', {
            method: 'POST',
            body: { id: btn.dataset.llmSelect },
          });
          state.llmProviders = res;
          if (res.config) state.config = res.config;
          renderSettings(root, pane);
          void loadLlmOptions(res.active_id);
        } catch (err) {
          showError('Could not switch AI provider', errorMessage(err));
        }
      });
    });
    const modelSel = query<HTMLSelectElement | HTMLInputElement>(root, '#llm-model-select');
    if (modelSel) {
      modelSel.addEventListener('change', async () => {
        try {
          clearError();
          const res = await api<LlmProviders & { config?: AppConfig }>('/v1/llm/configure', {
            method: 'POST',
            body: { model: modelSel.value },
          });
          state.llmProviders = res;
          if (res.config) state.config = res.config;
          renderSettings(root, pane);
        } catch (err) {
          showError('Could not set model', errorMessage(err));
        }
      });
    }
    root.querySelectorAll<HTMLButtonElement>('[data-llm-effort]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          clearError();
          const res = await api<LlmProviders & { config?: AppConfig }>('/v1/llm/configure', {
            method: 'POST',
            body: { reasoning_effort: btn.dataset.llmEffort },
          });
          state.llmProviders = res;
          if (res.config) state.config = res.config;
          renderSettings(root, pane);
        } catch (err) {
          showError('Could not set reasoning effort', errorMessage(err));
        }
      });
    });
    const customInput = query<HTMLInputElement>(root, '#llm-model-custom');
    const applyCustomModel = async (): Promise<void> => {
      const val = (customInput?.value ?? '').trim();
      if (!val) return;
      try {
        clearError();
        const res = await api<LlmProviders & { config?: AppConfig }>('/v1/llm/configure', {
          method: 'POST',
          body: { model: val },
        });
        state.llmProviders = res;
        if (res.config) state.config = res.config;
        renderSettings(root, pane);
      } catch (err) {
        showError('Could not set model', errorMessage(err));
      }
    };
    query<HTMLButtonElement>(root, '#llm-model-save')?.addEventListener('click', () => void applyCustomModel());
    customInput?.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        void applyCustomModel();
      }
    });
    const presetSel = query<HTMLSelectElement>(root, '#llm-preset-select');
    presetSel?.addEventListener('change', async () => {
      try {
        clearError();
        const res = await api<LlmProviders & { config?: AppConfig }>('/v1/llm/configure', {
          method: 'POST',
          body: { preset: presetSel.value },
        });
        state.llmProviders = res;
        if (res.config) state.config = res.config;
        renderSettings(root, pane);
        void loadLlmOptions(res.active_id, { force: true });
      } catch (err) {
        showError('Could not switch API preset', errorMessage(err));
      }
    });
    const keyInput = query<HTMLInputElement>(root, '#llm-api-key');
    const saveKeyBtn = query<HTMLButtonElement>(root, '#llm-save-key');
    const saveApiKey = async (): Promise<void> => {
      const key = (keyInput?.value ?? '').trim();
      if (!key) return;
      try {
        clearError();
        if (saveKeyBtn) saveKeyBtn.disabled = true;
        const res = await api<LlmProviders & { config?: AppConfig }>('/v1/llm/configure', {
          method: 'POST',
          body: { api_key: key },
        });
        state.llmProviders = res;
        if (res.config) state.config = res.config;
        state.note = 'API key saved in OS keychain.';
        renderSettings(root, pane);
        void loadLlmOptions(res.active_id, { force: true });
      } catch (err) {
        showError('Could not save API key', errorMessage(err));
      } finally {
        if (saveKeyBtn) saveKeyBtn.disabled = false;
      }
    };
    saveKeyBtn?.addEventListener('click', () => void saveApiKey());
    keyInput?.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        void saveApiKey();
      }
    });
    const refBtn = query<HTMLButtonElement>(root, '#llm-refresh-models');
    if (refBtn && state.llmProviders) {
      const aid = state.llmProviders.active_id;
      refBtn.addEventListener('click', () => void loadLlmOptions(aid, { force: true }));
    }
  } else if (tab === 'general') {
    root.querySelectorAll<HTMLInputElement>('input[name="listen"]').forEach((el) =>
      el.addEventListener('change', async () => {
        try {
          clearError();
          await setControlMode(el.value as HandsFreeMode);
          renderSettings(root, pane);
        } catch (err) {
          showError('Could not change control mode', errorMessage(err));
        }
      }),
    );
    query<HTMLButtonElement>(root, '#set-run-setup')?.addEventListener('click', () => {
      void onboarding.open({ reset: true });
    });
    query<HTMLButtonElement>(root, '#set-del')?.addEventListener('click', () => {
      state.deleteState = 'confirm';
      state.note = '';
      renderSettings(root, pane);
    });
    query<HTMLButtonElement>(root, '#set-del-no')?.addEventListener('click', () => {
      state.deleteState = 'idle';
      renderSettings(root, pane);
    });
    query<HTMLButtonElement>(root, '#set-del-yes')?.addEventListener('click', async () => {
      try {
        clearError();
        await api('/v1/history/clear', { method: 'POST', body: {} });
        state.history = [];
        state.deleteState = 'deleted';
        state.note = 'History deleted.';
        renderSettings(root, pane);
      } catch (err) {
        showError('Could not delete history', errorMessage(err));
      }
    });
    query<HTMLButtonElement>(root, '#set-dl-model')?.addEventListener('click', async () => {
      await api('/v1/ui/action', { method: 'POST', body: { action: 'models_download' } });
      await goTo({ kind: 'settings', pane: { tab: 'general' } });
    });
    root.querySelectorAll<HTMLInputElement | HTMLSelectElement>('[data-setting-key]').forEach((el) =>
      el.addEventListener('change', async () => {
        const key = el.dataset.settingKey ?? '';
        const val: ConfigValue =
          el.dataset.settingType === 'bool' && el instanceof HTMLInputElement ? el.checked : el.value;
        try {
          clearError();
          const res = await api<UiActionResult>('/v1/ui/action', {
            method: 'POST',
            body: { action: 'set_config', arg: { [key]: val } },
          });
          if (res.result?.config) state.config = res.result.config;
        } catch (err) {
          const label = state.schema.find((s) => s.key === key)?.label || 'setting';
          showError(`Could not save ${label}`, errorMessage(err));
        }
      }),
    );
  }
}

// ---- shared actions and streams ---------------------------------------

async function toggleListening(): Promise<void> {
  try {
    clearError();
    const action = state.status.state === 'listening' ? 'pause' : 'start';
    await api('/v1/ui/action', { method: 'POST', body: { action } });
    await refreshCore();
    renderView();
  } catch (error) {
    showError('Engine control failed', errorMessage(error));
  }
}

type GateInfo = readonly [string, string, string, IconName, string];

const PERMISSION_INFO: Partial<Record<PermissionId, GateInfo>> = {
  accessibility: [
    'Allow Keyless to assist',
    'Keyless uses Accessibility to click, type, and control apps.',
    'Accessibility',
    'click',
    'accessibility settings',
  ],
  microphone: [
    'Allow Keyless to hear audio',
    'Keyless listens for your voice commands on-device.',
    'Microphone',
    'mic',
    'microphone settings',
  ],
  screen_capture: [
    'Allow Keyless to see your screen',
    'Keyless reads visible buttons and text so you can instruct it by voice.',
    'Screen & System Audio Recording',
    'flat',
    'screen settings',
  ],
  camera: [
    'Allow Keyless to see your eyes',
    'Keyless uses the camera for local gaze tracking. Video never leaves this Mac.',
    'Camera',
    'camera',
    'camera settings',
  ],
};

const GATE_ORDER: readonly PermissionId[] = ['accessibility', 'microphone', 'screen_capture', 'camera'];

function gatePreviewHtml(step: PermissionStep | undefined, needsRestart: boolean): string {
  if (needsRestart) {
    return `
      <div class="gate-dialog">
        <strong>"Keyless" may not be able to record the contents of your screen until it is quit.</strong>
        <p>Keyless will cleanly quit and reopen so macOS applies your new permissions.</p>
        <div class="gate-dialog-btn is-blue">Quit and Reopen</div>
        <div class="gate-dialog-btn">Later</div>
      </div>
    `;
  }
  const id: PermissionId = step ? step.id : 'accessibility';
  const fallback: GateInfo = PERMISSION_INFO.accessibility!;
  const info = PERMISSION_INFO[id] ?? fallback;
  const paneTitle = info[2];
  const promptTitle =
    id === 'screen_capture'
      ? '"Keyless" would like to record this computer\'s screen and audio.'
      : id === 'accessibility'
        ? '"Keyless" would like to control this computer using accessibility features.'
        : id === 'microphone'
          ? '"Keyless" would like to access the microphone.'
          : '"Keyless" would like to access the camera.';
  return `
    <div class="gate-preview-stack">
      <div class="gate-prompt-card">
        <div class="gate-prompt-ic">${icon(info[3])}</div>
        <div class="gate-prompt-copy">
          <strong>${esc(promptTitle)}</strong>
          <p>Grant access in Privacy &amp; Security settings, located in System Settings.</p>
          <div class="gate-prompt-actions">
            <span class="gate-chip">Open System Settings</span>
            <span class="gate-chip is-accent">Allow</span>
          </div>
        </div>
      </div>
      <div class="gate-settings-card">
        <div class="gate-settings-head">${esc(paneTitle)}</div>
        <div class="gate-settings-row is-muted"><span>Other apps</span><span class="gate-mini-sw"></span></div>
        <div class="gate-settings-row is-active"><strong>Keyless</strong><span class="gate-mini-sw on"></span></div>
        <div class="gate-settings-row is-muted"><span>Other apps</span><span class="gate-mini-sw"></span></div>
      </div>
    </div>
  `;
}

function stopSetupPoll(): void {
  if (state.setupPoll === null) return;
  clearInterval(state.setupPoll);
  state.setupPoll = null;
}

function renderPermissionGate(steps: PermissionStep[]): boolean {
  const gate = byId('perm-gate');
  const shell = byId('site-shell');
  if (!gate || !shell) return false;

  const ordered = [...steps].sort((a, b) => {
    const ai = GATE_ORDER.indexOf(a.id);
    const bi = GATE_ORDER.indexOf(b.id);
    return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
  });
  const missing = ordered.filter((s) => s.state !== 'granted');
  const restart = ordered.some((s) => s.needs_restart);
  const blocked = ordered.length > 0 && (missing.length > 0 || restart);

  if (!blocked) {
    gate.hidden = true;
    shell.hidden = false;
    gate.dataset.key = '';
    return false;
  }

  shell.hidden = true;
  gate.hidden = false;
  const key = ordered.map((s) => `${s.id}:${s.state}:${s.needs_restart ? 1 : 0}`).join(',');
  if (gate.dataset.key === key) return true;
  gate.dataset.key = key;

  const active = restart ? ordered.find((s) => s.needs_restart) : missing[0];
  const activeInfo: GateInfo | null = active
    ? (PERMISSION_INFO[active.id] ?? [active.id, '', active.id, 'alert', 'settings'])
    : null;
  const primaryLabel = restart
    ? 'Quit and reopen'
    : active && active.state === 'denied' && activeInfo
      ? `Open ${activeInfo[4]}`
      : `Allow ${activeInfo ? activeInfo[2] : 'access'}`;

  const rowsHtml = ordered
    .map((s) => {
      const info: GateInfo = PERMISSION_INFO[s.id] ?? [s.id, '', s.id, 'alert', 'settings'];
      const ready = s.state === 'granted' && !s.needs_restart;
      const isCurrent = active !== undefined && active.id === s.id;
      return `
        <button class="gate-row ${isCurrent ? 'is-current' : ''} ${ready ? 'is-ready' : ''}" type="button" data-gate-step="${esc(s.id)}">
          <span class="gate-row-ic">${icon(info[3])}</span>
          <span class="gate-row-copy">
            <strong>${esc(info[0])}</strong>
            <small>${esc(info[1])}</small>
          </span>
          <span class="gate-pill ${ready ? 'on' : ''}" aria-label="${ready ? 'Allowed' : 'Required'}"></span>
        </button>
      `;
    })
    .join('');

  gate.innerHTML = `
    <div class="gate-layout">
      <section class="gate-left">
        <h1 class="gate-title">Let's get you set up</h1>
        <div class="gate-rows">${rowsHtml}</div>
        <button id="gate-primary" class="gate-primary" type="button">${esc(primaryLabel)}</button>
      </section>
      <section class="gate-right" aria-hidden="true">
        ${gatePreviewHtml(active, restart)}
      </section>
    </div>
  `;

  const triggerStep = async (stepId: PermissionId): Promise<void> => {
    try {
      await api('/v1/permissions/setup/request', { method: 'POST', body: { id: stepId } });
    } catch {
      // Poll will refresh state.
    }
    await refreshPermissionGate();
  };

  query<HTMLButtonElement>(gate, '#gate-primary')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget as HTMLButtonElement;
    if (restart) {
      await restartKeyless(btn);
      return;
    }
    if (!active) return;
    btn.disabled = true;
    await triggerStep(active.id);
    btn.disabled = false;
  });

  gate.querySelectorAll<HTMLButtonElement>('[data-gate-step]').forEach((row) => {
    row.addEventListener('click', async () => {
      const id = row.dataset.gateStep as PermissionId | undefined;
      const step = ordered.find((s) => s.id === id);
      if (!step) return;
      if (step.needs_restart) {
        await restartKeyless(query<HTMLButtonElement>(gate, '#gate-primary'));
        return;
      }
      if (step.state !== 'granted') await triggerStep(step.id);
    });
  });

  return true;
}

async function restartKeyless(btn: HTMLButtonElement | null = null): Promise<void> {
  const target = btn ?? (byId('gate-primary') as HTMLButtonElement | null);
  if (target) {
    target.disabled = true;
    target.textContent = 'Reopening Keyless...';
  }
  try {
    await api('/v1/app/restart', { method: 'POST', body: {} });
  } catch {
    // Expected as daemon quits and reopens.
  }
  for (let attempt = 0; attempt < 50; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    try {
      await api('/v1/status');
      location.reload();
      return;
    } catch {
      // Waiting for relaunched Keyless.app.
    }
  }
  if (target) {
    target.disabled = false;
    target.textContent = 'Quit and reopen';
  }
}

async function refreshPermissionGate(): Promise<boolean> {
  try {
    const res = await api<PermissionsSetup>('/v1/permissions/setup');
    const blocked = renderPermissionGate(res.steps || []);
    if (!blocked) stopSetupPoll();
    return blocked;
  } catch {
    return false;
  }
}

function startPermissionGatePolling(): void {
  stopSetupPoll();
  state.setupPoll = window.setInterval(() => {
    void refreshPermissionGate().then(async (blocked) => {
      if (!blocked) {
        await refreshCore();
        renderView();
      }
    });
  }, 1500);
}

async function requestInputPermission(): Promise<void> {
  try {
    const res = await api<InputPermissionResult>('/v1/permissions/input', {
      method: 'POST',
      body: {},
    });
    if (res.ok) {
      clearError();
      await refreshCore();
      renderView();
    } else if (state.host === 'macos') {
      showError('Allow Keyless in System Settings', res.message || 'Input Monitoring is needed.');
    } else {
      showError('Could not grant input access', res.message || 'Authorization failed', {
        command: res.manual_command,
        showGrant: true,
      });
    }
  } catch (error) {
    showError('Permission request failed', errorMessage(error));
  }
}

function connectStreams(): void {
  liveSource('/v1/events', (source) => {
    source.addEventListener('state', () => {
      void refreshCore().then(() => {
        if (state.route.kind === 'home') renderView();
      });
    });
  });

  liveSource('/v1/gaze/stream', (source) => {
    source.addEventListener('gaze', (event) => {
      if (!(event instanceof MessageEvent) || typeof event.data !== 'string') return;
      let delta: GazeDelta;
      try {
        delta = JSON.parse(event.data) as GazeDelta;
      } catch {
        return;
      }
      state.gaze = mergeGaze(state.gaze, delta);
      if (delta.rig) state.rig = delta.rig;
      const prediction = state.gaze.prediction;
      if (
        state.gaze.running &&
        prediction &&
        prediction.face_detected &&
        prediction.kinematics !== 'blink_hold' &&
        prediction.kinematics !== 'recovery'
      ) {
        state.gazeTrail.push([prediction.x, prediction.y]);
        if (state.gazeTrail.length > 20) state.gazeTrail.shift();
      }
      updateChrome();
      if (state.route.kind === 'home') updateHomeScreen();
      if (state.route.kind === 'gaze') eyesFrame();
    });
  });
}

function initEvents(): void {
  document.querySelectorAll<HTMLElement>('[data-view]').forEach((button) => {
    button.addEventListener('click', (event) => {
      event.preventDefault();
      const route = sidebarRoute(button.dataset.view);
      if (route) void goTo(route);
    });
  });
  byId('error-dismiss-btn')?.addEventListener('click', clearError);
  byId('error-grant-btn')?.addEventListener('click', () => {
    void requestInputPermission();
  });
  byId('error-cmd-copy')?.addEventListener('click', (event) => {
    const target = event.currentTarget;
    const text = byId('error-cmd-text')?.textContent ?? '';
    void copyText(text, target instanceof HTMLElement ? target : null);
  });
  document.addEventListener('keydown', (event) => {
    if (state.route.kind !== 'sessions') return;
    const target = event.target;
    if (target instanceof HTMLElement && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) {
      return;
    }
    if (event.key === 'a' || event.key === 'A') void patchCurrentEvent({ accepted: true });
    else if (event.key === 'r' || event.key === 'R') void patchCurrentEvent({ accepted: false });
    else if (event.key === 'Delete') void deleteCurrentEvent();
  });
}

const onboarding = new Onboarding({
  onClose: () => {
    void refreshCore().then(() => renderView());
  },
});

void (async function boot(): Promise<void> {
  initResizeRedraw();
  initEvents();
  const blocked = await refreshPermissionGate();
  if (blocked) startPermissionGatePolling();
  await refreshCore();
  await goTo(routeFromHash());
  window.addEventListener('hashchange', () => {
    const next = routeFromHash();
    if (next.kind !== state.route.kind) void goTo(next);
  });
  connectStreams();
  if (!IS_MAC && state.host !== 'macos') initVoiceHud();
  if (!blocked && (await Onboarding.shouldAutoOpen())) await onboarding.open();
})();
