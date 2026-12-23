// ts/gaze.ts
var EMPTY_GAZE = {
  running: false,
  prediction: null,
  mode: "monocular",
  display_mode: "all",
  display_connector: "",
  available_cameras: [],
  recording: false,
  recording_session_id: null,
  recording_stats: null,
  display: { width: 1920, height: 1080, monitors: [] },
  stats: null,
  rig: { displays: [] },
  rig_version: 0,
  overlay_active: false,
  environment: {
    host: "",
    input_group_active: false,
    input_group_configured: false,
    pkexec_available: false,
    strata_cli_available: false,
    strata_serving: false,
    pi_cli_available: false
  },
  manual_input_command: "",
  last_error: ""
};
function mergeGaze(previous, delta) {
  const base = previous ?? EMPTY_GAZE;
  const next = { ...base, ...delta };
  if (delta.stats !== undefined) {
    const points = delta.sample_points ?? base.stats?.sample_points;
    next.stats = points === undefined ? delta.stats : { ...delta.stats, sample_points: points };
  }
  return next.running ? next : { ...next, prediction: null };
}

// ts/icons.ts
var PATHS = {
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  micOff: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M4 4l16 16"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  eyeOff: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/><path d="M4 4l16 16"/>',
  faceScan: '<path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2"/><path d="M9 10h.01M15 10h.01M9.5 15a3.5 3.5 0 0 0 5 0"/>',
  faceMissing: '<path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2"/><path d="M10 10l4 4M14 10l-4 4"/>',
  expand: '<path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/>',
  cube: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
  topDown: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 12h16M12 4v16"/>',
  flat: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M9 21h6M12 17v4"/>',
  auto: '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M18 15l.9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9z"/>',
  camera: '<path d="M3 8a2 2 0 0 1 2-2h2l1.5-2h7L17 6h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><circle cx="12" cy="12.5" r="3.5"/>',
  cameras: '<rect x="2" y="8" width="9" height="8" rx="2"/><rect x="13" y="8" width="9" height="8" rx="2"/><circle cx="6.5" cy="12" r="1.8"/><circle cx="17.5" cy="12" r="1.8"/>',
  ring: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.5"/>',
  gauge: '<path d="M4 17a8 8 0 1 1 16 0"/><path d="M12 17l4-5"/>',
  click: '<path d="M9 9l11 4-5 1.5L13.5 20z"/><path d="M5 3v3M3 5h3M9.5 3.5 8 5.5M3.5 9.5 5.5 8"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  curved: '<path d="M3 7q9 6 18 0M3 17q9-6 18 0"/><path d="M3 7v10M21 7v10"/>',
  swap: '<path d="M7 7h13M16 3l4 4-4 4M17 17H4M8 13l-4 4 4 4"/>',
  reset: '<path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 3.5v5h5"/>',
  tune: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
  alert: '<path d="M12 3l9.5 17h-19z"/><path d="M12 10v4M12 17.5h.01"/>',
  check: '<path d="M4.5 12.5l5 5l10-11"/>',
  chevron: '<path d="M9 5l7 7-7 7"/>'
};
function icon(name, cls = "") {
  return `<svg class="ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${PATHS[name]}</svg>`;
}

// ts/eyes.ts
var esc = (value) => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
function query(root, selector) {
  return root.querySelector(selector);
}
var view = null;
var busy = false;
var busyOn = false;
var startError = "";
var actionError = "";
var perm = null;
var permSig = "";
var permBusy = false;
var permTimer = null;
var overlayPref = null;
var configAsked = false;
var confirmForget = false;
var presenceKey = "";
var layoutSig = "";
var rafId = null;
function gazeState() {
  return view?.ctx.state.gaze ?? EMPTY_GAZE;
}
function api(path, opts) {
  const current = view;
  if (!current)
    return Promise.reject(new Error("Eyes view is not mounted"));
  return current.ctx.api(path, opts);
}
function monitorsFor() {
  const g = gazeState();
  const fromGaze = g.display.monitors;
  if (fromGaze.length)
    return fromGaze;
  const rig = view?.ctx.state.rig?.displays ?? [];
  if (rig.length)
    return rig;
  return [{
    x: 0,
    y: 0,
    width: g.display.width || 1920,
    height: g.display.height || 1080,
    connector: "",
    scale: 1,
    is_primary: true
  }];
}
function cameraStep() {
  return perm?.steps.find((step) => step.id === "camera") ?? null;
}
function permissionMissing() {
  const cam = cameraStep();
  return Boolean(cam && cam.state !== "granted");
}
function layoutSignature() {
  const g = gazeState();
  const monitors = monitorsFor();
  return [
    Boolean(g.running),
    Number(g.stats?.samples ?? 0) > 0 ? 1 : 0,
    monitors.length,
    g.display_mode === "selected" ? g.display_connector : "all",
    permissionMissing() ? 1 : 0
  ].join("|");
}
function syncOverlayInput() {
  const input = document.getElementById("eyes-overlay");
  if (input && overlayPref !== null)
    input.checked = overlayPref;
}
async function loadConfig() {
  try {
    const cfg = await api("/v1/config");
    if (overlayPref === null) {
      overlayPref = Boolean(cfg.gaze_cursor_overlay);
      syncOverlayInput();
    }
  } catch {
    configAsked = false;
  }
}
async function loadPermissions() {
  if (permBusy || !view)
    return;
  permBusy = true;
  try {
    const res = await api("/v1/permissions/setup");
    const sig = JSON.stringify(res);
    if (sig !== permSig) {
      permSig = sig;
      perm = res;
      if (view)
        paint();
    }
  } catch {} finally {
    permBusy = false;
  }
}
function ensurePermissionPoll() {
  if (permTimer === null)
    permTimer = window.setInterval(() => {
      loadPermissions();
    }, 3000);
  if (perm === null)
    loadPermissions();
}
function powerCard(running) {
  const checked = busy ? busyOn : running;
  const label = busy ? busyOn ? "Starting Eyes" : "Stopping Eyes" : running ? "Turn Eyes off" : "Turn Eyes on";
  return `<div class="eyes-power ${running ? "on" : ""} ${busy ? "busy" : ""}" ${busy ? 'aria-busy="true"' : ""}>
    <span class="eyes-power-ic">${icon(running ? "eye" : "eyeOff")}</span>
    <span class="eyes-power-name">Eyes</span>
    <label class="eyes-switch lg" title="${label}">
      <input id="eyes-power" type="checkbox" role="switch" aria-label="Eyes" ${checked ? "checked" : ""} ${busy ? "disabled" : ""}>
      <span class="eyes-track" aria-hidden="true"></span>
    </label>
  </div>`;
}
function permissionCard(cam) {
  const denied = cam?.state === "denied";
  return `<div class="eyes-card">
    <div class="eyes-row" title="Eyes needs the camera">
      <span class="eyes-row-ic">${icon("camera")}</span>
      <span class="eyes-row-name">Camera</span>
      <button class="eyes-btn primary" type="button" data-eyes-allow>${denied ? "Open Settings" : "Allow"}</button>
    </div>
  </div>`;
}
function forgetRow(samples) {
  if (confirmForget) {
    return `<div class="eyes-row">
      <span class="eyes-row-ic">${icon("trash")}</span>
      <span class="eyes-row-name">Forget ${samples} learned click${samples === 1 ? "" : "s"}?</span>
      <button class="eyes-btn danger" type="button" data-eyes-forget-yes>Forget</button>
      <button class="eyes-btn" type="button" data-eyes-forget-no>Keep</button>
    </div>`;
  }
  return `<div class="eyes-row">
    <span class="eyes-row-ic">${icon("trash")}</span>
    <span class="eyes-row-name">Forget learned clicks</span>
    <button class="eyes-btn" type="button" data-eyes-forget>Forget</button>
  </div>`;
}
function controlsCard() {
  const g = gazeState();
  const monitors = monitorsFor();
  const samples = Number(g.stats?.samples ?? 0);
  const overlayOn = overlayPref === null ? Boolean(g.overlay_active) : overlayPref;
  const selected = g.display_mode === "selected" ? g.display_connector : "all";
  const multi = monitors.length > 1;
  const screenRow = multi ? `<div class="eyes-row">
    <span class="eyes-row-ic">${icon("flat")}</span>
    <span class="eyes-row-name">Screens</span>
    <select id="eyes-screens" class="eyes-select" aria-label="Screens to track">
      <option value="all" ${selected === "all" ? "selected" : ""}>All (${monitors.length})</option>
      ${monitors.map((m) => `<option value="${esc(m.connector)}" ${selected === m.connector ? "selected" : ""}>${esc(m.connector)}</option>`).join("")}
    </select>
  </div>` : "";
  return `<div class="eyes-card">
    <label class="eyes-row">
      <span class="eyes-row-ic">${icon("ring")}</span>
      <span class="eyes-row-name">Show ring</span>
      <span class="eyes-switch">
        <input id="eyes-overlay" type="checkbox" role="switch" aria-label="Show ring on screen" ${overlayOn ? "checked" : ""}>
        <span class="eyes-track" aria-hidden="true"></span>
      </span>
    </label>
    ${screenRow}
    ${samples > 0 ? forgetRow(samples) : ""}
  </div>`;
}
function errorCard(title, message, retry) {
  return `<div class="eyes-error" role="alert">
    ${icon("alert")}
    <div class="eyes-error-text">${title ? `<strong>${esc(title)}</strong>` : ""}<p>${esc(message)}</p></div>
    ${retry ? '<button class="eyes-btn" type="button" data-eyes-retry>Try again</button>' : '<button class="eyes-btn" type="button" data-eyes-dismiss aria-label="Dismiss">Dismiss</button>'}
  </div>`;
}
function headAngles(pred) {
  if (!pred || !pred.face_detected || !Number.isFinite(pred.yaw))
    return "--";
  return `${Math.round(pred.yaw * 57.3)} ${Math.round(pred.pitch * 57.3)} ${Math.round(pred.roll * 57.3)}`;
}
function detailsCard() {
  const g = gazeState();
  const st = g.stats ?? {};
  const pred = g.prediction;
  const fps = st.measured_fps ? `${st.measured_fps} fps` : "--";
  return `<details class="eyes-more">
    <summary aria-label="Details" title="Details">${icon("gauge")}</summary>
    <dl class="eyes-dl">
      <div><dt>Camera</dt><dd data-eyes-detail="mode">${esc(g.mode || st.mode || "--")}</dd></div>
      <div><dt>Rate</dt><dd data-eyes-detail="fps">${esc(fps)}</dd></div>
      <div><dt>Frames</dt><dd data-eyes-detail="frames">${esc(String(st.frames_read ?? "--"))}</dd></div>
      <div><dt>Learned</dt><dd data-eyes-detail="samples">${esc(String(st.samples ?? 0))}</dd></div>
      <div><dt>Latency</dt><dd data-eyes-detail="latency">${st.latency_ms != null ? `${esc(String(st.latency_ms))} ms` : "--"}</dd></div>
      <div><dt>Head</dt><dd data-eyes-detail="head">${esc(headAngles(pred))}</dd></div>
    </dl>
  </details>`;
}
function paint() {
  if (!view)
    return;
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
      ${startError ? errorCard("Eyes could not start", startError, true) : ""}
      ${missing ? "" : controlsCard()}
      ${actionError ? errorCard("", actionError, false) : ""}
      ${detailsCard()}
    </aside>
  </div>`;
  wire();
  presenceKey = "";
  syncPresence();
  layoutSig = layoutSignature();
  eyesDraw();
}
function wire() {
  if (!view)
    return;
  const root = view.root;
  query(root, "#eyes-power")?.addEventListener("change", () => {
    attemptToggle();
  });
  query(root, "#eyes-overlay")?.addEventListener("change", (event) => {
    toggleOverlay(event);
  });
  query(root, "#eyes-screens")?.addEventListener("change", (event) => {
    changeScreens(event);
  });
  query(root, "[data-eyes-allow]")?.addEventListener("click", (event) => {
    const button = event.currentTarget;
    askCamera(button);
  });
  query(root, "[data-eyes-retry]")?.addEventListener("click", () => {
    attemptToggle();
  });
  query(root, "[data-eyes-dismiss]")?.addEventListener("click", () => {
    actionError = "";
    paint();
  });
  query(root, "[data-eyes-forget]")?.addEventListener("click", () => {
    confirmForget = true;
    paint();
  });
  query(root, "[data-eyes-forget-yes]")?.addEventListener("click", () => {
    forgetClicks();
  });
  query(root, "[data-eyes-forget-no]")?.addEventListener("click", () => {
    confirmForget = false;
    paint();
  });
}
async function attemptToggle() {
  if (!view || busy)
    return;
  busyOn = !gazeState().running;
  busy = true;
  startError = "";
  actionError = "";
  paint();
  try {
    await view.ctx.toggleEyes();
  } catch (error) {
    startError = error instanceof Error ? error.message : String(error);
  }
  view.ctx.clearError();
  try {
    const status = await api("/v1/gaze/status");
    view.ctx.state.gaze = status;
    if (busyOn && !status.running && status.last_error)
      startError = status.last_error;
  } catch {}
  busy = false;
  paint();
}
async function askCamera(button) {
  button.disabled = true;
  actionError = "";
  try {
    await api("/v1/permissions/setup/request", { method: "POST", body: { id: "camera" } });
  } catch (error) {
    actionError = error instanceof Error ? error.message : String(error);
  }
  await loadPermissions();
  if (view)
    paint();
}
async function toggleOverlay(event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement))
    return;
  const next = target.checked;
  overlayPref = next;
  actionError = "";
  try {
    const res = await api("/v1/gaze/overlay", { method: "POST", body: { enabled: next } });
    if (gazeState().running && view)
      view.ctx.state.gaze = res;
  } catch (error) {
    overlayPref = !next;
    actionError = error instanceof Error ? error.message : String(error);
  }
  paint();
}
async function changeScreens(event) {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement))
    return;
  const value = target.value;
  const body = value === "all" ? { mode: "all", connector: "" } : { mode: "selected", connector: value };
  actionError = "";
  try {
    if (view)
      view.ctx.state.gaze = await api("/v1/gaze/display-mode", { method: "POST", body });
  } catch (error) {
    actionError = error instanceof Error ? error.message : String(error);
  }
  paint();
}
async function forgetClicks() {
  actionError = "";
  try {
    if (view) {
      view.ctx.state.gaze = await api("/v1/gaze/reset", { method: "POST", body: {} });
      view.ctx.state.gazeTrail = [];
    }
    confirmForget = false;
  } catch (error) {
    actionError = error instanceof Error ? error.message : String(error);
  }
  paint();
}
function presenceState() {
  const g = gazeState();
  const running = Boolean(g.running);
  const seen = running && Boolean(g.prediction?.face_detected);
  if (busy) {
    return busyOn ? { key: "starting", hidden: false, content: '<span class="eyes-spinner"></span>', label: "Starting Eyes", warn: false } : { key: "stopping", hidden: false, content: '<span class="eyes-spinner"></span>', label: "Stopping Eyes", warn: false };
  }
  if (permissionMissing()) {
    return { key: "permission", hidden: false, content: icon("eyeOff"), label: "Camera permission needed", warn: false };
  }
  if (!running) {
    return { key: "off", hidden: false, content: icon("eyeOff"), label: "Eyes off", warn: false };
  }
  if (!seen) {
    return { key: "face", hidden: false, content: icon("faceMissing"), label: "Face not seen", warn: true };
  }
  return { key: "seen", hidden: true, content: "", label: "Tracking", warn: false };
}
function syncPresence() {
  const el = document.getElementById("eyes-state");
  if (!el) {
    presenceKey = "";
    return;
  }
  const state = presenceState();
  if (state.key === presenceKey)
    return;
  presenceKey = state.key;
  el.hidden = state.hidden;
  el.className = `eyes-state${state.warn ? " warn" : ""}`;
  el.innerHTML = state.content;
  el.setAttribute("aria-label", state.label);
  el.title = state.label;
}
function setDetail(name, value) {
  const el = document.querySelector(`[data-eyes-detail="${name}"]`);
  if (el)
    el.textContent = value;
}
function updateDetails() {
  const g = gazeState();
  const st = g.stats ?? {};
  setDetail("fps", st.measured_fps ? `${st.measured_fps} fps` : "--");
  setDetail("frames", String(st.frames_read ?? "--"));
  setDetail("samples", String(st.samples ?? 0));
  setDetail("latency", st.latency_ms != null ? `${st.latency_ms} ms` : "--");
  setDetail("mode", g.mode || st.mode || "--");
  setDetail("head", headAngles(g.prediction));
}
function palette() {
  const cs = getComputedStyle(document.documentElement);
  const read = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
  return {
    screen: read("--oled", "#0a0e0d"),
    muted: read("--oled-muted", "#a3b5ac"),
    ring: read("--lamp", "#6fe0a8"),
    text: read("--oled-text", "#e6f0ea")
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
function eyesDraw() {
  const canvas = document.getElementById("eyes-canvas");
  if (!canvas || !view)
    return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10)
    return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const width = Math.floor(rect.width * dpr);
  const height = Math.floor(rect.height * dpr);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx)
    return;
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
  const selectedMode = g.display_mode === "selected";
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
  if (!g.running || !pred || !pred.face_detected)
    return;
  const trail = view.ctx.state.gazeTrail ?? [];
  if (trail.length > 1) {
    for (let i = 1;i < trail.length; i += 1) {
      ctx.globalAlpha = i / trail.length * 0.4;
      ctx.strokeStyle = p.ring;
      ctx.lineWidth = 1.5 + i / trail.length * 1.4;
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
  const hold = pred.blinking || pred.kinematics === "blink_hold" || pred.kinematics === "recovery";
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
function eyesFrame() {
  if (!view)
    return;
  syncPresence();
  updateDetails();
  if (layoutSignature() !== layoutSig) {
    paint();
    return;
  }
  eyesDraw();
}
function eyesStart() {
  ensurePermissionPoll();
  if (rafId !== null)
    return;
  const tick = () => {
    if (!document.getElementById("eyes-canvas")) {
      rafId = null;
      return;
    }
    rafId = requestAnimationFrame(tick);
    if (!document.hidden)
      eyesDraw();
  };
  rafId = requestAnimationFrame(tick);
}
function eyesStop() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (permTimer !== null) {
    window.clearInterval(permTimer);
    permTimer = null;
  }
}
function renderEyes(root, ctx) {
  view = { root, ctx };
  if (!configAsked) {
    configAsked = true;
    loadConfig();
  }
  ensurePermissionPoll();
  paint();
}

// ts/activity-trace.ts
var esc2 = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
function engineLabel(item) {
  const tier = item.tier.toLowerCase();
  const route = item.route.toLowerCase();
  if (tier === "d1_system1")
    return "d1 System-1";
  if (tier === "llm_vision")
    return "Screenshot LLM";
  if (tier === "vlm" || route === "gaze_vlm_click")
    return "Vision";
  if (tier === "llm" || ["assistant", "terminal", "browser_agent"].includes(route))
    return "LLM";
  if (route === "dictation")
    return "Dictation";
  if (route === "deterministic" || tier === "direct")
    return "Direct action";
  return route ? route.replace(/_/g, " ") : "Keyless";
}
function thoughtsOf(item) {
  const raw = item.details?.["thoughts"];
  if (!Array.isArray(raw))
    return [];
  return raw.map((t) => {
    const rec = t;
    return {
      model: String(rec["model"] ?? ""),
      seconds: Number(rec["seconds"] ?? 0),
      text: String(rec["text"] ?? "")
    };
  });
}
function stepsOf(item) {
  const raw = item.details?.["steps"];
  if (!Array.isArray(raw))
    return [];
  return raw.map((s) => {
    const rec = s;
    return { route: String(rec["route"] ?? ""), detail: String(rec["detail"] ?? "") };
  });
}
function callsOf(item) {
  const raw = item.details?.["calls"];
  if (!Array.isArray(raw))
    return [];
  return raw.map((c) => {
    const r = c;
    return {
      n: Number(r["n"] ?? 0),
      tool: String(r["tool"] ?? ""),
      target: String(r["target"] ?? ""),
      outcome: String(r["outcome"] ?? ""),
      ok: r["ok"] !== false,
      thought: String(r["thought"] ?? ""),
      model: String(r["model"] ?? ""),
      thinkS: Number(r["think_s"] ?? 0),
      runS: Number(r["run_s"] ?? 0)
    };
  });
}
var secs = (s) => s < 10 ? s.toFixed(2) : s.toFixed(1);
function clock(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}
function dayLabel(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime()))
    return "";
  const today = new Date;
  const yesterday = new Date(today.getTime() - 86400000);
  if (date.toDateString() === today.toDateString())
    return "Today";
  if (date.toDateString() === yesterday.toDateString())
    return "Yesterday";
  return date.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
}
function chips(item) {
  const d = item.details ?? {};
  const out = [];
  const target = String(d["target"] ?? item.target ?? "").trim();
  if (target)
    out.push(`Target: ${target}`);
  const command = String(d["command"] ?? "").trim();
  if (command)
    out.push(`Command: ${command}`);
  const x = Number(d["x"]);
  const y = Number(d["y"]);
  if (d["x"] !== undefined && d["y"] !== undefined && Number.isFinite(x) && Number.isFinite(y)) {
    out.push(`At ${Math.round(x)}, ${Math.round(y)}`);
  }
  const ms = item.latency_ms;
  if (ms > 0)
    out.push(ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`);
  return out.map((c) => `<span class="tr-chip">${esc2(c)}</span>`).join("");
}
var openAttr = (view, key) => view.open.has(key) ? " open" : "";
function thinkBlock(id, n, thought, view) {
  const secs = thought.seconds > 0 ? thought.seconds.toFixed(thought.seconds < 10 ? 2 : 1) : "";
  const label = secs ? `Thought for ${secs} seconds` : "Thought";
  const key = `r${id}.${n}`;
  return `<div class="tr-think-wrap">
    ${thought.model ? `<span class="tr-model">${esc2(thought.model)}</span>` : ""}
    <details class="tr-think" data-key="${key}"${openAttr(view, key)}>
      <summary>${esc2(label)}</summary>
      <pre class="tr-think-body">${esc2(thought.text)}</pre>
    </details>
  </div>`;
}
function agentTrace(id, calls, view) {
  const parts = [];
  let answer = "";
  let lastModel = "";
  for (const c of calls) {
    if (c.model && c.model !== lastModel) {
      lastModel = c.model;
      parts.push(`<span class="tr-model">${esc2(c.model)}</span>`);
    }
    if (c.thought) {
      const key = `r${id}.${c.n}t`;
      const label = c.thinkS > 0 ? `Thought for ${secs(c.thinkS)} seconds` : "Thought";
      parts.push(`<details class="tr-think" data-key="${key}"${openAttr(view, key)}>
        <summary>${esc2(label)}</summary><pre class="tr-think-body">${esc2(c.thought)}</pre></details>`);
    }
    if (c.tool === "done") {
      answer = c.outcome;
      continue;
    }
    const key = `r${id}.${c.n}c`;
    const run = c.runS > 0 ? `${secs(c.runS)} s` : "";
    parts.push(`<details class="tr-call${c.ok ? "" : " tr-call-bad"}" data-key="${key}"${openAttr(view, key)}>
      <summary>
        <span class="tr-call-tool">${esc2(c.tool)}</span>
        ${c.target ? `<span class="tr-pill">${esc2(c.target)}</span>` : ""}
        ${run ? `<span class="tr-call-time">${esc2(run)}</span>` : ""}
      </summary>
      <pre class="tr-think-body">${esc2(c.outcome)}</pre></details>`);
  }
  return { body: parts.join(""), answer };
}
function turn(item, view) {
  const said = item.transcript.trim() || item.route.replace(/_/g, " ");
  const reply = (callsOf(item).find((c) => c.tool === "done")?.outcome ?? item.result).trim();
  const failed = !item.success;
  const steps = stepsOf(item);
  const stepList = steps.length ? `<ol class="tr-steps">${steps.map((s) => `<li><span class="tr-step-route">${esc2(s.route.replace(/_/g, " "))}</span><span>${esc2(s.detail)}</span></li>`).join("")}</ol>` : "";
  const calls = callsOf(item);
  const agent = calls.length ? agentTrace(item.id, calls, view) : null;
  const thoughts = agent ? agent.body : thoughtsOf(item).map((t, n) => thinkBlock(item.id, n, t, view)).join("");
  const key = `t${item.id}`;
  const status = failed ? `<span class="tr-status tr-bad" title="Failed">${icon("alert")}</span>` : `<span class="tr-status tr-ok" title="Done">${icon("check")}</span>`;
  const reasoned = thoughtsOf(item).length > 0 || calls.some((c) => c.thought);
  return `<li class="tr-item">
    <details class="tr-turn${failed ? " tr-failed" : ""}" data-key="${key}"${openAttr(view, key)}>
      <summary>
        ${status}
        <span class="tr-text">
          <span class="tr-said">${esc2(said)}</span>
          ${reply ? `<span class="tr-peek">${esc2(reply)}</span>` : ""}
        </span>
        <span class="tr-tags">${reasoned ? '<span class="tr-engine">Reasoned</span>' : ""}<span class="tr-engine">${esc2(engineLabel(item))}</span><time class="tr-time">${esc2(clock(item.created_at))}</time></span>
      </summary>
      <div class="tr-detail">
        ${thoughts}
        ${stepList}
        ${reply ? `<div class="tr-bubble">${esc2(reply)}</div>` : ""}
        <div class="tr-chips">${chips(item)}</div>
      </div>
    </details>
  </li>`;
}
function renderTrace(items, view) {
  let day = "";
  const parts = [];
  for (const item of items.slice(0, view.limit)) {
    const label = dayLabel(item.created_at);
    if (label && label !== day) {
      day = label;
      parts.push(`<li class="tr-day" role="separator"><span>${esc2(label)}</span></li>`);
    }
    parts.push(turn(item, view));
  }
  const more = items.length - view.limit;
  const footer = more > 0 ? `<li class="tr-more"><button type="button" class="btn-ghost" data-trace-more>Show ${Math.min(more, 25)} earlier</button></li>` : "";
  return `<ol class="trace" aria-label="Activity trace">${parts.join("")}${footer}</ol>`;
}
function bindTrace(root, open, onMore) {
  root.querySelectorAll("details[data-key]").forEach((el) => {
    el.addEventListener("toggle", () => {
      const key = el.dataset["key"] ?? "";
      if (el.open)
        open.add(key);
      else
        open.delete(key);
    });
  });
  root.querySelector("[data-trace-more]")?.addEventListener("click", onMore);
}

