import { liveSource } from './live.js';
import type { AssistantHudState, VoiceStreamFrame } from './types.js';

// Voice HUD: a floating capsule with a dot-scope (WebGL port of Hex's dot plate shader),
// live transcript, and Cluely-style LLM reasoning/response card.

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

const FRAG = `#version 300 es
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

function compile(gl: WebGL2RenderingContext, type: number, src: string): WebGLShader {
  const sh = gl.createShader(type);
  if (!sh) throw new Error('shader');
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    throw new Error(gl.getShaderInfoLog(sh) || 'shader');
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

  step(dt: number, rms: number): void {
    const db = 20 * Math.log10(Math.max(rms, 1e-5));
    const norm = Math.max(0, Math.min(1, (db + 55) / 45));
    const target = Math.pow(norm, 0.85);
    const k = target > this.amp ? 1 - Math.exp(-dt * 24) : 1 - Math.exp(-dt * 7);
    this.amp += (target - this.amp) * k;
    this.t += dt;
    this.acc += dt;
    const rate = 1 / 48;
    while (this.acc >= rate) {
      this.acc -= rate;
      for (let i = this.hist.length - 1; i > 0; i -= 1) {
        this.hist[i] = this.hist[i - 1] ?? 0;
      }
      this.hist[0] = this.amp;
    }
    const decay = Math.exp(-dt * 8.5);
    const freshDecay = Math.exp(-dt * 12);
    const midC = (this.cols - 1) * 0.5;
    const midR = (this.rows - 1) * 0.5;
    for (let j = 0; j < this.rows; j += 1) {
      for (let i = 0; i < this.cols; i += 1) {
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
        const hit = Math.max(
          Math.exp(-d1 * d1 * 2.2) * (0.12 + 0.88 * env),
          Math.exp(-d2 * d2 * 2.4) * (0.08 + 0.72 * env),
        );
        if (hit > (this.value[idx] ?? 0)) {
          this.value[idx] = hit;
          this.fresh[idx] = Math.min(1, hit * 1.15);
        }
      }
    }
  }

  texels(): Uint8Array {
    for (let k = 0; k < this.value.length; k += 1) {
      this.bytes[k * 2] = Math.round(Math.max(0, Math.min(1, this.value[k] ?? 0)) * 255);
      this.bytes[k * 2 + 1] = Math.round(Math.max(0, Math.min(1, this.fresh[k] ?? 0)) * 255);
    }
    return this.bytes;
  }
}

class Renderer {
  canvas: HTMLCanvasElement;
  gl: WebGL2RenderingContext;
  prog: WebGLProgram;
  vao: WebGLVertexArrayObject | null;
  tex: WebGLTexture | null;
  locs = new Map<string, WebGLUniformLocation | null>();

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas;
    const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false });
    if (!gl) throw new Error('webgl2 unavailable');
    this.gl = gl;
    const prog = gl.createProgram();
    if (!prog) throw new Error('program');
    gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(prog) || 'link');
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

  u(name: string): WebGLUniformLocation | null {
    if (!this.locs.has(name)) {
      this.locs.set(name, this.gl.getUniformLocation(this.prog, name));
    }
    return this.locs.get(name) ?? null;
  }

  draw(scope: DotScope, glow: number, live: number): void {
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
    gl.uniform1i(this.u('uDots'), 0);
    gl.uniform2f(this.u('uRes'), w, h);
    gl.uniform1f(this.u('uDpr'), dpr);
    gl.uniform2f(this.u('uPlate'), PLATE_W, PLATE_H);
    gl.uniform1f(this.u('uPitch'), PITCH);
    gl.uniform1f(this.u('uGlow'), glow);
    gl.uniform1f(this.u('uLive'), live);
    gl.uniform1f(this.u('uOpacity'), 1);
    gl.uniform3f(this.u('uBase'), 0.435, 0.878, 0.659);
    gl.uniform3f(this.u('uCore'), 0.93, 1.0, 0.96);
    gl.uniform4f(this.u('uPlateCol'), 0.039, 0.055, 0.05, 0.96);
    gl.uniform4f(this.u('uRim'), 0.93, 0.91, 0.85, 0.16);
    gl.uniform4f(this.u('uShadow'), 0, 0, 0, 0.5);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}

const PHASE_LABELS: Record<string, string> = {
  thinking: 'Thinking',
  acting: 'Action',
  responding: 'Assistant',
  error: 'Error',
};

export function initVoiceHud(): void {
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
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
  const canvas = hud.querySelector<HTMLCanvasElement>('canvas');
  const textNode = hud.querySelector<HTMLElement>('.voice-hud-text');
  const cardNode = hud.querySelector<HTMLElement>('.voice-hud-card');
  const badgeNode = hud.querySelector<HTMLElement>('.voice-hud-badge');
  const reasonNode = hud.querySelector<HTMLElement>('.voice-hud-reason');
  const respNode = hud.querySelector<HTMLElement>('.voice-hud-resp');
  const closeBtn = hud.querySelector<HTMLButtonElement>('.voice-hud-close');
  if (!canvas || !textNode || !cardNode || !badgeNode || !reasonNode || !respNode || !closeBtn) return;
  const textEl: HTMLElement = textNode;
  const cardEl: HTMLElement = cardNode;
  const badgeEl: HTMLElement = badgeNode;
  const reasonEl: HTMLElement = reasonNode;
  const respEl: HTMLElement = respNode;

  let renderer: Renderer | null = null;
  try {
    renderer = new Renderer(canvas);
  } catch {
    renderer = null;
  }
  const scope = new DotScope();
  const st: {
    rms: number;
    text: string;
    final: boolean;
    active: boolean;
    quietFor: number;
    lastSeq: number;
    shownAt: number;
    assistant: AssistantHudState | null;
    lastAssistantSeq: number;
    assistantAt: number;
    dismissedSeq: number;
    last: number;
  } = {
    rms: 0,
    text: '',
    final: true,
    active: false,
    quietFor: 9,
    lastSeq: -1,
    shownAt: 0,
    assistant: null,
    lastAssistantSeq: -1,
    assistantAt: 0,
    dismissedSeq: -1,
    last: performance.now(),
  };

  closeBtn.addEventListener('click', () => {
    st.dismissedSeq = st.lastAssistantSeq;
    cardEl.hidden = true;
  });

  liveSource('/v1/voice/stream', (es) =>
    es.addEventListener('voice', (e) => {
      try {
        const f = JSON.parse((e as MessageEvent<string>).data) as VoiceStreamFrame;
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
          if (st.lastAssistantSeq !== -1 || (a.age_s != null && a.age_s < 6)) {
            st.assistant = a;
            st.assistantAt = performance.now();
          }
          st.lastAssistantSeq = a.seq;
        }
      } catch {
        // Ignore a malformed frame.
      }
    }),
  );

  function frame(now: number): void {
    const dt = Math.min(0.05, (now - st.last) / 1000);
    st.last = now;
    scope.step(dt, reduce ? Math.min(st.rms, 0.02) : st.rms);
    const loud = st.rms > 0.012;
    if (loud) st.quietFor = 0;
    else st.quietFor += dt;
    const recent = Boolean(st.text && now - st.shownAt < (st.final ? 4500 : 2500));
    const a = st.assistant;
    const aWindow = a && a.phase === 'thinking' ? 20000 : 12000;
    const showAssistant = Boolean(
      a && a.phase && a.phase !== 'idle' && a.seq !== st.dismissedSeq && now - st.assistantAt < aWindow,
    );
    const active = loud || st.quietFor < 0.9 || recent || showAssistant;
    if (active && !st.active) {
      st.active = true;
      hud.hidden = false;
      requestAnimationFrame(() => hud.classList.add('on'));
    }
    if (!active && st.active) {
      st.active = false;
      hud.classList.remove('on');
      setTimeout(() => {
        if (!st.active) hud.hidden = true;
      }, 260);
    }
    if (st.active) {
      textEl.textContent = recent ? st.text : '';
      textEl.classList.toggle('partial', !st.final);
      textEl.hidden = !recent;
      if (showAssistant && a) {
        cardEl.hidden = false;
        cardEl.dataset.phase = a.phase || '';
        badgeEl.textContent = PHASE_LABELS[a.phase] ?? (a.phase || 'Assistant');
        reasonEl.textContent = a.reasoning || '';
        const body = a.response || (a.phase === 'thinking' ? a.transcript || 'Working on it...' : '');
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
