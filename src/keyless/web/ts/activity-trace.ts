// Read-only trace for the Activity tab: newest first, one collapsed row per
// turn, with the model's reasoning, steps and reply inside.
import { icon } from './icons.js';
import type { HistoryEntry } from './types.js';

const esc = (value: unknown): string =>
  String(value ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

interface Step {
  route: string;
  detail: string;
}

function engineLabel(item: HistoryEntry): string {
  const tier = item.tier.toLowerCase();
  const route = item.route.toLowerCase();
  if (tier === 'd1_system1') return 'd1 System-1';
  if (tier === 'llm_vision') return 'Screenshot LLM';
  if (tier === 'vlm' || route === 'gaze_vlm_click') return 'Vision';
  if (tier === 'llm' || ['assistant', 'terminal', 'browser_agent'].includes(route)) return 'LLM';
  if (route === 'dictation') return 'Dictation';
  if (route === 'deterministic' || tier === 'direct') return 'Direct action';
  return route ? route.replace(/_/g, ' ') : 'Keyless';
}

interface Thought {
  model: string;
  seconds: number;
  text: string;
}

function thoughtsOf(item: HistoryEntry): Thought[] {
  const raw = item.details?.['thoughts'];
  if (!Array.isArray(raw)) return [];
  return raw.map((t) => {
    const rec = t as Record<string, unknown>;
    return {
      model: String(rec['model'] ?? ''),
      seconds: Number(rec['seconds'] ?? 0),
      text: String(rec['text'] ?? ''),
    };
  });
}

function stepsOf(item: HistoryEntry): Step[] {
  const raw = item.details?.['steps'];
  if (!Array.isArray(raw)) return [];
  return raw.map((s) => {
    const rec = s as Record<string, unknown>;
    return { route: String(rec['route'] ?? ''), detail: String(rec['detail'] ?? '') };
  });
}

interface Call {
  n: number;
  tool: string;
  target: string;
  outcome: string;
  ok: boolean;
  thought: string;
  model: string;
  thinkS: number;
  runS: number;
}

function callsOf(item: HistoryEntry): Call[] {
  const raw = item.details?.['calls'];
  if (!Array.isArray(raw)) return [];
  return raw.map((c) => {
    const r = c as Record<string, unknown>;
    return {
      n: Number(r['n'] ?? 0),
      tool: String(r['tool'] ?? ''),
      target: String(r['target'] ?? ''),
      outcome: String(r['outcome'] ?? ''),
      ok: r['ok'] !== false,
      thought: String(r['thought'] ?? ''),
      model: String(r['model'] ?? ''),
      thinkS: Number(r['think_s'] ?? 0),
      runS: Number(r['run_s'] ?? 0),
    };
  });
}

const secs = (s: number): string => (s < 10 ? s.toFixed(2) : s.toFixed(1));

function clock(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
}

function dayLabel(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const today = new Date();
  const yesterday = new Date(today.getTime() - 86_400_000);
  if (date.toDateString() === today.toDateString()) return 'Today';
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday';
  return date.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' });
}

function chips(item: HistoryEntry): string {
  const d = item.details ?? {};
  const out: string[] = [];
  const target = String(d['target'] ?? item.target ?? '').trim();
  if (target) out.push(`Target: ${target}`);
  const command = String(d['command'] ?? '').trim();
  if (command) out.push(`Command: ${command}`);
  const x = Number(d['x']);
  const y = Number(d['y']);
  if (d['x'] !== undefined && d['y'] !== undefined && Number.isFinite(x) && Number.isFinite(y)) {
    out.push(`At ${Math.round(x)}, ${Math.round(y)}`);
  }
  const ms = item.latency_ms;
  if (ms > 0) out.push(ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`);
  return out.map((c) => `<span class="tr-chip">${esc(c)}</span>`).join('');
}

export interface TraceView {
  /** Keys of the <details> the user has open: `t<id>` for a turn, `r<id>.<n>` for a thought. */
  open: ReadonlySet<string>;
  /** How many turns to render, newest first. */
  limit: number;
}

const openAttr = (view: TraceView, key: string): string => (view.open.has(key) ? ' open' : '');

function thinkBlock(id: number, n: number, thought: Thought, view: TraceView): string {
  const secs = thought.seconds > 0 ? thought.seconds.toFixed(thought.seconds < 10 ? 2 : 1) : '';
  const label = secs ? `Thought for ${secs} seconds` : 'Thought';
  const key = `r${id}.${n}`;
  return `<div class="tr-think-wrap">
    ${thought.model ? `<span class="tr-model">${esc(thought.model)}</span>` : ''}
    <details class="tr-think" data-key="${key}"${openAttr(view, key)}>
      <summary>${esc(label)}</summary>
      <pre class="tr-think-body">${esc(thought.text)}</pre>
    </details>
  </div>`;
}

/** LM Studio-style: model name, collapsible thoughts and tool calls in order, then the answer. */
function agentTrace(id: number, calls: Call[], view: TraceView): { body: string; answer: string } {
  const parts: string[] = [];
  let answer = '';
  let lastModel = '';
  for (const c of calls) {
    if (c.model && c.model !== lastModel) {
      lastModel = c.model;
      parts.push(`<span class="tr-model">${esc(c.model)}</span>`);
    }
    if (c.thought) {
      const key = `r${id}.${c.n}t`;
      const label = c.thinkS > 0 ? `Thought for ${secs(c.thinkS)} seconds` : 'Thought';
      parts.push(`<details class="tr-think" data-key="${key}"${openAttr(view, key)}>
        <summary>${esc(label)}</summary><pre class="tr-think-body">${esc(c.thought)}</pre></details>`);
    }
    if (c.tool === 'done') {
      answer = c.outcome;
      continue;
    }
    const key = `r${id}.${c.n}c`;
    const run = c.runS > 0 ? `${secs(c.runS)} s` : '';
    parts.push(`<details class="tr-call${c.ok ? '' : ' tr-call-bad'}" data-key="${key}"${openAttr(view, key)}>
      <summary>
        <span class="tr-call-tool">${esc(c.tool)}</span>
        ${c.target ? `<span class="tr-pill">${esc(c.target)}</span>` : ''}
        ${run ? `<span class="tr-call-time">${esc(run)}</span>` : ''}
      </summary>
      <pre class="tr-think-body">${esc(c.outcome)}</pre></details>`);
  }
  return { body: parts.join(''), answer };
}

function turn(item: HistoryEntry, view: TraceView): string {
  const said = item.transcript.trim() || item.route.replace(/_/g, ' ');
  const reply = (callsOf(item).find((c) => c.tool === 'done')?.outcome ?? item.result).trim();
  const failed = !item.success;
  const steps = stepsOf(item);
  const stepList = steps.length
    ? `<ol class="tr-steps">${steps
        .map(
          (s) =>
            `<li><span class="tr-step-route">${esc(s.route.replace(/_/g, ' '))}</span><span>${esc(s.detail)}</span></li>`,
        )
        .join('')}</ol>`
    : '';
  const calls = callsOf(item);
  const agent = calls.length ? agentTrace(item.id, calls, view) : null;
  const thoughts = agent
    ? agent.body
    : thoughtsOf(item)
        .map((t, n) => thinkBlock(item.id, n, t, view))
        .join('');
  const key = `t${item.id}`;
  const status = failed
    ? `<span class="tr-status tr-bad" title="Failed">${icon('alert')}</span>`
    : `<span class="tr-status tr-ok" title="Done">${icon('check')}</span>`;
  const reasoned = thoughtsOf(item).length > 0 || calls.some((c) => c.thought);
  return `<li class="tr-item">
    <details class="tr-turn${failed ? ' tr-failed' : ''}" data-key="${key}"${openAttr(view, key)}>
      <summary>
        ${status}
        <span class="tr-text">
          <span class="tr-said">${esc(said)}</span>
          ${reply ? `<span class="tr-peek">${esc(reply)}</span>` : ''}
        </span>
        <span class="tr-tags">${reasoned ? '<span class="tr-engine">Reasoned</span>' : ''}<span class="tr-engine">${esc(engineLabel(item))}</span><time class="tr-time">${esc(clock(item.created_at))}</time></span>
      </summary>
      <div class="tr-detail">
        ${thoughts}
        ${stepList}
        ${reply ? `<div class="tr-bubble">${esc(reply)}</div>` : ''}
        <div class="tr-chips">${chips(item)}</div>
      </div>
    </details>
  </li>`;
}

/** `items` arrives newest first from /v1/history and is rendered in that order. */
export function renderTrace(items: HistoryEntry[], view: TraceView): string {
  let day = '';
  const parts: string[] = [];
  for (const item of items.slice(0, view.limit)) {
    const label = dayLabel(item.created_at);
    if (label && label !== day) {
      day = label;
      parts.push(`<li class="tr-day" role="separator"><span>${esc(label)}</span></li>`);
    }
    parts.push(turn(item, view));
  }
  const more = items.length - view.limit;
  const footer =
    more > 0
      ? `<li class="tr-more"><button type="button" class="btn-ghost" data-trace-more>Show ${Math.min(more, 25)} earlier</button></li>`
      : '';
  return `<ol class="trace" aria-label="Activity trace">${parts.join('')}${footer}</ol>`;
}

/** Remember which disclosures are open across the 1.5 s refresh, and wire "Show earlier". */
export function bindTrace(root: HTMLElement, open: Set<string>, onMore: () => void): void {
  root.querySelectorAll<HTMLDetailsElement>('details[data-key]').forEach((el) => {
    el.addEventListener('toggle', () => {
      const key = el.dataset['key'] ?? '';
      if (el.open) open.add(key);
      else open.delete(key);
    });
  });
  root.querySelector<HTMLButtonElement>('[data-trace-more]')?.addEventListener('click', onMore);
}