// ts/debug.ts
var dbg = {
  snapshot: null,
  paused: false,
  filter: "all",
  expanded: new Set,
  copied: false,
  stream: null,
  root: null
};
function esc3(value) {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}
function fmtClock(tsSeconds) {
  if (!tsSeconds)
    return "";
  const d = new Date(tsSeconds * 1000);
  if (Number.isNaN(d.getTime()))
    return "";
  return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
function fmtIso(iso) {
  if (!iso)
    return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime()))
    return "";
  return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
function buildRows(snap) {
  const rows = [];
  for (const ev of snap.events || []) {
    if (ev.kind === "thought") {
      rows.push({
        id: `thought:${ev.stream_id ?? ev.seq}`,
        kind: "thought",
        time: fmtClock(ev.timestamp_s),
        sortTs: ev.timestamp_s || 0,
        label: ev.done ? "Thought" : "Thinking",
        model: ev.model || "",
        duration: typeof ev.seconds === "number" ? `${ev.seconds.toFixed(2)}s` : "",
        summary: (ev.text || "").split(`
`)[0].slice(0, 140),
        detail: ev.text || "",
        raw: ev
      });
    } else {
      rows.push({
        id: `tool:${ev.seq}`,
        kind: ev.ok === false ? "error" : "tool",
        time: fmtClock(ev.timestamp_s),
        sortTs: ev.timestamp_s || 0,
        label: ev.tool || "Tool",
        model: ev.model || "",
        duration: typeof ev.run_s === "number" ? `${Math.round(ev.run_s * 1000)}ms` : "",
        summary: [ev.target, ev.outcome].filter(Boolean).join(": "),
        detail: ev.thought || ev.outcome || "",
        raw: ev
      });
    }
  }
  for (const act of snap.actions || []) {
    const isErr = act.success === false;
    const ts = act.created_at ? Date.parse(act.created_at) / 1000 : 0;
    rows.push({
      id: `act:${act.id}`,
      kind: isErr ? "error" : "action",
      time: fmtIso(act.created_at),
      sortTs: Number.isFinite(ts) ? ts : 0,
      label: act.route || act.tier || "Action",
      model: act.app || "",
      duration: typeof act.latency_ms === "number" ? `${Math.round(act.latency_ms)}ms` : "",
      summary: [act.transcript, act.target].filter(Boolean).join(" -> ") || act.result || "",
      detail: act.result || "",
      raw: act
    });
  }
  rows.sort((a, b) => b.sortTs - a.sortTs);
  return rows;
}
function matchesFilter(row, filter) {
  if (filter === "all")
    return true;
  if (filter === "thoughts")
    return row.kind === "thought";
  if (filter === "tools")
    return row.kind === "tool";
  if (filter === "actions")
    return row.kind === "action";
  return row.kind === "error";
}
function renderLiveTurn(snap) {
  const asst = snap.assistant;
  const tr = snap.transcript;
  if (!asst && !tr) {
    return `
      <section class="dbg-card">
        <div class="dbg-card-head">
          <h2>Current turn</h2>
          <span class="dbg-badge">Idle</span>
        </div>
        <div class="dbg-empty">No live agent turn yet. Speak a command or run an action to inspect streaming reasoning and responses here.</div>
      </section>
    `;
  }
  const phase = asst?.phase || (tr?.final ? "final" : "listening");
  const model = asst?.model || snap.water.loaded_model || "";
  const coords = asst?.coords && asst.coords.length === 2 ? `(${asst.coords[0]}, ${asst.coords[1]})` : "";
  const actionLine = [asst?.action, asst?.target, coords].filter(Boolean).join(" ");
  return `
    <section class="dbg-card">
      <div class="dbg-card-head">
        <h2>Current turn</h2>
        <div class="dbg-meta">
          ${model ? `<span class="dbg-mono">${esc3(model)}</span>` : ""}
          <span class="dbg-badge">${esc3(phase)}</span>
        </div>
      </div>
      ${asst?.transcript || tr?.text ? `<div class="dbg-field">
              <div class="dbg-field-label">Input</div>
              <div class="dbg-mono-block">${esc3(asst?.transcript || tr?.text || "")}</div>
            </div>` : ""}
      ${asst?.reasoning ? `<div class="dbg-field">
              <div class="dbg-field-label">Reasoning</div>
              <pre class="dbg-pre">${esc3(asst.reasoning)}</pre>
            </div>` : ""}
      ${actionLine ? `<div class="dbg-field">
              <div class="dbg-field-label">Action</div>
              <div class="dbg-mono-block">${esc3(actionLine)}</div>
            </div>` : ""}
      ${asst?.response ? `<div class="dbg-field">
              <div class="dbg-field-label">Output</div>
              <pre class="dbg-pre">${esc3(asst.response)}</pre>
            </div>` : ""}
    </section>
  `;
}
function renderRow(row) {
  const open = dbg.expanded.has(row.id);
  return `
    <div class="dbg-row ${row.kind === "error" ? "dbg-row-err" : ""}">
      <button class="dbg-row-head" type="button" data-dbg-toggle="${esc3(row.id)}" aria-expanded="${open ? "true" : "false"}">
        <span class="dbg-time dbg-mono">${esc3(row.time || "--:--:--")}</span>
        <span class="dbg-badge dbg-badge-${esc3(row.kind)}">${esc3(row.label)}</span>
        <span class="dbg-summary">${esc3(row.summary || "(empty)")}</span>
        ${row.model ? `<span class="dbg-mono dbg-row-meta">${esc3(row.model)}</span>` : ""}
        ${row.duration ? `<span class="dbg-mono dbg-row-meta">${esc3(row.duration)}</span>` : ""}
      </button>
      ${open ? `<div class="dbg-row-body">
              ${row.detail ? `<pre class="dbg-pre">${esc3(row.detail)}</pre>` : ""}
              <pre class="dbg-pre dbg-pre-json">${esc3(JSON.stringify(row.raw, null, 2))}</pre>
            </div>` : ""}
    </div>
  `;
}
function setDebugSnapshot(snap) {
  dbg.snapshot = snap;
}
function stopDebugStream() {
  if (dbg.stream) {
    dbg.stream.close();
    dbg.stream = null;
  }
  dbg.root = null;
}
function startDebugStream(root) {
  dbg.root = root;
  if (dbg.stream)
    return;
  const es = new EventSource("/v1/debug/stream");
  es.addEventListener("debug", (ev) => {
    if (dbg.paused)
      return;
    try {
      dbg.snapshot = JSON.parse(ev.data);
      if (dbg.root)
        renderDebugView(dbg.root);
    } catch {}
  });
  dbg.stream = es;
}
function renderDebugView(root) {
  dbg.root = root;
  const snap = dbg.snapshot;
  if (!snap) {
    root.innerHTML = `
      <div class="dbg-shell">
        <div class="dbg-head">
          <div>
            <h1>Agent output</h1>
            <p class="muted">Live reasoning, tool calls, and action payloads from the local agent.</p>
          </div>
        </div>
        <div class="dbg-empty">Loading agent telemetry...</div>
      </div>
    `;
    return;
  }
  const allRows = buildRows(snap);
  const visibleRows = allRows.filter((r) => matchesFilter(r, dbg.filter));
  const filters = [
    ["all", `All (${allRows.length})`],
    ["thoughts", "Thoughts"],
    ["tools", "Tools"],
    ["actions", "Actions"],
    ["errors", "Errors"]
  ];
  const waterText = snap.water.reachable ? `${snap.water.loaded_model || "Ready"} (vision: ${snap.water.vision ? "on" : "off"})` : `Offline (${snap.water.url})`;
  root.innerHTML = `
    <div class="dbg-shell">
      <div class="dbg-head">
        <div>
          <h1>Agent output</h1>
          <p class="muted">Live reasoning, tool calls, and structured outputs from the local control plane.</p>
        </div>
        <div class="dbg-actions">
          <button id="dbg-pause" class="btn btn-sm" type="button">${dbg.paused ? "Resume stream" : "Pause stream"}</button>
          <button id="dbg-clear" class="btn btn-sm" type="button">Clear</button>
          <button id="dbg-copy" class="btn btn-primary btn-sm" type="button">${dbg.copied ? "Copied" : "Copy JSON"}</button>
        </div>
      </div>

      <section class="dbg-telemetry" aria-label="Runtime status">
        <div class="dbg-cell">
          <span class="dbg-cell-label">Engine</span>
          <span class="dbg-mono">${esc3(snap.status.state)}</span>
        </div>
        <div class="dbg-cell" title="${esc3(snap.gpu.supported ? snap.gpu.device : snap.gpu.detail)}">
          <span class="dbg-cell-label">GPU</span>
          <span class="dbg-mono">${esc3(snap.gpu.supported ? snap.gpu.device : "Unsupported (CPU-only)")}</span>
        </div>
        <div class="dbg-cell" title="${esc3(waterText)}">
          <span class="dbg-cell-label">Water</span>
          <span class="dbg-mono">${esc3(waterText)}</span>
        </div>
        <div class="dbg-cell">
          <span class="dbg-cell-label">Stream</span>
          <span class="dbg-mono">${dbg.paused ? "Paused" : "Live"}</span>
        </div>
      </section>

      ${renderLiveTurn(snap)}

      <section class="dbg-card">
        <div class="dbg-card-head">
          <h2>Event stream</h2>
          <div class="dbg-filters" role="tablist" aria-label="Filter events">
            ${filters.map(([key, label]) => `<button class="dbg-filter ${dbg.filter === key ? "active" : ""}" type="button" data-dbg-filter="${key}">${esc3(label)}</button>`).join("")}
          </div>
        </div>
        ${visibleRows.length ? `<div class="dbg-list">${visibleRows.map(renderRow).join("")}</div>` : `<div class="dbg-empty">No matching agent events yet.</div>`}
      </section>
    </div>
  `;
  root.querySelector("#dbg-pause")?.addEventListener("click", () => {
    dbg.paused = !dbg.paused;
    renderDebugView(root);
  });
  root.querySelector("#dbg-clear")?.addEventListener("click", async () => {
    try {
      const res = await fetch("/v1/debug/agent/clear", { method: "POST" });
      if (res.ok) {
        dbg.snapshot = await res.json();
      }
      dbg.expanded.clear();
      renderDebugView(root);
    } catch {}
  });
  root.querySelector("#dbg-copy")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(snap, null, 2));
      dbg.copied = true;
      renderDebugView(root);
      window.setTimeout(() => {
        dbg.copied = false;
        if (dbg.root === root)
          renderDebugView(root);
      }, 1600);
    } catch {}
  });
  root.querySelectorAll("[data-dbg-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.dbgFilter;
      if (next) {
        dbg.filter = next;
        renderDebugView(root);
      }
    });
  });
  root.querySelectorAll("[data-dbg-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.dbgToggle;
      if (!id)
        return;
      if (dbg.expanded.has(id))
        dbg.expanded.delete(id);
      else
        dbg.expanded.add(id);
      renderDebugView(root);
    });
  });
}

