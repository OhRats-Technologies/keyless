import { liveSource } from '/assets/live.js';

// Voice HUD: a floating capsule with a dot-scope (WebGL port of Hex's dot plate shader), the
// live transcript. Shader attribution: see NOTICE.md.

const COLS = 44;
const ROWS = 7;
const PITCH = 7;
const PLATE_W = COLS * PITCH + 20;
const PLATE_H = ROWS * PITCH + 16;

const VERT = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  vUv = vec2(p.x, 1.0 - p.y);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

// Ported from rune_hud.wgsl `dot_scope_fragment` (plate, rim, shadow, glow, dots, halos, dither).
const FRAG = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 outColor;
uniform vec2 uRes;      // canvas pixels
uniform float uDpr;
uniform vec2 uPlate;    // plate width, height (css px)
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
float falloff(float d, float w) { return 0.5 - 0.5 * tanh(clamp(d / w, -8.0, 8.0)); }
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
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh) || 'shader');
  return sh;
}

// Braided pair of traces that follow the voice, lighting the dots; the voice's history
// travels out from the centre and leaves a short phosphor tail.
class DotScope {
  constructor() {
    this.cols = COLS; this.rows = ROWS;
    this.hist = new Float32Array(COLS / 2 + 1);
    this.value = new Float32Array(COLS * ROWS);
    this.fresh = new Float32Array(COLS * ROWS);
    this.amp = 0; this.t = 0; this.acc = 0;
    this.bytes = new Uint8Array(COLS * ROWS * 2);
  }

  step(dt, rms) {
    const db = 20 * Math.log10(Math.max(rms, 1e-5));
    const target = Math.min(1, Math.max(0, (db + 42) / 32));
    const k = target > this.amp ? 1 - Math.exp(-dt * 22) : 1 - Math.exp(-dt * 3.2);
    this.amp += (target - this.amp) * k;
    this.t += dt;
    this.acc += dt;
    while (this.acc >= 1 / 36) {
      this.acc -= 1 / 36;
      this.hist.copyWithin(1, 0);
      this.hist[0] = this.amp;
    }
    const mid = (this.rows - 1) / 2;
    const half = this.cols / 2;
    const decay = Math.exp(-dt / 0.22);
    for (let i = 0; i < this.cols; i += 1) {
      const d = Math.abs(i - (this.cols - 1) / 2);
      const a = this.hist[Math.min(this.hist.length - 1, Math.round(d))] || 0;
      const x = (i / (this.cols - 1)) * Math.PI * 2 * 1.5;
      const y1 = Math.sin(x + this.t * 5.2) * a * (mid - 0.4);
      const y2 = Math.sin(x * 1.0 + this.t * 6.7 + 2.1) * a * (mid - 0.4);
      const edge = 1 - Math.pow(d / half, 3) * 0.7;
      for (let j = 0; j < this.rows; j += 1) {
        const r = j - mid;
        const g = Math.max(Math.exp(-((r - y1) ** 2) / 0.9), Math.exp(-((r - y2) ** 2) / 0.9));
        const lit = g * (0.12 + 0.88 * a) * edge;
        const idx = j * this.cols + i;
        const prev = this.value[idx] * decay;
        this.value[idx] = Math.max(lit, prev);
        this.fresh[idx] = lit >= prev ? 1 : Math.max(0, this.fresh[idx] - dt * 2);
      }
    }
  }

  texels() {
    for (let n = 0; n < this.value.length; n += 1) {
      this.bytes[n * 2] = Math.round(Math.min(1, this.value[n]) * 255);
      this.bytes[n * 2 + 1] = Math.round(this.fresh[n] * 255);
    }
    return this.bytes;
  }
}

class Renderer {
  constructor(canvas) {
    this.canvas = canvas;
    const gl = canvas.getContext('webgl2', { premultipliedAlpha: true, alpha: true, antialias: false });
    if (!gl) throw new Error('webgl2 unavailable');
    this.gl = gl;
    const prog = gl.createProgram();
    gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog) || 'link');
    this.prog = prog;
    this.u = (n) => gl.getUniformLocation(prog, n);
    this.tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, this.tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG8, COLS, ROWS, 0, gl.RG, gl.UNSIGNED_BYTE, null);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    this.vao = gl.createVertexArray();
  }

  draw(scope, live, glow) {
    const gl = this.gl;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.round(this.canvas.clientWidth * dpr);
    const h = Math.round(this.canvas.clientHeight * dpr);
    if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; }
    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(this.prog);
    gl.bindVertexArray(this.vao);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.tex);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, COLS, ROWS, gl.RG, gl.UNSIGNED_BYTE, scope.texels());
    gl.uniform1i(this.u('uDots'), 0);
    gl.uniform2f(this.u('uRes'), w, h);
    gl.uniform1f(this.u('uDpr'), dpr);
    gl.uniform2f(this.u('uPlate'), PLATE_W, PLATE_H);
    gl.uniform1f(this.u('uPitch'), PITCH);
    gl.uniform1f(this.u('uGlow'), glow);
    gl.uniform1f(this.u('uLive'), live);
    gl.uniform1f(this.u('uOpacity'), 1);
    gl.uniform3f(this.u('uBase'), 0.435, 0.878, 0.659);  // lamp green
    gl.uniform3f(this.u('uCore'), 0.93, 1.0, 0.96);
    gl.uniform4f(this.u('uPlateCol'), 0.039, 0.055, 0.05, 0.96);
    gl.uniform4f(this.u('uRim'), 0.93, 0.91, 0.85, 0.16);
    gl.uniform4f(this.u('uShadow'), 0, 0, 0, 0.5);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}

