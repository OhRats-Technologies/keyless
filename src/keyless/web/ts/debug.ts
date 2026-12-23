// Live Agent Output Debug View: streaming reasoning, tool calls, actions, and raw payloads.

import type { AgentDebugSnapshot } from './types.js';

type DebugFilter = 'all' | 'thoughts' | 'tools' | 'actions' | 'errors';

interface DebugState {
  snapshot: AgentDebugSnapshot | null;
  paused: boolean;
  filter: DebugFilter;
  expanded: Set<string>;
  copied: boolean;
  stream: EventSource | null;
  root: HTMLElement | null;
}

const dbg: DebugState = {
  snapshot: null,
  paused: false,
  filter: 'all',
  expanded: new Set<string>(),
  copied: false,
  stream: null,
  root: null,
};

function esc(value: unknown): string {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function fmtClock(tsSeconds: number | undefined): string {
  if (!tsSeconds) return '';
  const d = new Date(tsSeconds * 1000);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function fmtIso(iso: string | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

interface UnifiedRow {
  id: string;
  kind: 'thought' | 'tool' | 'action' | 'error';
  time: string;
  sortTs: number;
  label: string;
  model: string;
  duration: string;
  summary: string;
  detail: string;
  raw: unknown;
}

function buildRows(snap: AgentDebugSnapshot): UnifiedRow[] {
  const rows: UnifiedRow[] = [];

  for (const ev of snap.events || []) {
    if (ev.kind === 'thought') {
      rows.push({
        id: `thought:${ev.stream_id ?? ev.seq}`,
        kind: 'thought',
        time: fmtClock(ev.timestamp_s),
        sortTs: ev.timestamp_s || 0,
        label: ev.done ? 'Thought' : 'Thinking',
        model: ev.model || '',
        duration: typeof ev.seconds === 'number' ? `${ev.seconds.toFixed(2)}s` : '',
        summary: (ev.text || '').split('\n')[0].slice(0, 140),
        detail: ev.text || '',
        raw: ev,
      });
    } else {
      rows.push({
        id: `tool:${ev.seq}`,
        kind: ev.ok === false ? 'error' : 'tool',
        time: fmtClock(ev.timestamp_s),
        sortTs: ev.timestamp_s || 0,
        label: ev.tool || 'Tool',
        model: ev.model || '',
        duration: typeof ev.run_s === 'number' ? `${Math.round(ev.run_s * 1000)}ms` : '',
        summary: [ev.target, ev.outcome].filter(Boolean).join(': '),
        detail: ev.thought || ev.outcome || '',
        raw: ev,
      });
    }
  }

  for (const act of snap.actions || []) {
    const isErr = act.success === false;
    const ts = act.created_at ? Date.parse(act.created_at) / 1000 : 0;
    rows.push({
      id: `act:${act.id}`,
      kind: isErr ? 'error' : 'action',
      time: fmtIso(act.created_at),
      sortTs: Number.isFinite(ts) ? ts : 0,
      label: act.route || act.tier || 'Action',
      model: act.app || '',
      duration: typeof act.latency_ms === 'number' ? `${Math.round(act.latency_ms)}ms` : '',
      summary: [act.transcript, act.target].filter(Boolean).join(' -> ') || act.result || '',
      detail: act.result || '',
      raw: act,
    });
  }

  rows.sort((a, b) => b.sortTs - a.sortTs);
  return rows;
}

function matchesFilter(row: UnifiedRow, filter: DebugFilter): boolean {
  if (filter === 'all') return true;
  if (filter === 'thoughts') return row.kind === 'thought';
  if (filter === 'tools') return row.kind === 'tool';
  if (filter === 'actions') return row.kind === 'action';
  return row.kind === 'error';
}

function renderLiveTurn(snap: AgentDebugSnapshot): string {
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

  const phase = asst?.phase || (tr?.final ? 'final' : 'listening');
  const model = asst?.model || snap.water.loaded_model || '';
  const coords =
    asst?.coords && asst.coords.length === 2 ? `(${asst.coords[0]}, ${asst.coords[1]})` : '';
  const actionLine = [asst?.action, asst?.target, coords].filter(Boolean).join(' ');

  return `
    <section class="dbg-card">
      <div class="dbg-card-head">
        <h2>Current turn</h2>
        <div class="dbg-meta">
          ${model ? `<span class="dbg-mono">${esc(model)}</span>` : ''}
          <span class="dbg-badge">${esc(phase)}</span>
        </div>
      </div>
      ${
        asst?.transcript || tr?.text
          ? `<div class="dbg-field">
              <div class="dbg-field-label">Input</div>
              <div class="dbg-mono-block">${esc(asst?.transcript || tr?.text || '')}</div>
            </div>`
          : ''
      }
      ${
        asst?.reasoning
          ? `<div class="dbg-field">
              <div class="dbg-field-label">Reasoning</div>
              <pre class="dbg-pre">${esc(asst.reasoning)}</pre>
            </div>`
          : ''
      }
      ${
        actionLine
          ? `<div class="dbg-field">
              <div class="dbg-field-label">Action</div>
              <div class="dbg-mono-block">${esc(actionLine)}</div>
            </div>`
          : ''
      }
      ${
        asst?.response
          ? `<div class="dbg-field">
              <div class="dbg-field-label">Output</div>
              <pre class="dbg-pre">${esc(asst.response)}</pre>
            </div>`
          : ''
      }
    </section>
  `;
}

function renderRow(row: UnifiedRow): string {
  const open = dbg.expanded.has(row.id);
  return `
    <div class="dbg-row ${row.kind === 'error' ? 'dbg-row-err' : ''}">
      <button class="dbg-row-head" type="button" data-dbg-toggle="${esc(row.id)}" aria-expanded="${open ? 'true' : 'false'}">
        <span class="dbg-time dbg-mono">${esc(row.time || '--:--:--')}</span>
        <span class="dbg-badge dbg-badge-${esc(row.kind)}">${esc(row.label)}</span>
        <span class="dbg-summary">${esc(row.summary || '(empty)')}</span>
        ${row.model ? `<span class="dbg-mono dbg-row-meta">${esc(row.model)}</span>` : ''}
        ${row.duration ? `<span class="dbg-mono dbg-row-meta">${esc(row.duration)}</span>` : ''}
      </button>
      ${
        open
          ? `<div class="dbg-row-body">
              ${row.detail ? `<pre class="dbg-pre">${esc(row.detail)}</pre>` : ''}
              <pre class="dbg-pre dbg-pre-json">${esc(JSON.stringify(row.raw, null, 2))}</pre>
            </div>`
          : ''
      }
    </div>
  `;
}

export function setDebugSnapshot(snap: AgentDebugSnapshot | null): void {
  dbg.snapshot = snap;
}

export function stopDebugStream(): void {
  if (dbg.stream) {
    dbg.stream.close();
    dbg.stream = null;
  }
  dbg.root = null;
}

export function startDebugStream(root: HTMLElement): void {
  dbg.root = root;
  if (dbg.stream) return;
  const es = new EventSource('/v1/debug/stream');
  es.addEventListener('debug', (ev: MessageEvent<string>) => {
    if (dbg.paused) return;
    try {
      dbg.snapshot = JSON.parse(ev.data) as AgentDebugSnapshot;
      if (dbg.root) renderDebugView(dbg.root);
    } catch {
      // Ignore malformed SSE frame.
    }
  });
  dbg.stream = es;
}

export function renderDebugView(root: HTMLElement): void {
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
  const filters: Array<[DebugFilter, string]> = [
    ['all', `All (${allRows.length})`],
    ['thoughts', 'Thoughts'],
    ['tools', 'Tools'],
    ['actions', 'Actions'],
    ['errors', 'Errors'],
  ];

  const waterText = snap.water.reachable
    ? `${snap.water.loaded_model || 'Ready'} (vision: ${snap.water.vision ? 'on' : 'off'})`
    : `Offline (${snap.water.url})`;

  root.innerHTML = `
    <div class="dbg-shell">
      <div class="dbg-head">
        <div>
          <h1>Agent output</h1>
          <p class="muted">Live reasoning, tool calls, and structured outputs from the local control plane.</p>
        </div>
        <div class="dbg-actions">
          <button id="dbg-pause" class="btn btn-sm" type="button">${dbg.paused ? 'Resume stream' : 'Pause stream'}</button>
          <button id="dbg-clear" class="btn btn-sm" type="button">Clear</button>
          <button id="dbg-copy" class="btn btn-primary btn-sm" type="button">${dbg.copied ? 'Copied' : 'Copy JSON'}</button>
        </div>
      </div>

      <section class="dbg-telemetry" aria-label="Runtime status">
        <div class="dbg-cell">
          <span class="dbg-cell-label">Engine</span>
          <span class="dbg-mono">${esc(snap.status.state)}</span>
        </div>
        <div class="dbg-cell" title="${esc(snap.gpu.supported ? snap.gpu.device : snap.gpu.detail)}">
          <span class="dbg-cell-label">GPU</span>
          <span class="dbg-mono">${esc(snap.gpu.supported ? snap.gpu.device : 'Unsupported (CPU-only)')}</span>
        </div>
        <div class="dbg-cell" title="${esc(waterText)}">
          <span class="dbg-cell-label">Water</span>
          <span class="dbg-mono">${esc(waterText)}</span>
        </div>
        <div class="dbg-cell">
          <span class="dbg-cell-label">Stream</span>
          <span class="dbg-mono">${dbg.paused ? 'Paused' : 'Live'}</span>
        </div>
      </section>

      ${renderLiveTurn(snap)}

      <section class="dbg-card">
        <div class="dbg-card-head">
          <h2>Event stream</h2>
          <div class="dbg-filters" role="tablist" aria-label="Filter events">
            ${filters
              .map(
                ([key, label]) =>
                  `<button class="dbg-filter ${dbg.filter === key ? 'active' : ''}" type="button" data-dbg-filter="${key}">${esc(label)}</button>`,
              )
              .join('')}
          </div>
        </div>
        ${
          visibleRows.length
            ? `<div class="dbg-list">${visibleRows.map(renderRow).join('')}</div>`
            : `<div class="dbg-empty">No matching agent events yet.</div>`
        }
      </section>
    </div>
  `;

  root.querySelector<HTMLButtonElement>('#dbg-pause')?.addEventListener('click', () => {
    dbg.paused = !dbg.paused;
    renderDebugView(root);
  });

  root.querySelector<HTMLButtonElement>('#dbg-clear')?.addEventListener('click', async () => {
    try {
      const res = await fetch('/v1/debug/agent/clear', { method: 'POST' });
      if (res.ok) {
        dbg.snapshot = (await res.json()) as AgentDebugSnapshot;
      }
      dbg.expanded.clear();
      renderDebugView(root);
    } catch {
      // Leave current view intact on transient error.
    }
  });

  root.querySelector<HTMLButtonElement>('#dbg-copy')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(snap, null, 2));
      dbg.copied = true;
      renderDebugView(root);
      window.setTimeout(() => {
        dbg.copied = false;
        if (dbg.root === root) renderDebugView(root);
      }, 1600);
    } catch {
      // Clipboard may be unavailable in headless contexts.
    }
  });

  root.querySelectorAll<HTMLButtonElement>('[data-dbg-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = btn.dataset.dbgFilter as DebugFilter | undefined;
      if (next) {
        dbg.filter = next;
        renderDebugView(root);
      }
    });
  });

  root.querySelectorAll<HTMLButtonElement>('[data-dbg-toggle]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.dataset.dbgToggle;
      if (!id) return;
      if (dbg.expanded.has(id)) dbg.expanded.delete(id);
      else dbg.expanded.add(id);
      renderDebugView(root);
    });
  });
}