// ts/live.ts
function liveSource(url, attach) {
  let delay = 1000;
  const open = () => {
    const es = new EventSource(url);
    attach(es);
    es.addEventListener("open", () => {
      delay = 1000;
    });
    es.addEventListener("error", () => {
      if (es.readyState !== EventSource.CLOSED)
        return;
      setTimeout(open, delay);
      delay = Math.min(delay * 2, 15000);
    });
  };
  open();
}

// ts/onboarding.ts
var DISMISS_KEY = "keyless.onboard.dismissed";
var POLL_MS = 1600;
var REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
var CONTROL_MODES = [
  {
    id: "voice",
    title: "Hands-free Voice",
    badge: "Recommended",
    body: "Speak naturally anytime — no push-to-talk key. The AI understands your screen and intent.",
    patch: { always_on_voice: true, wake_word_enabled: false, silent_blink_mode: false }
  },
  {
    id: "wake",
    title: 'Wake Word ("Hey Keyless")',
    badge: "Shared spaces",
    body: 'Stays hands-free while ignoring background chatter until you say "Hey Keyless".',
    patch: { always_on_voice: true, wake_word_enabled: true, silent_blink_mode: false }
  },
  {
    id: "silent",
    title: "Silent Mode (Public)",
    badge: "No speaking",
    body: "Mic and speech stay off. Long blink = Yes, Head L/R = Next/Navigate, Head U/D = Scroll.",
    patch: { always_on_voice: false, wake_word_enabled: false, silent_blink_mode: true }
  }
];
function esc4(value) {
  return String(value).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c] ?? c);
}
function errorText(payload, status) {
  if (typeof payload === "object" && payload !== null && "error" in payload) {
    const error = payload.error;
    if (typeof error === "string" && error)
      return error;
  }
  return `HTTP ${status}`;
}
async function api2(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method ?? "GET",
    headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: opts.body === undefined ? undefined : typeof opts.body === "string" ? opts.body : JSON.stringify(opts.body)
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok)
    throw new Error(errorText(data, res.status));
  return data;
}
function query2(root, selector) {
  return root.querySelector(selector);
}
function activeMode(doc) {
  const cfg = doc?.config;
  if (cfg?.silent_blink_mode)
    return "silent";
  if (cfg?.wake_word_enabled)
    return "wake";
  return "voice";
}
function rowSignature(rows) {
  return rows.map((row) => `${row.id}:${row.state}:${row.needs_restart}`).join("|");
}
var INTRO_VISUAL = `
  <div class="ob-hero">
    <div class="ob-brand-orb" aria-hidden="true">
      <svg viewBox="0 0 64 64" width="52" height="52">
        <circle cx="32" cy="32" r="22" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.45"/>
        <circle cx="32" cy="32" r="11" fill="none" stroke="currentColor" stroke-width="2.5"/>
        <circle cx="32" cy="32" r="4" fill="currentColor"/>
      </svg>
    </div>
  </div>`;
var BURST = `<div class="ob-hero"><div class="ob-burst">
  <svg viewBox="0 0 120 120" aria-hidden="true">
    <circle class="disc" cx="60" cy="60" r="44"></circle>
    <path class="tick" d="M41 61 l13 13 l26 -28" pathLength="1"></path>
  </svg>
</div></div>`;

class Onboarding {
  onClose;
  root = null;
  card = null;
  doc = null;
  llm = null;
  step = "";
  poll = null;
  error = "";
  info = "";
  keys = (event) => this._onKey(event);
  rowSig = "";
  modelSig = "";
  constructor({ onClose } = {}) {
    this.onClose = onClose ?? (() => {});
  }
  static async shouldAutoOpen() {
    try {
      if (localStorage.getItem(DISMISS_KEY) === "1")
        return false;
    } catch {}
    const doc = await api2("/v1/setup").catch(() => null);
    return Boolean(doc && doc.auto_open);
  }
  async open({ reset = false } = {}) {
    if (this.root)
      return;
    if (reset) {
      try {
        localStorage.removeItem(DISMISS_KEY);
      } catch {}
      await api2("/v1/setup", { method: "POST", body: { action: "reset" } }).catch(() => null);
    }
    const [doc, llm] = await Promise.all([
      api2("/v1/setup").catch(() => null),
      api2("/v1/llm/providers").catch(() => null)
    ]);
    if (!doc)
      return;
    this.doc = doc;
    this.llm = llm;
    this.error = "";
    this.info = "";
    this.root = document.createElement("div");
    this.root.className = "ob";
    this.root.setAttribute("role", "dialog");
    this.root.setAttribute("aria-modal", "true");
    this.root.setAttribute("aria-label", "Set up Keyless");
    this.root.innerHTML = `
      <div class="ob-top">
        <span class="ob-brand-name">Keyless</span>
        <div class="ob-pips" aria-label="Setup progress">${doc.steps.map((step, idx) => `<button class="ob-pip" type="button" data-step="${esc4(step.id)}" aria-label="Step ${idx + 1}: ${esc4(step.title)}"></button>`).join("")}</div>
        <button class="ob-close" type="button" aria-label="Close">Skip for now</button>
      </div>
      <div class="ob-stage"></div>`;
    document.body.appendChild(this.root);
    query2(this.root, ".ob-close")?.addEventListener("click", () => this.close({ dismissed: true }));
    this.root.querySelectorAll(".ob-pip").forEach((pip) => {
      pip.addEventListener("click", () => {
        const target = pip.dataset.step;
        if (target && target !== this.step)
          this._goTo(target);
      });
    });
    document.addEventListener("keydown", this.keys);
    requestAnimationFrame(() => this.root?.classList.add("in"));
    this._render(doc.current, { first: true });
  }
  close({ dismissed = false } = {}) {
    if (!this.root)
      return;
    if (dismissed) {
      try {
        localStorage.setItem(DISMISS_KEY, "1");
      } catch {}
    }
    this._stopPoll();
    document.removeEventListener("keydown", this.keys);
    const root = this.root;
    this.root = null;
    this.card = null;
    root.classList.remove("in");
    root.classList.add("out");
    setTimeout(() => root.remove(), REDUCED ? 0 : 240);
    this.onClose();
  }
  _onKey(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      this.close({ dismissed: true });
      return;
    }
    if (event.key !== "Enter" || !this.root)
      return;
    const tag = event.target?.tagName;
    if (tag === "BUTTON" || tag === "INPUT" || tag === "SELECT")
      return;
    const button = query2(this.root, ".ob-primary:not([disabled])");
    if (!button)
      return;
    event.preventDefault();
    button.click();
  }
  _pips(stepId) {
    const steps = this.doc?.steps ?? [];
    const index = steps.findIndex((step) => step.id === stepId);
    this.root?.querySelectorAll(".ob-pip").forEach((el, i) => {
      el.classList.toggle("on", i === index);
      el.classList.toggle("past", i < index);
    });
  }
  _render(step, { first = false } = {}) {
    if (!this.root)
      return;
    this.step = step.id;
    this._pips(step.id);
    this.root.dataset.step = step.id;
    const stage = query2(this.root, ".ob-stage");
    if (!stage)
      return;
    const old = query2(stage, ".ob-card");
    const card = document.createElement("div");
    card.className = "ob-card";
    card.innerHTML = this._cardHtml(step);
    if (old && !first && !REDUCED) {
      old.classList.add("leave");
      setTimeout(() => old.remove(), 180);
    } else if (old) {
      old.remove();
    }
    stage.appendChild(card);
    requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add("enter")));
    this.card = card;
    this._wire(step);
    this.rowSig = rowSignature(this.doc?.permissions ?? []);
    this.modelSig = this._modelSignature();
    this._startPoll(step);
  }
  _modelSignature() {
    const m = this.doc?.model;
    if (!m)
      return "";
    return `${m.ready}:${m.state}:${m.job?.state ?? ""}:${Math.round(m.job?.percent ?? 0)}`;
  }
  _cardHtml(step) {
    const stepIndex = (this.doc?.steps ?? []).findIndex((s) => s.id === step.id);
    const showBack = stepIndex > 0;
    const rows = this.doc?.permissions ?? [];
    const restart = step.kind === "permissions" && rows.some((row) => row.needs_restart);
    let bodyHtml = "";
    if (step.kind === "intro") {
      bodyHtml = `
        ${INTRO_VISUAL}
        <h1 class="ob-title">${esc4(step.title)}</h1>
        <p class="ob-sub">${esc4(step.body)}</p>
        <div class="ob-pills">
          <div class="ob-pill"><strong>100% Hands-Free</strong><span>No push-to-talk key needed</span></div>
          <div class="ob-pill"><strong>Natural Language AI</strong><span>Speak naturally, no rigid commands</span></div>
          <div class="ob-pill"><strong>Private &amp; Local</strong><span>Mic &amp; camera stay on your device</span></div>
        </div>`;
    } else if (step.kind === "mode") {
      const selected = activeMode(this.doc);
      bodyHtml = `
        <h1 class="ob-title">${esc4(step.title)}</h1>
        <p class="ob-sub">${esc4(step.body)}</p>
        <div class="ob-modes" role="radiogroup" aria-label="Control mode">
          ${CONTROL_MODES.map((m) => `
            <button class="ob-mode-card${m.id === selected ? " selected" : ""}" type="button" role="radio" aria-checked="${m.id === selected}" data-ob-mode="${esc4(m.id)}">
              <div class="ob-mode-head">
                <strong>${esc4(m.title)}</strong>
                <span class="ob-badge">${esc4(m.badge)}</span>
              </div>
              <p>${esc4(m.body)}</p>
            </button>`).join("")}
        </div>`;
    } else if (step.kind === "permissions") {
      bodyHtml = `
        <h1 class="ob-title">${esc4(step.title)}</h1>
        <p class="ob-sub">${esc4(step.body)}</p>
        ${this._rowsHtml(rows)}
        ${restart ? '<button class="ob-btn ob-primary ob-restart" type="button" data-ob-restart>Restart Keyless to apply</button>' : ""}`;
    } else if (step.kind === "ai") {
      bodyHtml = `
        <h1 class="ob-title">${esc4(step.title)}</h1>
        <p class="ob-sub">${esc4(step.body)}</p>
        ${this._aiStepHtml()}`;
    } else {
      const modeInfo = CONTROL_MODES.find((m) => m.id === activeMode(this.doc)) ?? CONTROL_MODES[0];
      bodyHtml = `
        ${BURST}
        <h1 class="ob-title">${esc4(step.title)}</h1>
        <p class="ob-sub">${esc4(step.body)}</p>
        <div class="ob-summary">
          <div class="ob-summary-row"><span>Mode</span><strong>${esc4(modeInfo.title)}</strong></div>
          <div class="ob-summary-row"><span>Speech model</span><strong>${this.doc?.model?.ready ? "Ready offline" : "Download anytime in Settings"}</strong></div>
          <div class="ob-summary-row"><span>AI provider</span><strong>${esc4(this._activeProviderName())}</strong></div>
        </div>`;
    }
    return `
      ${bodyHtml}
      ${this.info ? `<p class="ob-info" role="status">${esc4(this.info)}</p>` : ""}
      ${this.error ? `<p class="ob-note" role="alert">${esc4(this.error)}</p>` : ""}
      <div class="ob-actions">
        ${showBack ? '<button class="ob-btn ob-ghost" type="button" data-ob-back>Back</button>' : ""}
        <button class="ob-btn ob-primary" type="button" data-ob-advance>${esc4(step.primary)}</button>
      </div>`;
  }
  _activeProviderName() {
    if (!this.llm)
      return "Auto";
    const found = this.llm.providers.find((p) => p.id === this.llm?.active_id);
    return found ? found.name : this.llm.active_id || "Auto";
  }
  _rowsHtml(rows) {
    if (!rows.length) {
      return '<div class="ob-empty-ok">All required system permissions are ready.</div>';
    }
    return `<div class="ob-rows">${rows.map((row) => {
      const granted = row.state === "granted";
      const action = granted ? `<span class="ob-row-state is-ok">${row.needs_restart ? "Allowed (restart)" : "Granted"}</span>` : `<button class="ob-row-action is-primary" type="button" data-ob-allow="${esc4(row.id)}">${row.state === "denied" ? "Open Settings" : "Allow"}</button>`;
      return `<div class="ob-row${granted ? " is-granted" : ""}">
          <span class="ob-dot" aria-hidden="true"></span>
          <span class="ob-row-text"><strong>${esc4(row.title || row.id)}</strong><small>${esc4(row.detail || "")}</small></span>
          ${action}</div>`;
    }).join("")}</div>`;
  }
  _aiStepHtml() {
    const model = this.doc?.model;
    const job = model?.job;
    const busy = Boolean(job && (job.state === "downloading" || job.state === "verifying"));
    const pct = Math.max(0, Math.min(100, Math.round(job?.percent ?? 0)));
    const modelAction = model?.ready ? '<span class="ob-row-state is-ok">Ready offline</span>' : busy ? `<span class="ob-row-state">${job?.state === "verifying" ? "Verifying..." : `${pct}%`}</span>` : '<button class="ob-row-action is-primary" type="button" data-ob-dl-model>Download</button>';
    const providers = this.llm?.providers ?? [];
    const activeId = this.llm?.active_id ?? "";
    const llmHtml = providers.length ? `<div class="ob-llm-grid">${providers.slice(0, 6).map((p) => `
          <button class="ob-llm-chip${p.id === activeId ? " selected" : ""}" type="button" data-ob-llm="${esc4(p.id)}">
            <span>${esc4(p.name)}</span>
            <small>${p.ready ? "Ready" : "Configure"}</small>
          </button>`).join("")}</div>` : '<p class="ob-row-sub">Configure an AI provider anytime in Settings → AI.</p>';
    return `
      <div class="ob-rows">
        <div class="ob-row${model?.ready ? " is-granted" : ""}" data-ob-model-row>
          <span class="ob-dot" aria-hidden="true"></span>
          <span class="ob-row-text">
            <strong>Offline Speech Model</strong>
            <small>${esc4(model?.display_name || model?.name || "Parakeet offline speech recognition")}</small>
          </span>
          <span data-ob-model-action>${modelAction}</span>
        </div>
        <div class="ob-progress" data-ob-progress-wrap ${busy ? "" : "hidden"}><span data-ob-progress-bar style="width:${pct}%"></span></div>
      </div>
      <div class="ob-section-label">Natural-language AI provider</div>
      ${llmHtml}`;
  }
  _wire(step) {
    if (!this.card)
      return;
    query2(this.card, "[data-ob-back]")?.addEventListener("click", () => {
      this._stepAction("back");
    });
    query2(this.card, "[data-ob-advance]")?.addEventListener("click", () => {
      if (step.kind === "done") {
        this._finishAndStart();
      } else {
        this._stepAction("advance");
      }
    });
    this.card.querySelectorAll("[data-ob-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const chosen = CONTROL_MODES.find((m) => m.id === btn.dataset.obMode);
        if (chosen)
          this._selectMode(chosen);
      });
    });
    this.card.querySelectorAll("[data-ob-allow]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._allow(btn);
      });
    });
    query2(this.card, "[data-ob-restart]")?.addEventListener("click", (ev) => {
      const btn = ev.currentTarget;
      if (btn instanceof HTMLButtonElement)
        this._restart(btn);
    });
    query2(this.card, "[data-ob-dl-model]")?.addEventListener("click", () => {
      this._downloadModel();
    });
    this.card.querySelectorAll("[data-ob-llm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.obLlm;
        if (id)
          this._selectLlm(id);
      });
    });
  }
  async _selectMode(mode) {
    this.error = "";
    this.info = "";
    try {
      await api2("/v1/ui/action", { method: "POST", body: { action: "set_config", arg: mode.patch } });
      if (this.doc) {
        this.doc = { ...this.doc, config: { ...mode.patch } };
        this._render(this.doc.current, { first: true });
      }
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      if (this.doc)
        this._render(this.doc.current, { first: true });
    }
  }
  async _selectLlm(id) {
    this.error = "";
    try {
      this.llm = await api2("/v1/llm/select", { method: "POST", body: { id } });
      if (this.doc)
        this._render(this.doc.current, { first: true });
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      if (this.doc)
        this._render(this.doc.current, { first: true });
    }
  }
  _patchModelProgress(doc) {
    if (!this.card)
      return;
    const model = doc.model;
    const job = model?.job;
    const busy = Boolean(job && (job.state === "downloading" || job.state === "verifying"));
    const pct = Math.max(0, Math.min(100, Math.round(job?.percent ?? 0)));
    const row = query2(this.card, "[data-ob-model-row]");
    const actionWrap = query2(this.card, "[data-ob-model-action]");
    const progWrap = query2(this.card, "[data-ob-progress-wrap]");
    const progBar = query2(this.card, "[data-ob-progress-bar]");
    if (row)
      row.classList.toggle("is-granted", Boolean(model?.ready));
    if (progWrap)
      progWrap.hidden = !busy;
    if (progBar)
      progBar.style.width = `${pct}%`;
    if (actionWrap) {
      if (model?.ready) {
        actionWrap.innerHTML = '<span class="ob-row-state is-ok">Ready offline</span>';
      } else if (busy) {
        actionWrap.innerHTML = `<span class="ob-row-state">${job?.state === "verifying" ? "Verifying..." : `${pct}%`}</span>`;
      } else {
        actionWrap.innerHTML = '<button class="ob-row-action is-primary" type="button" data-ob-dl-model>Download</button>';
        query2(actionWrap, "[data-ob-dl-model]")?.addEventListener("click", () => {
          this._downloadModel();
        });
      }
    }
  }
  async _downloadModel() {
    this.error = "";
    try {
      await api2("/v1/ui/action", { method: "POST", body: { action: "models_download" } });
      await this._refresh(false);
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      if (this.doc)
        this._render(this.doc.current, { first: true });
    }
  }
  async _allow(button) {
    if (!this.card)
      return;
    this.error = "";
    this.info = "";
    const pid = button.dataset.obAllow ?? "";
    this.card.querySelectorAll("[data-ob-allow]").forEach((other) => {
      other.disabled = true;
    });
    try {
      if (this.doc?.host === "linux" && pid === "input_injection") {
        const res = await api2("/v1/permissions/input", { method: "POST", body: {} });
        if (!res.ok)
          this.error = res.message || res.manual_command || "Could not grant input access.";
        else
          this.info = res.message || "Input access granted.";
      } else {
        await api2("/v1/permissions/setup/request", {
          method: "POST",
          body: { id: pid }
        });
      }
    } catch (error) {
      this.error = error instanceof Error ? error.message : String(error);
    }
    await this._refresh(true);
  }
  async _stepAction(action) {
    this.error = "";
    this.info = "";
    const doc = await api2("/v1/setup", { method: "POST", body: { action } }).catch(() => null);
    if (!doc) {
      this.error = "Keyless did not respond. Try again.";
      if (this.doc)
        this._render(this.doc.current, { first: true });
      return;
    }
    this.doc = doc;
    if (doc.current.kind === "ai" && !this.llm) {
      this.llm = await api2("/v1/llm/providers").catch(() => null);
    }
    this._render(doc.current);
  }
  async _goTo(step) {
    this.error = "";
    this.info = "";
    const doc = await api2("/v1/setup", { method: "POST", body: { action: "go_to", step } }).catch(() => null);
    if (!doc)
      return;
    this.doc = doc;
    this._render(doc.current);
  }
  async _finishAndStart() {
    try {
      localStorage.setItem(DISMISS_KEY, "1");
    } catch {}
    await api2("/v1/setup", { method: "POST", body: { action: "complete" } }).catch(() => {});
    if (activeMode(this.doc) === "silent") {
      await api2("/v1/gaze/start", { method: "POST", body: {} }).catch(() => {});
    }
    await api2("/v1/ui/action", { method: "POST", body: { action: "start" } }).catch(() => {});
    this.close();
  }
  _startPoll(step) {
    this._stopPoll();
    if (step.kind === "permissions" || step.kind === "ai") {
      this.poll = window.setInterval(() => {
        this._refresh();
      }, POLL_MS);
    }
  }
  _stopPoll() {
    if (this.poll !== null) {
      window.clearInterval(this.poll);
      this.poll = null;
    }
  }
  async _refresh(force = false) {
    if (!this.root)
      return;
    const doc = await api2("/v1/setup").catch(() => null);
    if (!doc || !this.root)
      return;
    this.doc = doc;
    if (doc.current.id !== this.step) {
      this._render(doc.current);
      return;
    }
    const nextRowSig = rowSignature(doc.permissions ?? []);
    const nextModelSig = this._modelSignature();
    if (doc.current.kind === "ai" && !force && nextModelSig !== this.modelSig && this.card) {
      this.modelSig = nextModelSig;
      this._patchModelProgress(doc);
      return;
    }
    if (force || nextRowSig !== this.rowSig || nextModelSig !== this.modelSig) {
      this._render(doc.current, { first: true });
    }
  }
  async _restart(button) {
    button.disabled = true;
    button.textContent = "Restarting...";
    try {
      await api2("/v1/app/restart", { method: "POST", body: {} });
    } catch {}
    for (let attempt = 0;attempt < 40; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      try {
        await api2("/v1/status");
        await api2("/v1/start", { method: "POST", body: {} }).catch(() => {});
        location.reload();
        return;
      } catch {}
    }
    button.disabled = false;
    button.textContent = "Restart Keyless to apply";
  }
}