// ---- the capsule -----------------------------------------------------------------------

export function initVoiceHud() {
  const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const hud = document.createElement('div');
  hud.className = 'voice-hud';
  hud.setAttribute('role', 'status');
  hud.setAttribute('aria-live', 'polite');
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
  const textEl = hud.querySelector('.voice-hud-text');
  const cardEl = hud.querySelector('.voice-hud-card');
  const badgeEl = hud.querySelector('.voice-hud-badge');
  const reasonEl = hud.querySelector('.voice-hud-reason');
  const respEl = hud.querySelector('.voice-hud-resp');
  const closeBtn = hud.querySelector('.voice-hud-close');

  let renderer = null;
  try { renderer = new Renderer(hud.querySelector('canvas')); } catch { renderer = null; }
  const scope = new DotScope();
  const st = {
    rms: 0, text: '', final: true, seq: 0, active: false, quietFor: 9, lastSeq: -1, shownAt: 0,
    assistant: null, lastAssistantSeq: -1, assistantAt: 0, dismissedSeq: -1, last: performance.now(),
  };

  closeBtn.addEventListener('click', () => {
    st.dismissedSeq = st.lastAssistantSeq;
    cardEl.hidden = true;
  });

  liveSource('/v1/voice/stream', (es) => es.addEventListener('voice', (e) => {
    try {
      const f = JSON.parse(e.data);
      st.rms = f.rms || 0;
      if (f.seq !== st.lastSeq) {
        if (st.lastSeq !== -1 && f.text && f.age_s != null && f.age_s < 3) {
          st.text = f.text; st.final = f.final; st.shownAt = performance.now();
        }
        st.lastSeq = f.seq;
      }
      const a = f.assistant;
      if (a && a.seq && a.seq !== st.lastAssistantSeq) {
        if (st.lastAssistantSeq !== -1 || (a.age_s != null && a.age_s < 6)) {
          st.assistant = a;
          st.assistantAt = performance.now();
        }
        st.lastAssistantSeq = a.seq;
      }
    } catch { /* ignore a malformed frame */ }
  }));

  const phaseLabels = {
    thinking: 'Thinking',
    acting: 'Action',
    responding: 'Assistant',
    error: 'Error',
  };

  function frame(now) {
    const dt = Math.min(0.05, (now - st.last) / 1000);
    st.last = now;
    scope.step(dt, reduce ? Math.min(st.rms, 0.02) : st.rms);
    const loud = st.rms > 0.012;
    if (loud) st.quietFor = 0; else st.quietFor += dt;
    const recent = st.text && now - st.shownAt < (st.final ? 4500 : 2500);
    const a = st.assistant;
    const aWindow = a && a.phase === 'thinking' ? 20000 : 12000;
    const showAssistant = Boolean(
      a && a.phase && a.phase !== 'idle' && a.seq !== st.dismissedSeq && (now - st.assistantAt < aWindow)
    );
    const active = loud || st.quietFor < 0.9 || recent || showAssistant;
    if (active && !st.active) { st.active = true; hud.hidden = false; requestAnimationFrame(() => hud.classList.add('on')); }
    if (!active && st.active) { st.active = false; hud.classList.remove('on'); setTimeout(() => { if (!st.active) hud.hidden = true; }, 260); }
    if (st.active) {
      textEl.textContent = recent ? st.text : '';
      textEl.classList.toggle('partial', !st.final);
      textEl.hidden = !recent;
      if (showAssistant && a) {
        cardEl.hidden = false;
        cardEl.dataset.phase = a.phase || '';
        badgeEl.textContent = phaseLabels[a.phase] || a.phase || 'Assistant';
        reasonEl.textContent = a.reasoning || '';
        const body = a.response || (a.phase === 'thinking' ? (a.transcript || 'Working on it...') : '');
        respEl.textContent = body;
        respEl.hidden = !body;
      } else {
        cardEl.hidden = true;
      }
      if (renderer) renderer.draw(scope, Math.min(1, scope.amp * 2), Math.min(1, scope.amp * 1.4));
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}