// ts/voice-hud.ts
var COLS = 44;
var ROWS = 7;
var PITCH = 7;
var PLATE_W = COLS * PITCH + 20;
var PLATE_H = ROWS * PITCH + 16;
var VERT = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  vUv = vec2(p.x, 1.0 - p.y);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;
var FRAG = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform vec2 uRes;
uniform float uDpr;
uniform vec2 uPlate;
uniform float uPitch;
uniform float uGlow;
uniform float uLive;
uniform float uOpacity;
uniform vec3 uBase;
uniform vec3 uCore;
uniform vec4 uPlateCol;
uniform vec4 uRim;
uniform vec4 uShadow;
uniform sampler2D uDots;

float sstep(float a, float b, float x) { float t = clamp((x - a) / (b - a), 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }
float roundedBox(vec2 p, vec2 h, float r) { vec2 q = abs(p) - h + r; return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r; }
float coverage(float d, float s) { return sstep(s, -s, d); }
void composite(inout vec4 dst, vec3 c, float a) { a = clamp(a, 0.0, 1.0); dst = vec4(c * a + dst.rgb * (1.0 - a), a + dst.a * (1.0 - a)); }

void main() {
  vec2 position = vUv * uRes;
  vec2 point = (position - uRes * 0.5) / uDpr;
  float aa = 0.75 / uDpr + 0.1;
  vec2 halfSize = uPlate * 0.5;
  float radius = halfSize.y;
  float dist = roundedBox(point, halfSize, radius);
  float shape = coverage(dist, aa);
  vec4 result = vec4(0.0);
  float sd = roundedBox(point - vec2(0.0, 3.0), halfSize, radius);
  composite(result, uShadow.rgb, uShadow.a * (0.5 - 0.5 * tanh(sd / 6.5)));
  composite(result, uPlateCol.rgb, uPlateCol.a * shape);
  composite(result, uRim.rgb, uRim.a * coverage(abs(dist) - 0.3, aa));
  if (uGlow > 0.01) {
    float reach = 34.0 + 20.0 * uGlow;
    float t = clamp(length(point) / (reach * 3.0), 0.0, 1.0);
    vec3 mid = mix(uBase, uCore, 0.5);
    composite(result, mix(mid, uBase, t), 0.3 * 0.55 * min(1.0, uGlow) * (1.0 - t) * shape);
  }
  vec2 centerOffset = vec2(float(${COLS}) - 1.0, float(${ROWS}) - 1.0) * 0.5;
  int i0 = int(floor((point.x) / uPitch + centerOffset.x + 0.5));
  int j0 = int(floor(point.y / uPitch + centerOffset.y + 0.5));
  float presence = 0.5 + 0.5 * uLive;
  for (int dj = -1; dj <= 1; dj++) {
    for (int di = -1; di <= 1; di++) {
      int i = i0 + di; int j = j0 + dj;
      if (i < 0 || j < 0 || i >= ${COLS} || j >= ${ROWS}) continue;
      vec2 center = (vec2(float(i), float(j)) - centerOffset) * uPitch;
      float cap = -roundedBox(center, halfSize, radius);
      float mask = sstep(1.4, 4.6, cap);
      if (mask <= 0.0) continue;
      vec2 v = texelFetch(uDots, ivec2(i, j), 0).rg;
      float power = max(v.x, 1e-5);
      float fresh = v.y;
      float row = abs(center.y) / halfSize.y;
      float floorA = 0.07 * (1.0 - 0.7 * sstep(0.35, 0.95, row)) * presence;
      float alpha = floorA + (0.96 - floorA) * pow(power, 0.9 * mix(1.4, 1.0, fresh));
      float dotR = (0.25 + 0.17 * pow(power, 0.6)) * mix(1.0, mix(0.82, 1.0, fresh), sstep(0.03, 0.2, power)) * uPitch;
      float core = clamp(power * power * 1.1, 0.0, 0.9) * mix(0.3, 1.0, fresh);
      vec3 col = mix(uBase, uCore, core);
      float fc = length(point - center);
      if (power > 0.05) composite(result, col, 0.132 * power * power * mask * shape * coverage(fc - dotR * 2.0, aa));
      composite(result, col, alpha * mask * shape * coverage(fc - dotR, aa));
    }
  }
  result *= uOpacity;
  vec2 pix = floor(position);
  float n1 = fract(52.9829189 * fract(dot(pix, vec2(0.06711056, 0.00583715))));
  float n2 = fract(52.9829189 * fract(dot(pix + vec2(17.0, 31.0), vec2(0.06711056, 0.00583715))));
  float dith = ((n1 - n2) / 255.0) * result.a;
  result = vec4(clamp(result.rgb + vec3(dith), 0.0, result.a), result.a);
  outColor = result;
}`;
function compile(gl, type, src) {
  const sh = gl.createShader(type);
  if (!sh)
    throw new Error("shader");
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    throw new Error(gl.getShaderInfoLog(sh) || "shader");
  }
  return sh;
}

class DotScope {
  cols = COLS;
  rows = ROWS;
  hist = new Float32Array(COLS / 2 + 1);
  value = new Float32Array(COLS * ROWS);
  fresh = new Float32Array(COLS * ROWS);
  amp = 0;
  t = 0;
  acc = 0;
  bytes = new Uint8Array(COLS * ROWS * 2);
  step(dt, rms) {
    const db = 20 * Math.log10(Math.max(rms, 0.00001));
    const norm = Math.max(0, Math.min(1, (db + 55) / 45));
    const target = Math.pow(norm, 0.85);
    const k = target > this.amp ? 1 - Math.exp(-dt * 24) : 1 - Math.exp(-dt * 7);
    this.amp += (target - this.amp) * k;
    this.t += dt;
    this.acc += dt;
    const rate = 1 / 48;
    while (this.acc >= rate) {
      this.acc -= rate;
      for (let i = this.hist.length - 1;i > 0; i -= 1) {
        this.hist[i] = this.hist[i - 1] ?? 0;
      }
      this.hist[0] = this.amp;
    }
    const decay = Math.exp(-dt * 8.5);
    const freshDecay = Math.exp(-dt * 12);
    const midC = (this.cols - 1) * 0.5;
    const midR = (this.rows - 1) * 0.5;
    for (let j = 0;j < this.rows; j += 1) {
      for (let i = 0;i < this.cols; i += 1) {
        const idx = j * this.cols + i;
        this.value[idx] = (this.value[idx] ?? 0) * decay;
        this.fresh[idx] = (this.fresh[idx] ?? 0) * freshDecay;
        const dist = Math.abs(i - midC);
        const hIdx = Math.min(this.hist.length - 1, Math.floor(dist));
        const env = (this.hist[hIdx] ?? 0) * Math.max(0.15, 1 - dist / (midC + 4));
        const w1 = Math.sin(this.t * 8.5 - dist * 0.42) * env * midR * 0.92;
        const w2 = Math.sin(this.t * 6.2 - dist * 0.31 + 2.1) * env * midR * 0.72;
        const y = j - midR;
        const d1 = Math.abs(y - w1);
        const d2 = Math.abs(y - w2);
        const hit = Math.max(Math.exp(-d1 * d1 * 2.2) * (0.12 + 0.88 * env), Math.exp(-d2 * d2 * 2.4) * (0.08 + 0.72 * env));
        if (hit > (this.value[idx] ?? 0)) {
          this.value[idx] = hit;
          this.fresh[idx] = Math.min(1, hit * 1.15);
        }
      }
    }
  }
  texels() {
    for (let k = 0;k < this.value.length; k += 1) {
      this.bytes[k * 2] = Math.round(Math.max(0, Math.min(1, this.value[k] ?? 0)) * 255);
      this.bytes[k * 2 + 1] = Math.round(Math.max(0, Math.min(1, this.fresh[k] ?? 0)) * 255);
    }
    return this.bytes;
  }
}

class Renderer {
  canvas;
  gl;
  prog;
  vao;
  tex;
  locs = new Map;
  constructor(canvas) {
    this.canvas = canvas;
    const gl = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false });
    if (!gl)
      throw new Error("webgl2 unavailable");
    this.gl = gl;
    const prog = gl.createProgram();
    if (!prog)
      throw new Error("program");
    gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(prog) || "link");
    }
    this.prog = prog;
    this.vao = gl.createVertexArray();
    this.tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, this.tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG8, COLS, ROWS, 0, gl.RG, gl.UNSIGNED_BYTE, null);
  }
  u(name) {
    if (!this.locs.has(name)) {
      this.locs.set(name, this.gl.getUniformLocation(this.prog, name));
    }
    return this.locs.get(name) ?? null;
  }
  draw(scope, glow, live) {
    const gl = this.gl;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.round(this.canvas.clientWidth * dpr);
    const h = Math.round(this.canvas.clientHeight * dpr);
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(this.prog);
    gl.bindVertexArray(this.vao);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.tex);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, COLS, ROWS, gl.RG, gl.UNSIGNED_BYTE, scope.texels());
    gl.uniform1i(this.u("uDots"), 0);
    gl.uniform2f(this.u("uRes"), w, h);
    gl.uniform1f(this.u("uDpr"), dpr);
    gl.uniform2f(this.u("uPlate"), PLATE_W, PLATE_H);
    gl.uniform1f(this.u("uPitch"), PITCH);
    gl.uniform1f(this.u("uGlow"), glow);
    gl.uniform1f(this.u("uLive"), live);
    gl.uniform1f(this.u("uOpacity"), 1);
    gl.uniform3f(this.u("uBase"), 0.435, 0.878, 0.659);
    gl.uniform3f(this.u("uCore"), 0.93, 1, 0.96);
    gl.uniform4f(this.u("uPlateCol"), 0.039, 0.055, 0.05, 0.96);
    gl.uniform4f(this.u("uRim"), 0.93, 0.91, 0.85, 0.16);
    gl.uniform4f(this.u("uShadow"), 0, 0, 0, 0.5);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
var PHASE_LABELS = {
  thinking: "Thinking",
  acting: "Action",
  responding: "Assistant",
  error: "Error"
};
function initVoiceHud() {
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  const hud = document.createElement("div");
  hud.className = "voice-hud";
  hud.setAttribute("role", "status");
  hud.setAttribute("aria-live", "polite");
  hud.hidden = true;
  hud.innerHTML = `
    <canvas class="voice-hud-scope" aria-hidden="true" style="width:${PLATE_W}px;height:${PLATE_H + 14}px"></canvas>
    <div class="voice-hud-text" hidden></div>
    <div class="voice-hud-card" hidden>
      <div class="voice-hud-card-head">
        <span class="voice-hud-badge"></span>
        <span class="voice-hud-reason"></span>
        <button class="voice-hud-close" type="button" aria-label="Dismiss">&times;</button>
      </div>
      <div class="voice-hud-resp"></div>
    </div>
  `;
  document.body.appendChild(hud);
  const canvas = hud.querySelector("canvas");
  const textNode = hud.querySelector(".voice-hud-text");
  const cardNode = hud.querySelector(".voice-hud-card");
  const badgeNode = hud.querySelector(".voice-hud-badge");
  const reasonNode = hud.querySelector(".voice-hud-reason");
  const respNode = hud.querySelector(".voice-hud-resp");
  const closeBtn = hud.querySelector(".voice-hud-close");
  if (!canvas || !textNode || !cardNode || !badgeNode || !reasonNode || !respNode || !closeBtn)
    return;
  const textEl = textNode;
  const cardEl = cardNode;
  const badgeEl = badgeNode;
  const reasonEl = reasonNode;
  const respEl = respNode;
  let renderer = null;
  try {
    renderer = new Renderer(canvas);
  } catch {
    renderer = null;
  }
  const scope = new DotScope;
  const st = {
    rms: 0,
    text: "",
    final: true,
    active: false,
    quietFor: 9,
    lastSeq: -1,
    shownAt: 0,
    assistant: null,
    lastAssistantSeq: -1,
    assistantAt: 0,
    dismissedSeq: -1,
    last: performance.now()
  };
  closeBtn.addEventListener("click", () => {
    st.dismissedSeq = st.lastAssistantSeq;
    cardEl.hidden = true;
  });
  liveSource("/v1/voice/stream", (es) => es.addEventListener("voice", (e) => {
    try {
      const f = JSON.parse(e.data);
      st.rms = f.rms || 0;
      if (f.seq !== st.lastSeq) {
        if (st.lastSeq !== -1 && f.text && f.age_s != null && f.age_s < 3) {
          st.text = f.text;
          st.final = f.final;
          st.shownAt = performance.now();
        }
        st.lastSeq = f.seq;
      }
      const a = f.assistant;
      if (a && a.seq && a.seq !== st.lastAssistantSeq) {
        if (st.lastAssistantSeq !== -1 || a.age_s != null && a.age_s < 6) {
          st.assistant = a;
          st.assistantAt = performance.now();
        }
        st.lastAssistantSeq = a.seq;
      }
    } catch {}
  }));
  function frame(now) {
    const dt = Math.min(0.05, (now - st.last) / 1000);
    st.last = now;
    scope.step(dt, reduce ? Math.min(st.rms, 0.02) : st.rms);
    const loud = st.rms > 0.012;
    if (loud)
      st.quietFor = 0;
    else
      st.quietFor += dt;
    const recent = Boolean(st.text && now - st.shownAt < (st.final ? 4500 : 2500));
    const a = st.assistant;
    const aWindow = a && a.phase === "thinking" ? 20000 : 12000;
    const showAssistant = Boolean(a && a.phase && a.phase !== "idle" && a.seq !== st.dismissedSeq && now - st.assistantAt < aWindow);
    const active = loud || st.quietFor < 0.9 || recent || showAssistant;
    if (active && !st.active) {
      st.active = true;
      hud.hidden = false;
      requestAnimationFrame(() => hud.classList.add("on"));
    }
    if (!active && st.active) {
      st.active = false;
      hud.classList.remove("on");
      setTimeout(() => {
        if (!st.active)
          hud.hidden = true;
      }, 260);
    }
    if (st.active) {
      textEl.textContent = recent ? st.text : "";
      textEl.classList.toggle("partial", !st.final);
      textEl.hidden = !recent;
      if (showAssistant && a) {
        cardEl.hidden = false;
        cardEl.dataset.phase = a.phase || "";
        badgeEl.textContent = PHASE_LABELS[a.phase] ?? (a.phase || "Assistant");
        reasonEl.textContent = a.reasoning || "";
        const body = a.response || (a.phase === "thinking" ? a.transcript || "Working on it..." : "");
        respEl.textContent = body;
        respEl.hidden = !body;
      } else {
        cardEl.hidden = true;
      }
      if (renderer)
        renderer.draw(scope, Math.min(1, scope.amp * 2), Math.min(1, scope.amp * 1.4));
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

// ts/app.ts
var SETTINGS_TABS = [
  { id: "general", label: "General" },
  { id: "llm", label: "AI" },
  { id: "commands", label: "Commands" }
];
var IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
var VIEW_KINDS = ["home", "gaze", "sessions", "activity", "debug", "settings"];
var EMPTY_RECALL = {
  sessions: 0,
  clicks: 0,
  hits: 0,
  overall_recall: null,
  gate_met: false,
  per_app: []
};
var state = {
  route: { kind: "home" },
  host: IS_MAC ? "macos" : "linux",
  status: { state: "stopped", detail: "" },
  gaze: null,
  cameraMode: "auto",
  gazeTrail: [],
  recall: null,
  sessions: [],
  selection: { kind: "none" },
  eventFilter: "all",
  history: [],
  config: {},
  schema: [],
  models: null,
  llmProviders: null,
  llmOptions: null,
  llmOptionsLoading: false,
  rig: null,
  deleteState: "idle",
  note: "",
  commands: null,
  setupPoll: null,
  activityOpen: new Set,
  activityLimit: 25,
  activityTimer: null
};
function payloadError(payload, status) {
  if (typeof payload === "object" && payload !== null && "error" in payload) {
    const error = payload.error;
    if (typeof error === "string" && error)
      return error;
  }
  return `HTTP ${status}`;
}
function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}
async function api3(path, opts = {}) {
  const body = opts.body === undefined || typeof opts.body === "string" ? opts.body : JSON.stringify(opts.body);
  const ctrl = new AbortController;
  const timer = window.setTimeout(() => ctrl.abort(), 8000);
  let res;
  try {
    res = await fetch(path, {
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      ...opts,
      body,
      signal: ctrl.signal
    });
  } finally {
    window.clearTimeout(timer);
  }
  let payload = {};
  try {
    payload = await res.json();
  } catch {
    payload = {};
  }
  if (!res.ok)
    throw new Error(payloadError(payload, res.status));
  return payload;
}
function byId(id) {
  return document.getElementById(id);
}
function query3(root, selector) {
  return root.querySelector(selector);
}
function esc5(value) {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
}
function isViewKind(value) {
  return VIEW_KINDS.includes(value);
}
function isSettingsTab(value) {
  return SETTINGS_TABS.some((tab) => tab.id === value);
}
function isEventFilter(value) {
  return value === "all" || value === "clicks" || value === "missed" || value === "rejected";
}
function permissionFix(message) {
  if (/camera/i.test(message))
    return { id: "camera", label: "Allow camera" };
  if (/microphone|audio input/i.test(message))
    return { id: "microphone", label: "Allow microphone" };
  if (/screen recording|screen capture/i.test(message)) {
    return { id: "screen_capture", label: "Allow screen recording" };
  }
  if (/accessibility|input monitoring|not authorized|permission|denied|tcc/i.test(message)) {
    return { id: "accessibility", label: "Allow access" };
  }
  return null;
}
function showError(title, message, options = {}) {
  const callout = byId("error-callout");
  const titleEl = byId("error-title");
  const bodyEl = byId("error-body");
  if (!callout || !titleEl || !bodyEl)
    return;
  const fix = options.action ?? permissionFix(message);
  titleEl.textContent = title;
  bodyEl.textContent = message.trim();
  const grantBtn = byId("error-grant-btn");
  const actions = grantBtn?.parentElement;
  if (grantBtn) {
    grantBtn.hidden = !options.showGrant || Boolean(fix);
    grantBtn.textContent = state.host === "macos" ? "Open System Settings" : "Grant input access";
  }
  actions?.querySelectorAll("[data-error-action]").forEach((button) => button.remove());
  if (fix && actions) {
    const button = document.createElement("button");
    button.className = "btn btn-primary btn-sm";
    button.type = "button";
    button.dataset.errorAction = "id" in fix ? fix.id : "action";
    button.textContent = fix.label;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        if ("run" in fix)
          await fix.run();
        else
          await api3("/v1/permissions/setup/request", { method: "POST", body: { id: fix.id } });
        clearError();
        await refreshCore();
        renderView();
      } catch (error) {
        button.disabled = false;
        showError("Could not allow access", errorMessage(error));
      }
    });
    actions.prepend(button);
  }
  const cmdWrap = byId("error-cmd-wrap");
  const cmdText = byId("error-cmd-text");
  if (cmdWrap && cmdText) {
    cmdText.textContent = options.command ?? "";
    cmdWrap.hidden = !options.command;
  }
  callout.hidden = false;
}
function clearError() {
  const callout = byId("error-callout");
  if (callout)
    callout.hidden = true;
}
async function copyText(text, button) {
  try {
    await navigator.clipboard.writeText(text);
    if (button) {
      const previous = button.textContent;
      button.textContent = "Copied";
      setTimeout(() => {
        button.textContent = previous;
      }, 1400);
    }
  } catch {
    showError("Clipboard unavailable", text);
  }
}
var VOICE_COPY = {
  listening: {
    dot: "ok",
    chip: "Voice on",
    button: "Listening. Press to pause.",
    body: () => "Say “click”, “scroll down” or “undo that”."
  },
  paused: {
    dot: "warn",
    chip: "Voice paused",
    button: "Paused. Press to start listening.",
    body: () => "Press the big button to start again."
  },
  error: {
    dot: "err",
    chip: "Needs attention",
    button: "Press to start listening.",
    body: (detail) => esc5(detail || "Open Settings, then More settings, for details.")
  },
  stopped: {
    dot: "",
    chip: "Not started",
    button: "Press to start listening.",
    body: () => "Press the big button to start listening."
  }
};
function currentControlMode() {
  if (Boolean(state.config["silent_blink_mode"]))
    return "silent";
  if (Boolean(state.config["wake_word_enabled"]))
    return "wake";
  return "voice";
}
function controlModePatch(mode) {
  if (mode === "silent") {
    return { always_on_voice: false, wake_word_enabled: false, silent_blink_mode: true };
  }
  if (mode === "wake") {
    return { always_on_voice: true, wake_word_enabled: true, silent_blink_mode: false };
  }
  return { always_on_voice: true, wake_word_enabled: false, silent_blink_mode: false };
}
async function setControlMode(mode) {
  const wasListening = state.status.state === "listening";
  const patch = controlModePatch(mode);
  const res = await api3("/v1/ui/action", {
    method: "POST",
    body: { action: "set_config", arg: patch }
  });
  if (res.result?.config)
    state.config = res.result.config;
  else
    Object.assign(state.config, patch);
  if (mode === "silent" && !state.gaze?.running) {
    await api3("/v1/gaze/start", { method: "POST", body: {} }).catch(() => {});
  }
  if (wasListening) {
    await api3("/v1/ui/action", { method: "POST", body: { action: "pause" } }).catch(() => {});
    await api3("/v1/ui/action", { method: "POST", body: { action: "start" } }).catch(() => {});
  }
  await refreshCore();
}
function voiceCopy(status) {
  const mode = currentControlMode();
  if (status.state === "listening" && mode === "silent") {
    return {
      dot: "ok",
      chip: "Silent mode",
      button: "Pause silent mode",
      body: () => "Mic & TTS off. Long blink: Yes · Head L/R: Next/Navigate · Head U/D: Scroll."
    };
  }
  if (status.state === "listening" && mode === "wake") {
    return {
      dot: "ok",
      chip: "Wake word",
      button: "Pause listening",
      body: () => 'Say "Hey Keyless" followed by any natural request.'
    };
  }
  return VOICE_COPY[status.state];
}
function updateChrome() {
  const copy = voiceCopy(state.status);
  const dot = byId("sidebar-dot");
  if (dot)
    dot.className = `led ${copy.dot}`;
  const label = byId("sidebar-state");
  if (label)
    label.textContent = copy.chip;
  const wrap = byId("side-status");
  if (wrap)
    wrap.title = copy.chip;
}
async function refreshCore() {
  const [status, gaze, llm] = await Promise.all([
    api3("/v1/status").catch(() => state.status),
    api3("/v1/gaze/status").catch(() => state.gaze),
    api3("/v1/llm/providers").catch(() => state.llmProviders)
  ]);
  state.status = status;
  state.gaze = gaze;
  state.llmProviders = llm;
  if (gaze?.rig)
    state.rig = gaze.rig;
  updateChrome();
}
function routeFromHash() {
  const [view, tab] = location.hash.slice(1).split("/");
  if (view === "settings") {
    return {
      kind: "settings",
      pane: { tab: tab && isSettingsTab(tab) ? tab : "general" }
    };
  }
  return view && isViewKind(view) && view !== "settings" ? { kind: view } : { kind: "home" };
}
function sidebarRoute(value) {
  if (value === "settings")
    return { kind: "settings", pane: { tab: "general" } };
  return value && isViewKind(value) && value !== "settings" ? { kind: value } : null;
}
function syncHash() {
  const route = state.route;
  const hash = route.kind === "settings" && route.pane.tab !== "general" ? `settings/${route.pane.tab}` : route.kind;
  if (location.hash !== `#${hash}`)
    history.replaceState(null, "", `#${hash}`);
}
function syncSideLinks(kind) {
  document.querySelectorAll(".side-link").forEach((button) => {
    const active = button.dataset.view === kind;
    button.classList.toggle("active", active);
    if (active)
      button.setAttribute("aria-current", "page");
    else
      button.removeAttribute("aria-current");
  });
}
var navSeq = 0;
async function goTo(route) {
  const seq = ++navSeq;
  if (route.kind === "settings" && state.route.kind !== "settings") {
    state.deleteState = "idle";
    state.note = "";
  }
  state.route = route;
  syncHash();
  syncSideLinks(route.kind);
  renderView();
  if (route.kind === "sessions") {
    await loadSessionsList();
  } else if (route.kind === "gaze") {
    await refreshCore();
  } else if (route.kind === "activity") {
    const history2 = await api3("/v1/history?limit=100").catch(() => ({
      actions: []
    }));
    if (seq !== navSeq)
      return;
    state.history = history2.actions;
  } else if (route.kind === "debug") {
    const snap = await api3("/v1/debug/agent?limit=100").catch(() => null);
    if (seq !== navSeq)
      return;
    setDebugSnapshot(snap);
  } else if (route.kind === "settings") {
    const [config, schema, models, llm] = await Promise.all([
      api3("/v1/config").catch(() => state.config),
      api3("/v1/config/schema").catch(() => ({
        schema_version: 1,
        host: state.host,
        settings: state.schema
      })),
      api3("/v1/models").catch(() => null),
      api3("/v1/llm/providers").catch(() => state.llmProviders)
    ]);
    if (seq !== navSeq)
      return;
    state.config = config;
    state.host = schema.host;
    state.schema = schema.settings;
    state.models = models ? models.model : state.models;
    state.llmProviders = llm;
    if (state.route.kind === "settings" && state.route.pane.tab === "llm" && llm && (!state.llmOptions || state.llmOptions.id !== llm.active_id)) {
      loadLlmOptions(llm.active_id);
    }
  }
  if (seq === navSeq)
    renderView();
}
function renderView() {
  if (state.route.kind !== "gaze")
    eyesStop();
  if (state.route.kind !== "debug")
    stopDebugStream();
  const root = byId("view-root");
  if (!root)
    return;
  const route = state.route;
  if (route.kind === "home")
    renderHome(root);
  else if (route.kind === "gaze")
    renderGaze(root);
  else if (route.kind === "sessions")
    renderSessions(root);
  else if (route.kind === "activity")
    renderActivity(root);
  else if (route.kind === "debug") {
    renderDebugView(root);
    startDebugStream(root);
  } else
    renderSettings(root, route.pane);
}
function initResizeRedraw() {
  window.addEventListener("resize", () => {
    if (state.route.kind === "gaze")
      eyesDraw();
    if (state.route.kind === "sessions")
      drawSessionCanvas();
  });
}
function ledRing(lit, pulse) {
  let out = "";
  for (let i = 0;i < 28; i += 1) {
    const a = (-225 + i * (270 / 27)) * Math.PI / 180;
    const x = (130 + 118 * Math.cos(a)).toFixed(1);
    const y = (130 + 118 * Math.sin(a)).toFixed(1);
    if (i < lit)
      out += `<circle class="lr-dot lit" cx="${x}" cy="${y}" r="4.4"/>`;
    else if (i < lit + pulse)
      out += `<circle class="lr-dot pulse" style="animation-delay:${((i - lit) * 0.12).toFixed(2)}s" cx="${x}" cy="${y}" r="4.4"/>`;
    else
      out += `<circle class="lr-dot" cx="${x}" cy="${y}" r="3"/>`;
  }
  return `<svg viewBox="0 0 260 260" aria-hidden="true">${out}</svg>`;
}
function micSvg(off) {
  return `<svg class="mic-glyph${off ? " off" : ""}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/><path class="mic-slash" pathLength="1" d="M4 4l16 16"/></svg>`;
}
function eyesGlyph(on, seen) {
  if (!on)
    return { name: "eyeOff", cls: "", label: "Eyes off" };
  if (!seen)
    return { name: "faceMissing", cls: "warn", label: "Face not in view" };
  return null;
}
function updateHomeScreen() {
  const gaze = state.gaze;
  const prediction = gaze?.prediction ?? null;
  const ring = byId("home-ring");
  const glyph = byId("home-glyph");
  if (!ring || !glyph)
    return;
  const on = Boolean(gaze?.running);
  const seen = on && Boolean(prediction?.face_detected);
  const width = gaze?.display.width ?? 1920;
  const height = gaze?.display.height ?? 1080;
  ring.toggleAttribute("hidden", !seen);
  if (seen && prediction) {
    const cx = 8 + Math.min(1, Math.max(0, prediction.x / width)) * 364;
    const cy = 8 + Math.min(1, Math.max(0, prediction.y / height)) * 214;
    for (const id of ["home-ring-a", "home-ring-b"]) {
      const circle = byId(id);
      if (!circle)
        continue;
      circle.setAttribute("cx", cx.toFixed(1));
      circle.setAttribute("cy", cy.toFixed(1));
    }
  }
  const current = eyesGlyph(on, seen);
  const key = current ? current.name : "";
  if (glyph.dataset.key !== key) {
    glyph.dataset.key = key;
    glyph.className = `screen-glyph ${current ? current.cls : ""}`;
    glyph.innerHTML = current ? icon(current.name) : "";
    glyph.title = current ? current.label : "";
  }
}
async function cameraReady() {
  const camera = async () => {
    const setup = await api3("/v1/permissions/setup");
    return setup.steps.find((step) => step.id === "camera");
  };
  const first = await camera();
  if (!first || first.state === "granted")
    return true;
  const asked = await api3("/v1/permissions/setup/request", {
    method: "POST",
    body: { id: "camera" }
  });
  refreshPermissionGate();
  if (asked.outcome === "granted")
    return true;
  if (asked.outcome !== "prompted")
    return false;
  for (let attempt = 0;attempt < 60; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    const now = await camera();
    if (!now || now.state === "granted")
      return true;
    if (now.state === "denied")
      return false;
  }
  return false;
}
async function toggleEyes() {
  try {
    clearError();
    if (state.gaze?.running) {
      state.gaze = await api3("/v1/gaze/stop", { method: "POST", body: {} });
      state.gazeTrail = [];
    } else if (await cameraReady()) {
      state.gaze = await api3("/v1/gaze/start", {
        method: "POST",
        body: {
          camera_mode: state.cameraMode,
          min_clicks: 5,
          ridge_alpha: 0.01,
          adapt_clicks: true
        }
      });
    } else {
      refreshPermissionGate();
      showError("Camera is off for Keyless", "Turn on Keyless under Privacy & Security, Camera, then try again.", {
        action: {
          label: "Open Settings",
          run: () => api3("/v1/permissions/setup/request", { method: "POST", body: { id: "camera" } })
        }
      });
    }
    updateChrome();
    renderView();
  } catch (error) {
    showError("Eyes could not turn on", errorMessage(error));
    renderView();
  }
}
function renderHome(root) {
  const status = state.status;
  const copy = voiceCopy(status);
  const mode = currentControlMode();
  const gaze = state.gaze;
  const prediction = gaze?.prediction ?? null;
  const listening = status.state === "listening";
  const eyesOn = Boolean(gaze?.running);
  const seen = eyesOn && Boolean(prediction?.face_detected);
  const glyph = eyesGlyph(eyesOn, seen);
  const modeHint = mode === "silent" ? "Mic & TTS off. Long blink: Yes · Head L/R: Next/Navigate · Head U/D: Scroll." : mode === "wake" ? 'Hands-free wake word. Say "Hey Keyless" then speak naturally.' : "Always listening — speak naturally anytime, no push-to-talk key.";
  const kept = root.querySelector("#home-primary");
  root.innerHTML = `
    <div class="home-grid">
      <section class="chassis home-control" aria-label="Hands-free control">
        <div class="home-status-pill">
          <span class="led ${copy.dot}"></span>
          <span>${esc5(copy.chip)}</span>
        </div>
        <div class="ring-wrap">${ledRing(listening ? 12 : 0, listening ? 5 : 0)}
          <button id="home-primary" class="big-btn ${listening ? "on" : "off"}" type="button" aria-label="${esc5(copy.button)}" title="${esc5(copy.button)}">${micSvg(!listening)}</button>
        </div>
        <p class="home-subtitle">${esc5(modeHint)}</p>
        ${status.state === "error" ? `<p class="home-error" role="alert">${icon("alert")}<span>${copy.body(status.detail)}</span></p>` : ""}
        <div class="seg-group home-mode-bar" role="radiogroup" aria-label="Control mode">
          <button class="seg-btn ${mode === "voice" ? "active" : ""}" type="button" data-home-mode="voice">Voice</button>
          <button class="seg-btn ${mode === "wake" ? "active" : ""}" type="button" data-home-mode="wake">Wake word</button>
          <button class="seg-btn ${mode === "silent" ? "active" : ""}" type="button" data-home-mode="silent">Silent</button>
        </div>
        <label class="sw eyes-sw" title="Eye tracking">
          ${icon("eye", "sw-ic")}
          <span class="eyes-sw-label">Eye tracking</span>
          <input id="home-eyes" type="checkbox" role="switch" aria-label="Eye tracking" ${eyesOn ? "checked" : ""}><span class="trk"></span>
        </label>
      </section>
      <section class="oled home-screen" aria-label="Where you are looking">
        <div class="home-screen-head">
          <span class="eyebrow">Live gaze preview</span>
          <span class="telemetry">${seen ? "Tracking" : eyesOn ? "Looking for face" : "Eyes off"}</span>
        </div>
        <svg id="home-screen" viewBox="0 0 380 230" width="100%" role="img" aria-label="Your screen. A green ring marks where you are looking.">
          <rect x="8" y="8" width="364" height="214" rx="12" fill="#0d1117" stroke="rgba(255,255,255,0.08)"/>
          <rect x="8" y="8" width="364" height="26" rx="12" fill="#161c24"/>
          <rect x="24" y="56" width="300" height="8" rx="4" fill="#1f2733"/><rect x="24" y="74" width="250" height="8" rx="4" fill="#1f2733"/><rect x="24" y="92" width="280" height="8" rx="4" fill="#1f2733"/>
          <rect x="24" y="150" width="90" height="38" rx="9" fill="#18202a"/><rect x="128" y="150" width="110" height="38" rx="9" fill="#18202a"/><rect x="252" y="150" width="100" height="38" rx="9" fill="#18202a"/>
          <g id="home-ring" ${seen ? "" : "hidden"}>
            <circle id="home-ring-a" cx="190" cy="115" r="22" fill="none" stroke="#34d399" stroke-width="3"/>
            <circle id="home-ring-b" cx="190" cy="115" r="30" fill="none" stroke="#34d399" stroke-width="1.5" opacity=".4"/>
          </g>
        </svg>
        <div id="home-glyph" class="screen-glyph ${glyph ? glyph.cls : ""}" data-key="${glyph ? glyph.name : ""}" title="${glyph ? glyph.label : ""}">${glyph ? icon(glyph.name) : ""}</div>
      </section>
    </div>
    `;
  let primary = query3(root, "#home-primary");
  if (primary && kept) {
    const next = primary;
    next.replaceWith(kept);
    kept.offsetWidth;
    kept.className = next.className;
    kept.title = next.title;
    kept.setAttribute("aria-label", next.getAttribute("aria-label") ?? "");
    kept.querySelector("svg")?.setAttribute("class", next.querySelector("svg")?.getAttribute("class") ?? "");
    primary = kept;
  }
  if (primary && !primary.dataset.bound) {
    primary.dataset.bound = "1";
    primary.addEventListener("click", () => {
      toggleListening();
    });
  }
  root.querySelectorAll("[data-home-mode]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const m = btn.dataset.homeMode;
      if (!m || m === currentControlMode())
        return;
      try {
        clearError();
        await setControlMode(m);
        renderView();
      } catch (err) {
        showError("Could not switch mode", errorMessage(err));
      }
    });
  });
  query3(root, "#home-eyes")?.addEventListener("change", () => {
    toggleEyes();
  });
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden)
    eyesStop();
  else if (state.route.kind === "gaze")
    eyesStart();
});
function renderGaze(root) {
  renderEyes(root, { state, api: api3, toggleEyes, clearError });
  eyesStart();
}
async function loadSessionsList() {
  const [list, recall] = await Promise.all([
    api3("/v1/sessions").catch(() => ({ sessions_dir: "", sessions: [] })),
    api3("/v1/sessions/recall").catch(() => null)
  ]);
  state.sessions = list.sessions;
  state.recall = recall;
  updateChrome();
  const first = state.sessions[0];
  if (!first) {
    state.selection = { kind: "none" };
    return;
  }
  const current = state.selection;
  const keptId = current.kind === "session" ? current.sessionId : null;
  const sessionId = keptId && state.sessions.some((session) => session.session_id === keptId) ? keptId : first.session_id;
  state.selection = { kind: "session", sessionId, detail: null, eventIndex: 0 };
  await loadSessionDetail(sessionId);
}
async function loadSessionDetail(sessionId) {
  const detail = await api3(`/v1/sessions/${encodeURIComponent(sessionId)}`).catch(() => null);
  state.selection = { kind: "session", sessionId, detail, eventIndex: 0 };
}
function filteredSessionEvents() {
  const selection = state.selection;
  const events = selection.kind === "session" ? selection.detail?.events ?? [] : [];
  const rows = [];
  events.forEach((ev, idx) => {
    const interaction = ev.interaction ?? {};
    const kind = interaction.kind ?? "frame";
    const mouse = interaction.mouse ?? null;
    const candidates = ev.screen?.candidates ?? [];
    const covered = Boolean(mouse && candidates.some((candidate) => mouse[0] >= candidate.bbox[0] && mouse[0] <= candidate.bbox[0] + candidate.bbox[2] && mouse[1] >= candidate.bbox[1] && mouse[1] <= candidate.bbox[1] + candidate.bbox[3]));
    if (state.eventFilter === "clicks" && kind !== "click")
      return;
    if (state.eventFilter === "missed" && (kind !== "click" || covered))
      return;
    if (state.eventFilter === "rejected" && interaction.accepted !== false)
      return;
    rows.push({ idx, ev, covered });
  });
  return rows;
}
function activeEventRow(rows) {
  const selection = state.selection;
  if (selection.kind !== "session")
    return null;
  return rows[Math.min(selection.eventIndex, rows.length - 1)] ?? null;
}
function setEventIndex(index) {
  const selection = state.selection;
  if (selection.kind !== "session")
    return;
  state.selection = { ...selection, eventIndex: index };
}
function fmtMetric(value) {
  return value == null ? "n/a" : Number(value).toFixed(3);
}
function renderSessions(root) {
  const recall = state.recall ?? EMPTY_RECALL;
  const rows = filteredSessionEvents();
  const selection = state.selection;
  const position = selection.kind === "session" ? Math.min(selection.eventIndex, Math.max(0, rows.length - 1)) : 0;
  const activeRow = rows[position] ?? null;
  const activeEvent = activeRow ? activeRow.ev : null;
  const interaction = activeEvent?.interaction ?? {};
  const screen = activeEvent?.screen ?? {};
  const selectedId = selection.kind === "session" ? selection.sessionId : null;
  const metrics = selection.kind === "session" ? selection.detail?.metrics : undefined;
  root.innerHTML = `
    <div class="viewport-bar">
      <div class="row-gap">
        <strong>Recall</strong>
        <span class="badge ${recall.gate_met ? "ok" : recall.clicks > 0 ? "warn" : ""}">
          ${recall.overall_recall != null ? `${(recall.overall_recall * 100).toFixed(1)}% (${recall.hits}/${recall.clicks})` : "No data"}
        </span>
      </div>
      <div class="row-gap">
        <button id="sess-sample-btn" class="btn btn-sm" type="button">Create sample</button>
        <button id="sess-export-btn" class="btn btn-sm btn-primary" type="button" ${state.sessions.length ? "" : "disabled"}>Export</button>
      </div>
    </div>
    <div class="sessions-deck">
      <div class="sessions-col">
        <div class="panel-section" style="padding:12px 14px;">
          <div class="row-between">
            <strong>Sessions</strong>
            <button id="sess-del-btn" class="btn btn-sm" type="button" ${selectedId ? "" : "disabled"}>Delete</button>
          </div>
        </div>
        <div class="list-scroll">
          ${state.sessions.map((session) => `
            <button class="list-item ${session.session_id === selectedId ? "selected" : ""}" data-sid="${esc5(session.session_id)}" type="button">
              <strong style="font-family:var(--or-font-mono);font-size:0.76rem;">${esc5(session.session_id.slice(0, 14))}</strong>
              <span class="telemetry">${session.click_count} clicks (${session.recall != null ? `${Math.round(session.recall * 100)}%` : "--"})</span>
              <span class="telemetry">${esc5(session.apps.slice(0, 2).join(", ") || "no apps")}</span>
            </button>
          `).join("") || '<span class="muted" style="padding:12px;">No sessions</span>'}
        </div>
      </div>
      <div class="sessions-col" style="background:var(--or-bg);">
        <div class="viewport-bar">
          <strong>Inspector</strong>
          <span class="telemetry">${activeRow ? `#${activeRow.idx} | ${esc5(screen.app ?? "unknown")} | ${(screen.candidates ?? []).length} boxes` : "No event"}</span>
        </div>
        <div class="viewport-stage">
          <div class="viewport-canvas-wrap"><canvas id="session-canvas" style="cursor:crosshair;"></canvas></div>
        </div>
        <div class="telemetry-strip">
          <div class="telemetry-cell"><span class="telemetry">top1</span><span class="telemetry">${fmtMetric(metrics?.top1)}</span></div>
          <div class="telemetry-cell"><span class="telemetry">baseline_top1</span><span class="telemetry">${fmtMetric(metrics?.baseline_top1)}</span></div>
          <div class="telemetry-cell"><span class="telemetry">hit@50px</span><span class="telemetry">${fmtMetric(metrics?.["hit@50px"])}</span></div>
          <div class="telemetry-cell"><span class="telemetry">recall@3</span><span class="telemetry">${fmtMetric(metrics?.["candidate_recall@3"])}</span></div>
        </div>
      </div>
      <div class="sessions-col">
        <div class="panel-section" style="padding:12px 14px;">
          <div class="row-between">
            <strong>Events</strong>
            <select id="sess-filter" aria-label="Event filter">
              <option value="all" ${state.eventFilter === "all" ? "selected" : ""}>All</option>
              <option value="clicks" ${state.eventFilter === "clicks" ? "selected" : ""}>Clicks</option>
              <option value="missed" ${state.eventFilter === "missed" ? "selected" : ""}>Missed</option>
              <option value="rejected" ${state.eventFilter === "rejected" ? "selected" : ""}>Rejected</option>
            </select>
          </div>
        </div>
        <div class="list-scroll">
          ${rows.map((row, pos) => {
    const it = row.ev.interaction ?? {};
    const tag = it.accepted === true ? "OK" : it.accepted === false ? "REJ" : "NEW";
    const hit = it.kind === "click" ? row.covered ? " [HIT]" : " [MISS]" : "";
    return `<button class="list-item ${pos === position ? "selected" : ""}" data-pos="${pos}" type="button"><span class="telemetry">#${String(row.idx).padStart(3, "0")} ${esc5(it.kind ?? "frame")} ${tag}${hit}</span></button>`;
  }).join("") || '<span class="muted" style="padding:12px;">No events</span>'}
        </div>
        <div class="panel-section" style="border-top:1px solid var(--or-border-soft);padding:14px;">
          <div class="telemetry">Target: ${esc5(interaction.target ?? "none")}</div>
          <div class="telemetry">Accepted: ${esc5(String(interaction.accepted))}</div>
          <div class="row-gap">
            <button id="ev-accept-btn" class="btn btn-sm" type="button" ${activeRow ? "" : "disabled"}>Accept (A)</button>
            <button id="ev-reject-btn" class="btn btn-sm" type="button" ${activeRow ? "" : "disabled"}>Reject (R)</button>
            <button id="ev-clear-btn" class="btn btn-sm" type="button" ${activeRow ? "" : "disabled"}>Clear</button>
            <button id="ev-del-btn" class="btn btn-sm btn-danger" type="button" ${activeRow ? "" : "disabled"}>Delete</button>
          </div>
        </div>
      </div>
    </div>
  `;
  query3(root, "#sess-sample-btn")?.addEventListener("click", async () => {
    await api3("/v1/sessions/sample", { method: "POST", body: {} });
    await loadSessionsList();
    renderSessions(root);
  });
  query3(root, "#sess-export-btn")?.addEventListener("click", async () => {
    try {
      const res = await api3("/v1/sessions/export", { method: "POST", body: {} });
      showError("Exported session-level split", `Saved train/val/test JSONL files to ${res.out_dir}`, { command: res.out_dir });
    } catch (error) {
      showError("Export failed", errorMessage(error));
    }
  });
  query3(root, "#sess-del-btn")?.addEventListener("click", async () => {
    if (!selectedId || !confirm(`Delete session ${selectedId}?`))
      return;
    await api3(`/v1/sessions/${encodeURIComponent(selectedId)}`, { method: "DELETE" });
    state.selection = { kind: "none" };
    await loadSessionsList();
    renderSessions(root);
  });
  root.querySelectorAll("[data-sid]").forEach((button) => {
    button.addEventListener("click", async () => {
      const sessionId = button.dataset.sid;
      if (!sessionId)
        return;
      await loadSessionDetail(sessionId);
      renderSessions(root);
    });
  });
  query3(root, "#sess-filter")?.addEventListener("change", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLSelectElement) || !isEventFilter(target.value))
      return;
    state.eventFilter = target.value;
    setEventIndex(0);
    renderSessions(root);
  });
  root.querySelectorAll("[data-pos]").forEach((button) => {
    button.addEventListener("click", () => {
      setEventIndex(Number(button.dataset.pos));
      renderSessions(root);
    });
  });
  if (activeRow) {
    query3(root, "#ev-accept-btn")?.addEventListener("click", () => {
      patchCurrentEvent({ accepted: true });
    });
    query3(root, "#ev-reject-btn")?.addEventListener("click", () => {
      patchCurrentEvent({ accepted: false });
    });
    query3(root, "#ev-clear-btn")?.addEventListener("click", () => {
      patchCurrentEvent({ target: null });
    });
    query3(root, "#ev-del-btn")?.addEventListener("click", () => {
      deleteCurrentEvent();
    });
  }
  drawSessionCanvas();
}
var lastSessionCoordSize = [1280, 720];
function drawSessionCanvas() {
  const canvas = byId("session-canvas");
  if (!(canvas instanceof HTMLCanvasElement))
    return;
  const rows = filteredSessionEvents();
  const activeRow = activeEventRow(rows);
  const event = activeRow ? activeRow.ev : null;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10)
    return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * dpr);
  canvas.height = Math.floor(rect.height * dpr);
  const ctx = canvas.getContext("2d");
  if (!ctx)
    return;
  ctx.scale(dpr, dpr);
  const style = getComputedStyle(document.documentElement);
  const read = (name) => style.getPropertyValue(name).trim();
  const elevated = read("--or-surface-elevated");
  const border = read("--or-border");
  const muted = read("--or-text-muted");
  const ok = read("--or-positive");
  const err = read("--or-negative");
  const warn = read("--or-warning");
  ctx.clearRect(0, 0, rect.width, rect.height);
  if (!event) {
    ctx.fillStyle = muted;
    ctx.font = '600 12px "MesloLGS Nerd Font Mono", monospace';
    ctx.textAlign = "center";
    ctx.fillText("SELECT AN EVENT TO INSPECT CANDIDATES", rect.width / 2, rect.height / 2);
    return;
  }
  const screen = event.screen ?? {};
  const candidates = screen.candidates ?? [];
  const interaction = event.interaction ?? {};
  const prediction = event.prediction ?? {};
  const renderOverlays = (width, height) => {
    lastSessionCoordSize = [width, height];
    const sx = rect.width / Math.max(1, width);
    const sy = rect.height / Math.max(1, height);
    for (const candidate of candidates) {
      const box = candidate.bbox;
      const isTarget = Boolean(interaction.target) && candidate.id === interaction.target;
      ctx.strokeStyle = isTarget ? ok : muted;
      ctx.lineWidth = isTarget ? 2 : 1;
      ctx.fillStyle = isTarget ? "rgba(67, 183, 119, 0.2)" : "rgba(130, 125, 118, 0.08)";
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
  if (screen.screenshot && selection.kind === "session") {
    const sessionId = selection.sessionId;
    const image = new Image;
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
  canvas.onclick = (click) => {
    const bounds = canvas.getBoundingClientRect();
    const x = (click.clientX - bounds.left) / Math.max(1, bounds.width) * lastSessionCoordSize[0];
    const y = (click.clientY - bounds.top) / Math.max(1, bounds.height) * lastSessionCoordSize[1];
    const hits = candidates.filter((candidate) => x >= candidate.bbox[0] && x <= candidate.bbox[0] + candidate.bbox[2] && y >= candidate.bbox[1] && y <= candidate.bbox[1] + candidate.bbox[3]);
    if (!hits.length)
      return;
    hits.sort((a, b) => a.bbox[2] * a.bbox[3] - b.bbox[2] * b.bbox[3]);
    patchCurrentEvent({ target: hits[0].id, accepted: true });
  };
}
async function patchCurrentEvent(patch) {
  const row = activeEventRow(filteredSessionEvents());
  const selection = state.selection;
  if (!row || selection.kind !== "session")
    return;
  try {
    await api3(`/v1/sessions/${encodeURIComponent(selection.sessionId)}/events/${row.idx}`, {
      method: "PATCH",
      body: patch
    });
    await loadSessionDetail(selection.sessionId);
    state.recall = await api3("/v1/sessions/recall").catch(() => state.recall);
    updateChrome();
    renderView();
  } catch (error) {
    showError("Could not update event", errorMessage(error));
  }
}
async function deleteCurrentEvent() {
  const row = activeEventRow(filteredSessionEvents());
  const selection = state.selection;
  if (!row || selection.kind !== "session")
    return;
  try {
    await api3(`/v1/sessions/${encodeURIComponent(selection.sessionId)}/events/${row.idx}`, {
      method: "DELETE"
    });
    await loadSessionDetail(selection.sessionId);
    state.recall = await api3("/v1/sessions/recall").catch(() => state.recall);
    updateChrome();
    renderView();
  } catch (error) {
    showError("Could not delete event", errorMessage(error));
  }
}
async function loadCommands() {
  if (state.commands)
    return;
  const res = await api3("/v1/commands").catch(() => null);
  state.commands = res?.categories ?? [];
  if (state.route.kind === "settings" && state.route.pane.tab === "commands")
    renderView();
}
function renderCommandsPane() {
  if (!state.commands) {
    loadCommands();
    return "";
  }
  return state.commands.map((cat) => `
      <section class="settings-card">
        <h2 class="h-serif">${esc5(cat.title)}</h2>
        ${(cat.commands || []).map((cmd) => `<div class="field-row"><div class="field-label"><strong>${esc5(cmd.phrase)}</strong><small>${esc5(cmd.description || "")}</small></div></div>`).join("")}
      </section>`).join("");
}
function watchActivity() {
  if (state.activityTimer !== null)
    return;
  state.activityTimer = window.setInterval(() => {
    if (state.route.kind !== "activity") {
      if (state.activityTimer !== null) {
        clearInterval(state.activityTimer);
        state.activityTimer = null;
        state.activityLimit = 25;
      }
      return;
    }
    if (document.hidden)
      return;
    api3("/v1/history?limit=100").then((hist) => {
      if (state.route.kind !== "activity")
        return;
      const next = hist.actions || [];
      if (next[0]?.id === state.history[0]?.id && next.length === state.history.length)
        return;
      state.history = next;
      renderView();
    }).catch(() => {});
  }, 1500);
}
function renderActivity(root) {
  const items = state.history;
  root.innerHTML = `
    <section class="oled" aria-label="Activity">
      ${items.length ? renderTrace(items, { open: state.activityOpen, limit: state.activityLimit }) : '<div class="muted" style="padding:48px 0;text-align:center">No activity yet</div>'}
    </section>
  `;
  bindTrace(root, state.activityOpen, () => {
    state.activityLimit += 25;
    renderView();
  });
  watchActivity();
}
function setRow(label, help, control) {
  return `<div class="field-row"${help ? ` title="${esc5(help)}"` : ""}><div class="field-label"><strong>${esc5(label)}</strong></div>${control}</div>`;
}
function setSwitch(key, label) {
  const on = Boolean(state.config[key]);
  return `<label class="sw" title="${esc5(label)}"><input type="checkbox" role="switch" aria-label="${esc5(label)}" data-setting-key="${esc5(key)}" data-setting-type="bool" ${on ? "checked" : ""}><span class="trk"></span></label>`;
}
async function loadLlmOptions(presetId, { force = false } = {}) {
  if (!presetId)
    return;
  state.llmOptionsLoading = true;
  if (state.route.kind === "settings" && state.route.pane.tab === "llm")
    renderView();
  try {
    state.llmOptions = await api3(`/v1/llm/options?id=${encodeURIComponent(presetId)}${force ? "&force=1" : ""}`);
  } catch (err) {
    state.llmOptions = {
      id: presetId,
      models: [],
      efforts: [],
      current_model: "",
      current_effort: "",
      error: errorMessage(err)
    };
  } finally {
    state.llmOptionsLoading = false;
    if (state.route.kind === "settings" && state.route.pane.tab === "llm")
      renderView();
  }
}
function renderLlmSettingsPane() {
  const llm = state.llmProviders ?? {
    active_id: "auto",
    active_model: "",
    active_effort: "low",
    active_preset: "openai",
    keyring_available: true,
    recommended_id: "water",
    providers: [],
    presets: []
  };
  const providers = llm.providers || [];
  const activeProv = providers.find((p) => p.id === llm.active_id);
  const opts = state.llmOptions && state.llmOptions.id === llm.active_id ? state.llmOptions : null;
  const models = opts?.models ?? [];
  const efforts = opts?.efforts && opts.efforts.length ? opts.efforts : [
    { value: "low", name: "Low" },
    { value: "medium", name: "Medium" },
    { value: "high", name: "High" }
  ];
  const curModel = llm.active_model || opts?.current_model || "";
  const curEffort = llm.active_effort || opts?.current_effort || "low";
  const hasCurInList = Boolean(curModel && models.some((m) => m.value === curModel));
  const needsKey = Boolean(activeProv?.needs_api_key || llm.active_id === "gemini");
  const hasKey = Boolean(activeProv?.has_api_key);
  const keyAvail = llm.keyring_available !== false;
  let modelControl = "";
  if (state.llmOptionsLoading) {
    modelControl = '<span class="telemetry">Loading models…</span>';
  } else {
    const selectHtml = models.length ? `<select id="llm-model-select" aria-label="Model" style="min-width:240px;">
          ${!curModel ? '<option value="" selected>Provider default</option>' : ""}
          ${curModel && !hasCurInList ? `<option value="${esc5(curModel)}" selected>${esc5(curModel)} (custom)</option>` : ""}
          ${models.map((m) => `<option value="${esc5(m.value)}" ${m.value === curModel ? "selected" : ""}>${esc5(m.name)}</option>`).join("")}
        </select>` : "";
    modelControl = `
      ${selectHtml}
      <input id="llm-model-custom" type="text" aria-label="Custom model ID" placeholder="Or type model ID (e.g. OhRats/Qwen3.5-9B-Water)" value="${esc5(curModel)}" style="min-width:220px;">
      <button id="llm-model-save" class="btn btn-sm" type="button">Apply</button>
    `;
  }
  const presetRow = llm.active_id === "openai_compat" && (llm.presets?.length ?? 0) > 0 ? `<div class="field-row">
          <div class="field-label"><strong>API preset</strong><small>Endpoint compatible with OpenAI chat completions.</small></div>
          <select id="llm-preset-select" aria-label="API preset" style="min-width:220px;">
            ${(llm.presets || []).map((pr) => `<option value="${esc5(pr.id)}" ${pr.id === llm.active_preset ? "selected" : ""}>${esc5(pr.name)}</option>`).join("")}
          </select>
        </div>` : "";
  const apiKeyRow = needsKey ? `<div class="field-row">
        <div class="field-label">
          <strong>API key</strong>
          <small>${hasKey ? "Stored in your OS keychain (or environment). Enter a new key to replace it." : "Stored securely in your OS keychain — never written to settings.json."}</small>
        </div>
        <div class="row-gap">
          ${hasKey ? '<span class="badge ok">Saved</span>' : ""}
          <input id="llm-api-key" type="password" autocomplete="off" aria-label="API key" placeholder="${keyAvail ? "Paste API key…" : "OS keychain unavailable"}" ${keyAvail ? "" : "disabled"} style="min-width:220px;">
          <button id="llm-save-key" class="btn btn-primary btn-sm" type="button" ${keyAvail ? "" : "disabled"}>Save key</button>
        </div>
      </div>` : "";
  return `
    <section class="settings-card">
      <h2 class="h-serif">AI Provider</h2>
      <div class="provider-grid">
        <button class="provider-card ${llm.active_id === "auto" ? "selected" : ""}" data-llm-select="auto" type="button">
          <div class="provider-card-head"><strong>Automatic</strong></div>
          <small>Best available provider.</small>
        </button>
        ${providers.map((p) => `
          <button class="provider-card ${p.id === llm.active_id ? "selected" : ""}" data-llm-select="${esc5(p.id)}" type="button">
            <div class="provider-card-head">
              <strong>${esc5(p.name)}</strong>
              ${p.ready ? `<span class="setup-ok" title="Ready" aria-label="Ready">${icon("check")}</span>` : ""}
            </div>
            <small>${esc5(p.description)}</small>
          </button>
        `).join("")}
      </div>
      ${presetRow}
      ${apiKeyRow}
      <div class="field-row" title="Pin the exact model used for natural-language routing.">
        <div class="field-label"><strong>Model</strong><small>Pick a detected model or enter any exact model ID.</small></div>
        <div class="row-gap">
          ${modelControl}
          <button id="llm-refresh-models" class="icon-key" type="button" aria-label="Refresh models" title="Refresh models" ${state.llmOptionsLoading ? 'disabled aria-busy="true"' : ""}>${icon("reset")}</button>
        </div>
      </div>
      ${opts?.error ? `<p class="telemetry">${esc5(opts.error)}</p>` : ""}
      <div class="field-row" title="Deeper reasoning is slower.">
        <div class="field-label"><strong>Reasoning effort</strong></div>
        <div class="seg-group">
          ${efforts.map((ef) => `
            <button class="seg-btn ${ef.value === curEffort ? "active" : ""}" data-llm-effort="${esc5(ef.value)}" type="button" aria-pressed="${ef.value === curEffort}">
              ${esc5(ef.name)}
            </button>
          `).join("")}
        </div>
      </div>
    </section>
  `;
}
function renderSettings(root, pane) {
  const tab = pane.tab;
  const tabsHtml = `
    <div class="seg-group" role="tablist" aria-label="Settings sections" style="align-self:flex-start">
      ${SETTINGS_TABS.map((t) => `<button class="seg-btn ${tab === t.id ? "active" : ""}" role="tab" aria-selected="${tab === t.id}" data-set-tab="${esc5(t.id)}" type="button">${esc5(t.label)}</button>`).join("")}
    </div>
  `;
  let bodyHtml = "";
  if (tab === "llm") {
    bodyHtml = renderLlmSettingsPane();
  } else if (tab === "commands") {
    bodyHtml = renderCommandsPane();
  } else {
    const mode = currentControlMode();
    const model = state.models;
    bodyHtml = `
      <section class="settings-card">
        <h2 class="h-serif">Hands-free Control</h2>
        ${setRow("Mode", "100% hands-free — no push-to-talk key needed. Switch between always-on voice, wake word, or public silent mode.", `<fieldset class="seg" style="min-width:0"><legend style="position:absolute;left:-9999px">Control mode</legend>
            <label><input type="radio" name="listen" value="voice" ${mode === "voice" ? "checked" : ""}><span>Voice</span></label>
            <label><input type="radio" name="listen" value="wake" ${mode === "wake" ? "checked" : ""}><span>Wake word</span></label>
            <label><input type="radio" name="listen" value="silent" ${mode === "silent" ? "checked" : ""}><span>Silent</span></label></fieldset>`)}
        ${mode === "silent" ? setRow("Head angles", "Head L: Next · Head R: Navigate · Head U/D: Scroll.", setSwitch("head_gestures_enabled", "Head angles")) : ""}
        ${setRow("Click sounds", "Subtle earcon when listening starts and stops.", setSwitch("sound_effects", "Click sounds"))}
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Speech &amp; Setup</h2>
        <div class="field-row" title="${esc5(model?.name || "Parakeet unified offline speech")}">
          <div class="field-label"><strong>Offline speech model</strong><small>Runs privately on your machine.</small></div>
          ${model?.ready ? `<span class="badge ok">Ready</span>` : '<button id="set-dl-model" class="btn btn-primary btn-sm" type="button">Download</button>'}
        </div>
        ${setRow("Setup wizard", "Revisit mode choice, system permissions, and AI setup.", '<button id="set-run-setup" class="btn btn-sm" type="button">Run setup</button>')}
      </section>
      <section class="settings-card">
        <h2 class="h-serif">Privacy</h2>
        ${setRow("Save clicks", "Stores click positions and screen outlines locally on this computer.", setSwitch("gaze_collect_enabled", "Save clicks to improve accuracy"))}
        ${setRow("History", "Removes every action from Activity. This cannot be undone.", state.deleteState === "confirm" ? '<span class="row-gap"><button id="set-del-yes" class="btn btn-danger btn-sm" type="button">Delete</button><button id="set-del-no" class="btn btn-sm" type="button">Cancel</button></span>' : '<button id="set-del" class="btn btn-sm" type="button">Delete</button>')}
        ${state.note ? `<p class="telemetry" style="margin:4px 0 0">${esc5(state.note)}</p>` : ""}
      </section>
    `;
  }
  root.innerHTML = `
    <div class="settings-pane" aria-label="Settings">
      ${tabsHtml}
      ${bodyHtml}
    </div>
  `;
  root.querySelectorAll("[data-set-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.setTab ?? "general";
      const nextTab = isSettingsTab(next) ? next : "general";
      state.route = { kind: "settings", pane: { tab: nextTab } };
      syncHash();
      renderSettings(root, { tab: nextTab });
      if (nextTab === "llm" && state.llmProviders) {
        const aid = state.llmProviders.active_id;
        if (!state.llmOptions || state.llmOptions.id !== aid)
          loadLlmOptions(aid);
      }
    });
  });
  if (tab === "llm") {
    if (state.llmProviders && (!state.llmOptions || state.llmOptions.id !== state.llmProviders.active_id) && !state.llmOptionsLoading) {
      loadLlmOptions(state.llmProviders.active_id);
    }
    root.querySelectorAll("[data-llm-select]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          clearError();
          const res = await api3("/v1/llm/select", {
            method: "POST",
            body: { id: btn.dataset.llmSelect }
          });
          state.llmProviders = res;
          if (res.config)
            state.config = res.config;
          renderSettings(root, pane);
          loadLlmOptions(res.active_id);
        } catch (err) {
          showError("Could not switch AI provider", errorMessage(err));
        }
      });
    });
    const modelSel = query3(root, "#llm-model-select");
    if (modelSel) {
      modelSel.addEventListener("change", async () => {
        try {
          clearError();
          const res = await api3("/v1/llm/configure", {
            method: "POST",
            body: { model: modelSel.value }
          });
          state.llmProviders = res;
          if (res.config)
            state.config = res.config;
          renderSettings(root, pane);
        } catch (err) {
          showError("Could not set model", errorMessage(err));
        }
      });
    }
    root.querySelectorAll("[data-llm-effort]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          clearError();
          const res = await api3("/v1/llm/configure", {
            method: "POST",
            body: { reasoning_effort: btn.dataset.llmEffort }
          });
          state.llmProviders = res;
          if (res.config)
            state.config = res.config;
          renderSettings(root, pane);
        } catch (err) {
          showError("Could not set reasoning effort", errorMessage(err));
        }
      });
    });
    const customInput = query3(root, "#llm-model-custom");
    const applyCustomModel = async () => {
      const val = (customInput?.value ?? "").trim();
      if (!val)
        return;
      try {
        clearError();
        const res = await api3("/v1/llm/configure", {
          method: "POST",
          body: { model: val }
        });
        state.llmProviders = res;
        if (res.config)
          state.config = res.config;
        renderSettings(root, pane);
      } catch (err) {
        showError("Could not set model", errorMessage(err));
      }
    };
    query3(root, "#llm-model-save")?.addEventListener("click", () => void applyCustomModel());
    customInput?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        applyCustomModel();
      }
    });
    const presetSel = query3(root, "#llm-preset-select");
    presetSel?.addEventListener("change", async () => {
      try {
        clearError();
        const res = await api3("/v1/llm/configure", {
          method: "POST",
          body: { preset: presetSel.value }
        });
        state.llmProviders = res;
        if (res.config)
          state.config = res.config;
        renderSettings(root, pane);
        loadLlmOptions(res.active_id, { force: true });
      } catch (err) {
        showError("Could not switch API preset", errorMessage(err));
      }
    });
    const keyInput = query3(root, "#llm-api-key");
    const saveKeyBtn = query3(root, "#llm-save-key");
    const saveApiKey = async () => {
      const key = (keyInput?.value ?? "").trim();
      if (!key)
        return;
      try {
        clearError();
        if (saveKeyBtn)
          saveKeyBtn.disabled = true;
        const res = await api3("/v1/llm/configure", {
          method: "POST",
          body: { api_key: key }
        });
        state.llmProviders = res;
        if (res.config)
          state.config = res.config;
        state.note = "API key saved in OS keychain.";
        renderSettings(root, pane);
        loadLlmOptions(res.active_id, { force: true });
      } catch (err) {
        showError("Could not save API key", errorMessage(err));
      } finally {
        if (saveKeyBtn)
          saveKeyBtn.disabled = false;
      }
    };
    saveKeyBtn?.addEventListener("click", () => void saveApiKey());
    keyInput?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        saveApiKey();
      }
    });
    const refBtn = query3(root, "#llm-refresh-models");
    if (refBtn && state.llmProviders) {
      const aid = state.llmProviders.active_id;
      refBtn.addEventListener("click", () => void loadLlmOptions(aid, { force: true }));
    }
  } else if (tab === "general") {
    root.querySelectorAll('input[name="listen"]').forEach((el) => el.addEventListener("change", async () => {
      try {
        clearError();
        await setControlMode(el.value);
        renderSettings(root, pane);
      } catch (err) {
        showError("Could not change control mode", errorMessage(err));
      }
    }));
    query3(root, "#set-run-setup")?.addEventListener("click", () => {
      onboarding.open({ reset: true });
    });
    query3(root, "#set-del")?.addEventListener("click", () => {
      state.deleteState = "confirm";
      state.note = "";
      renderSettings(root, pane);
    });
    query3(root, "#set-del-no")?.addEventListener("click", () => {
      state.deleteState = "idle";
      renderSettings(root, pane);
    });
    query3(root, "#set-del-yes")?.addEventListener("click", async () => {
      try {
        clearError();
        await api3("/v1/history/clear", { method: "POST", body: {} });
        state.history = [];
        state.deleteState = "deleted";
        state.note = "History deleted.";
        renderSettings(root, pane);
      } catch (err) {
        showError("Could not delete history", errorMessage(err));
      }
    });
    query3(root, "#set-dl-model")?.addEventListener("click", async () => {
      await api3("/v1/ui/action", { method: "POST", body: { action: "models_download" } });
      await goTo({ kind: "settings", pane: { tab: "general" } });
    });
    root.querySelectorAll("[data-setting-key]").forEach((el) => el.addEventListener("change", async () => {
      const key = el.dataset.settingKey ?? "";
      const val = el.dataset.settingType === "bool" && el instanceof HTMLInputElement ? el.checked : el.value;
      try {
        clearError();
        const res = await api3("/v1/ui/action", {
          method: "POST",
          body: { action: "set_config", arg: { [key]: val } }
        });
        if (res.result?.config)
          state.config = res.result.config;
      } catch (err) {
        const label = state.schema.find((s) => s.key === key)?.label || "setting";
        showError(`Could not save ${label}`, errorMessage(err));
      }
    }));
  }
}
async function toggleListening() {
  try {
    clearError();
    const action = state.status.state === "listening" ? "pause" : "start";
    await api3("/v1/ui/action", { method: "POST", body: { action } });
    await refreshCore();
    renderView();
  } catch (error) {
    showError("Engine control failed", errorMessage(error));
  }
}
var PERMISSION_INFO = {
  accessibility: [
    "Allow Keyless to assist",
    "Keyless uses Accessibility to click, type, and control apps.",
    "Accessibility",
    "click",
    "accessibility settings"
  ],
  microphone: [
    "Allow Keyless to hear audio",
    "Keyless listens for your voice commands on-device.",
    "Microphone",
    "mic",
    "microphone settings"
  ],
  screen_capture: [
    "Allow Keyless to see your screen",
    "Keyless reads visible buttons and text so you can instruct it by voice.",
    "Screen & System Audio Recording",
    "flat",
    "screen settings"
  ],
  camera: [
    "Allow Keyless to see your eyes",
    "Keyless uses the camera for local gaze tracking. Video never leaves this Mac.",
    "Camera",
    "camera",
    "camera settings"
  ]
};
var GATE_ORDER = ["accessibility", "microphone", "screen_capture", "camera"];
function gatePreviewHtml(step, needsRestart) {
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
  const id = step ? step.id : "accessibility";
  const fallback = PERMISSION_INFO.accessibility;
  const info = PERMISSION_INFO[id] ?? fallback;
  const paneTitle = info[2];
  const promptTitle = id === "screen_capture" ? `"Keyless" would like to record this computer's screen and audio.` : id === "accessibility" ? '"Keyless" would like to control this computer using accessibility features.' : id === "microphone" ? '"Keyless" would like to access the microphone.' : '"Keyless" would like to access the camera.';
  return `
    <div class="gate-preview-stack">
      <div class="gate-prompt-card">
        <div class="gate-prompt-ic">${icon(info[3])}</div>
        <div class="gate-prompt-copy">
          <strong>${esc5(promptTitle)}</strong>
          <p>Grant access in Privacy &amp; Security settings, located in System Settings.</p>
          <div class="gate-prompt-actions">
            <span class="gate-chip">Open System Settings</span>
            <span class="gate-chip is-accent">Allow</span>
          </div>
        </div>
      </div>
      <div class="gate-settings-card">
        <div class="gate-settings-head">${esc5(paneTitle)}</div>
        <div class="gate-settings-row is-muted"><span>Other apps</span><span class="gate-mini-sw"></span></div>
        <div class="gate-settings-row is-active"><strong>Keyless</strong><span class="gate-mini-sw on"></span></div>
        <div class="gate-settings-row is-muted"><span>Other apps</span><span class="gate-mini-sw"></span></div>
      </div>
    </div>
  `;
}
function stopSetupPoll() {
  if (state.setupPoll === null)
    return;
  clearInterval(state.setupPoll);
  state.setupPoll = null;
}
function renderPermissionGate(steps) {
  const gate = byId("perm-gate");
  const shell = byId("site-shell");
  if (!gate || !shell)
    return false;
  const ordered = [...steps].sort((a, b) => {
    const ai = GATE_ORDER.indexOf(a.id);
    const bi = GATE_ORDER.indexOf(b.id);
    return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
  });
  const missing = ordered.filter((s) => s.state !== "granted");
  const restart = ordered.some((s) => s.needs_restart);
  const blocked = ordered.length > 0 && (missing.length > 0 || restart);
  if (!blocked) {
    gate.hidden = true;
    shell.hidden = false;
    gate.dataset.key = "";
    return false;
  }
  shell.hidden = true;
  gate.hidden = false;
  const key = ordered.map((s) => `${s.id}:${s.state}:${s.needs_restart ? 1 : 0}`).join(",");
  if (gate.dataset.key === key)
    return true;
  gate.dataset.key = key;
  const active = restart ? ordered.find((s) => s.needs_restart) : missing[0];
  const activeInfo = active ? PERMISSION_INFO[active.id] ?? [active.id, "", active.id, "alert", "settings"] : null;
  const primaryLabel = restart ? "Quit and reopen" : active && active.state === "denied" && activeInfo ? `Open ${activeInfo[4]}` : `Allow ${activeInfo ? activeInfo[2] : "access"}`;
  const rowsHtml = ordered.map((s) => {
    const info = PERMISSION_INFO[s.id] ?? [s.id, "", s.id, "alert", "settings"];
    const ready = s.state === "granted" && !s.needs_restart;
    const isCurrent = active !== undefined && active.id === s.id;
    return `
        <button class="gate-row ${isCurrent ? "is-current" : ""} ${ready ? "is-ready" : ""}" type="button" data-gate-step="${esc5(s.id)}">
          <span class="gate-row-ic">${icon(info[3])}</span>
          <span class="gate-row-copy">
            <strong>${esc5(info[0])}</strong>
            <small>${esc5(info[1])}</small>
          </span>
          <span class="gate-pill ${ready ? "on" : ""}" aria-label="${ready ? "Allowed" : "Required"}"></span>
        </button>
      `;
  }).join("");
  gate.innerHTML = `
    <div class="gate-layout">
      <section class="gate-left">
        <h1 class="gate-title">Let's get you set up</h1>
        <div class="gate-rows">${rowsHtml}</div>
        <button id="gate-primary" class="gate-primary" type="button">${esc5(primaryLabel)}</button>
      </section>
      <section class="gate-right" aria-hidden="true">
        ${gatePreviewHtml(active, restart)}
      </section>
    </div>
  `;
  const triggerStep = async (stepId) => {
    try {
      await api3("/v1/permissions/setup/request", { method: "POST", body: { id: stepId } });
    } catch {}
    await refreshPermissionGate();
  };
  query3(gate, "#gate-primary")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    if (restart) {
      await restartKeyless(btn);
      return;
    }
    if (!active)
      return;
    btn.disabled = true;
    await triggerStep(active.id);
    btn.disabled = false;
  });
  gate.querySelectorAll("[data-gate-step]").forEach((row) => {
    row.addEventListener("click", async () => {
      const id = row.dataset.gateStep;
      const step = ordered.find((s) => s.id === id);
      if (!step)
        return;
      if (step.needs_restart) {
        await restartKeyless(query3(gate, "#gate-primary"));
        return;
      }
      if (step.state !== "granted")
        await triggerStep(step.id);
    });
  });
  return true;
}
async function restartKeyless(btn = null) {
  const target = btn ?? byId("gate-primary");
  if (target) {
    target.disabled = true;
    target.textContent = "Reopening Keyless...";
  }
  try {
    await api3("/v1/app/restart", { method: "POST", body: {} });
  } catch {}
  for (let attempt = 0;attempt < 50; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    try {
      await api3("/v1/status");
      location.reload();
      return;
    } catch {}
  }
  if (target) {
    target.disabled = false;
    target.textContent = "Quit and reopen";
  }
}
async function refreshPermissionGate() {
  try {
    const res = await api3("/v1/permissions/setup");
    const blocked = renderPermissionGate(res.steps || []);
    if (!blocked)
      stopSetupPoll();
    return blocked;
  } catch {
    return false;
  }
}
function startPermissionGatePolling() {
  stopSetupPoll();
  state.setupPoll = window.setInterval(() => {
    refreshPermissionGate().then(async (blocked) => {
      if (!blocked) {
        await refreshCore();
        renderView();
      }
    });
  }, 1500);
}
async function requestInputPermission() {
  try {
    const res = await api3("/v1/permissions/input", {
      method: "POST",
      body: {}
    });
    if (res.ok) {
      clearError();
      await refreshCore();
      renderView();
    } else if (state.host === "macos") {
      showError("Allow Keyless in System Settings", res.message || "Input Monitoring is needed.");
    } else {
      showError("Could not grant input access", res.message || "Authorization failed", {
        command: res.manual_command,
        showGrant: true
      });
    }
  } catch (error) {
    showError("Permission request failed", errorMessage(error));
  }
}
function connectStreams() {
  liveSource("/v1/events", (source) => {
    source.addEventListener("state", () => {
      refreshCore().then(() => {
        if (state.route.kind === "home")
          renderView();
      });
    });
  });
  liveSource("/v1/gaze/stream", (source) => {
    source.addEventListener("gaze", (event) => {
      if (!(event instanceof MessageEvent) || typeof event.data !== "string")
        return;
      let delta;
      try {
        delta = JSON.parse(event.data);
      } catch {
        return;
      }
      state.gaze = mergeGaze(state.gaze, delta);
      if (delta.rig)
        state.rig = delta.rig;
      const prediction = state.gaze.prediction;
      if (state.gaze.running && prediction && prediction.face_detected && prediction.kinematics !== "blink_hold" && prediction.kinematics !== "recovery") {
        state.gazeTrail.push([prediction.x, prediction.y]);
        if (state.gazeTrail.length > 20)
          state.gazeTrail.shift();
      }
      updateChrome();
      if (state.route.kind === "home")
        updateHomeScreen();
      if (state.route.kind === "gaze")
        eyesFrame();
    });
  });
}
function initEvents() {
  document.querySelectorAll("[data-view]").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      const route = sidebarRoute(button.dataset.view);
      if (route)
        goTo(route);
    });
  });
  byId("error-dismiss-btn")?.addEventListener("click", clearError);
  byId("error-grant-btn")?.addEventListener("click", () => {
    requestInputPermission();
  });
  byId("error-cmd-copy")?.addEventListener("click", (event) => {
    const target = event.currentTarget;
    const text = byId("error-cmd-text")?.textContent ?? "";
    copyText(text, target instanceof HTMLElement ? target : null);
  });
  document.addEventListener("keydown", (event) => {
    if (state.route.kind !== "sessions")
      return;
    const target = event.target;
    if (target instanceof HTMLElement && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) {
      return;
    }
    if (event.key === "a" || event.key === "A")
      patchCurrentEvent({ accepted: true });
    else if (event.key === "r" || event.key === "R")
      patchCurrentEvent({ accepted: false });
    else if (event.key === "Delete")
      deleteCurrentEvent();
  });
}
var onboarding = new Onboarding({
  onClose: () => {
    refreshCore().then(() => renderView());
  }
});
(async function boot() {
  initResizeRedraw();
  initEvents();
  const blocked = await refreshPermissionGate();
  if (blocked)
    startPermissionGatePolling();
  await refreshCore();
  await goTo(routeFromHash());
  window.addEventListener("hashchange", () => {
    const next = routeFromHash();
    if (next.kind !== state.route.kind)
      goTo(next);
  });
  connectStreams();
  if (!IS_MAC && state.host !== "macos")
    initVoiceHud();
  if (!blocked && await Onboarding.shouldAutoOpen())
    await onboarding.open();
})();
