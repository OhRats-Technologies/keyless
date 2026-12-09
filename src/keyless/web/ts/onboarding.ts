// Keyless 5-step guided onboarding: Welcome -> Control Mode -> System Access -> Speech & AI -> Ready.
import type {
  ApiOptions,
  InputPermissionResult,
  LlmProviders,
  PermissionRequestResult,
  PermissionStep,
  SetupDocument,
  SetupStep,
} from './types.js';

const DISMISS_KEY = 'keyless.onboard.dismissed';
const POLL_MS = 1600;
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

type ControlModeId = 'voice' | 'wake' | 'silent';

interface ModeOption {
  id: ControlModeId;
  title: string;
  badge: string;
  body: string;
  patch: { always_on_voice: boolean; wake_word_enabled: boolean; silent_blink_mode: boolean };
}

const CONTROL_MODES: readonly ModeOption[] = [
  {
    id: 'voice',
    title: 'Hands-free Voice',
    badge: 'Recommended',
    body: 'Speak naturally anytime — no push-to-talk key. The AI understands your screen and intent.',
    patch: { always_on_voice: true, wake_word_enabled: false, silent_blink_mode: false },
  },
  {
    id: 'wake',
    title: 'Wake Word ("Hey Keyless")',
    badge: 'Shared spaces',
    body: 'Stays hands-free while ignoring background chatter until you say "Hey Keyless".',
    patch: { always_on_voice: true, wake_word_enabled: true, silent_blink_mode: false },
  },
  {
    id: 'silent',
    title: 'Silent Mode (Public)',
    badge: 'No speaking',
    body: 'Mic and speech stay off. Long blink = Yes, Head L/R = Next/Navigate, Head U/D = Scroll.',
    patch: { always_on_voice: false, wake_word_enabled: false, silent_blink_mode: true },
  },
];

function esc(value: unknown): string {
  return String(value).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c] ?? c));
}

function errorText(payload: unknown, status: number): string {
  if (typeof payload === 'object' && payload !== null && 'error' in payload) {
    const error = (payload as { error?: unknown }).error;
    if (typeof error === 'string' && error) return error;
  }
  return `HTTP ${status}`;
}

async function api<T>(path: string, opts: ApiOptions = {}): Promise<T> {
  const res = await fetch(path, {
    method: opts.method ?? 'GET',
    headers: opts.body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body:
      opts.body === undefined
        ? undefined
        : typeof opts.body === 'string'
          ? opts.body
          : JSON.stringify(opts.body),
  });
  const data: unknown = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(errorText(data, res.status));
  return data as T;
}

function query<T extends Element>(root: ParentNode, selector: string): T | null {
  return root.querySelector<T>(selector);
}

function activeMode(doc: SetupDocument | null): ControlModeId {
  const cfg = doc?.config;
  if (cfg?.silent_blink_mode) return 'silent';
  if (cfg?.wake_word_enabled) return 'wake';
  return 'voice';
}

function rowSignature(rows: PermissionStep[]): string {
  return rows.map((row) => `${row.id}:${row.state}:${row.needs_restart}`).join('|');
}

const INTRO_VISUAL = `
  <div class="ob-hero">
    <div class="ob-brand-orb" aria-hidden="true">
      <svg viewBox="0 0 64 64" width="52" height="52">
        <circle cx="32" cy="32" r="22" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.45"/>
        <circle cx="32" cy="32" r="11" fill="none" stroke="currentColor" stroke-width="2.5"/>
        <circle cx="32" cy="32" r="4" fill="currentColor"/>
      </svg>
    </div>
  </div>`;

const BURST = `<div class="ob-hero"><div class="ob-burst">
  <svg viewBox="0 0 120 120" aria-hidden="true">
    <circle class="disc" cx="60" cy="60" r="44"></circle>
    <path class="tick" d="M41 61 l13 13 l26 -28" pathLength="1"></path>
  </svg>
</div></div>`;

export class Onboarding {
  private onClose: () => void;
  private root: HTMLDivElement | null = null;
  private card: HTMLDivElement | null = null;
  private doc: SetupDocument | null = null;
  private llm: LlmProviders | null = null;
  private step: SetupStep['id'] | '' = '';
  private poll: number | null = null;
  private error = '';
  private info = '';
  private keys = (event: KeyboardEvent): void => this._onKey(event);
  private rowSig = '';
  private modelSig = '';

  constructor({ onClose }: { onClose?: () => void } = {}) {
    this.onClose = onClose ?? (() => {});
  }

  static async shouldAutoOpen(): Promise<boolean> {
    try {
      if (localStorage.getItem(DISMISS_KEY) === '1') return false;
    } catch {
      // Storage is optional.
    }
    const doc = await api<SetupDocument>('/v1/setup').catch(() => null);
    return Boolean(doc && doc.auto_open);
  }

  async open({ reset = false }: { reset?: boolean } = {}): Promise<void> {
    if (this.root) return;
    if (reset) {
      try { localStorage.removeItem(DISMISS_KEY); } catch { /* optional */ }
      await api<SetupDocument>('/v1/setup', { method: 'POST', body: { action: 'reset' } }).catch(() => null);
    }
    const [doc, llm] = await Promise.all([
      api<SetupDocument>('/v1/setup').catch(() => null),
      api<LlmProviders>('/v1/llm/providers').catch(() => null),
    ]);
    if (!doc) return;
    this.doc = doc;
    this.llm = llm;
    this.error = '';
    this.info = '';
    this.root = document.createElement('div');
    this.root.className = 'ob';
    this.root.setAttribute('role', 'dialog');
    this.root.setAttribute('aria-modal', 'true');
    this.root.setAttribute('aria-label', 'Set up Keyless');
    this.root.innerHTML = `
      <div class="ob-top">
        <span class="ob-brand-name">Keyless</span>
        <div class="ob-pips" aria-label="Setup progress">${doc.steps
          .map((step, idx) => `<button class="ob-pip" type="button" data-step="${esc(step.id)}" aria-label="Step ${idx + 1}: ${esc(step.title)}"></button>`)
          .join('')}</div>
        <button class="ob-close" type="button" aria-label="Close">Skip for now</button>
      </div>
      <div class="ob-stage"></div>`;
    document.body.appendChild(this.root);
    query<HTMLButtonElement>(this.root, '.ob-close')?.addEventListener('click', () => this.close({ dismissed: true }));
    this.root.querySelectorAll<HTMLButtonElement>('.ob-pip').forEach((pip) => {
      pip.addEventListener('click', () => {
        const target = pip.dataset.step;
        if (target && target !== this.step) void this._goTo(target);
      });
    });
    document.addEventListener('keydown', this.keys);
    requestAnimationFrame(() => this.root?.classList.add('in'));
    this._render(doc.current, { first: true });
  }

  close({ dismissed = false }: { dismissed?: boolean } = {}): void {
    if (!this.root) return;
    if (dismissed) {
      try { localStorage.setItem(DISMISS_KEY, '1'); } catch { /* optional */ }
    }
    this._stopPoll();
    document.removeEventListener('keydown', this.keys);
    const root = this.root;
    this.root = null;
    this.card = null;
    root.classList.remove('in');
    root.classList.add('out');
    setTimeout(() => root.remove(), REDUCED ? 0 : 240);
    this.onClose();
  }

  private _onKey(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault();
      this.close({ dismissed: true });
      return;
    }
    if (event.key !== 'Enter' || !this.root) return;
    const tag = (event.target as HTMLElement | null)?.tagName;
    if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'SELECT') return;
    const button = query<HTMLButtonElement>(this.root, '.ob-primary:not([disabled])');
    if (!button) return;
    event.preventDefault();
    button.click();
  }

  private _pips(stepId: SetupStep['id']): void {
    const steps = this.doc?.steps ?? [];
    const index = steps.findIndex((step) => step.id === stepId);
    this.root?.querySelectorAll('.ob-pip').forEach((el, i) => {
      el.classList.toggle('on', i === index);
      el.classList.toggle('past', i < index);
    });
  }

  private _render(step: SetupStep, { first = false }: { first?: boolean } = {}): void {
    if (!this.root) return;
    this.step = step.id;
    this._pips(step.id);
    this.root.dataset.step = step.id;
    const stage = query<HTMLElement>(this.root, '.ob-stage');
    if (!stage) return;
    const old = query<HTMLDivElement>(stage, '.ob-card');
    const card = document.createElement('div');
    card.className = 'ob-card';
    card.innerHTML = this._cardHtml(step);
    if (old && !first && !REDUCED) {
      old.classList.add('leave');
      setTimeout(() => old.remove(), 180);
    } else if (old) {
      old.remove();
    }
    stage.appendChild(card);
    requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add('enter')));
    this.card = card;
    this._wire(step);
    this.rowSig = rowSignature(this.doc?.permissions ?? []);
    this.modelSig = this._modelSignature();
    this._startPoll(step);
  }

  private _modelSignature(): string {
    const m = this.doc?.model;
    if (!m) return '';
    return `${m.ready}:${m.state}:${m.job?.state ?? ''}:${Math.round(m.job?.percent ?? 0)}`;
  }

  private _cardHtml(step: SetupStep): string {
    const stepIndex = (this.doc?.steps ?? []).findIndex((s) => s.id === step.id);
    const showBack = stepIndex > 0;
    const rows = this.doc?.permissions ?? [];
    const restart = step.kind === 'permissions' && rows.some((row) => row.needs_restart);

    let bodyHtml = '';
    if (step.kind === 'intro') {
      bodyHtml = `
        ${INTRO_VISUAL}
        <h1 class="ob-title">${esc(step.title)}</h1>
        <p class="ob-sub">${esc(step.body)}</p>
        <div class="ob-pills">
          <div class="ob-pill"><strong>100% Hands-Free</strong><span>No push-to-talk key needed</span></div>
          <div class="ob-pill"><strong>Natural Language AI</strong><span>Speak naturally, no rigid commands</span></div>
          <div class="ob-pill"><strong>Private &amp; Local</strong><span>Mic &amp; camera stay on your device</span></div>
        </div>`;
    } else if (step.kind === 'mode') {
      const selected = activeMode(this.doc);
      bodyHtml = `
        <h1 class="ob-title">${esc(step.title)}</h1>
        <p class="ob-sub">${esc(step.body)}</p>
        <div class="ob-modes" role="radiogroup" aria-label="Control mode">
          ${CONTROL_MODES.map(
            (m) => `
            <button class="ob-mode-card${m.id === selected ? ' selected' : ''}" type="button" role="radio" aria-checked="${m.id === selected}" data-ob-mode="${esc(m.id)}">
              <div class="ob-mode-head">
                <strong>${esc(m.title)}</strong>
                <span class="ob-badge">${esc(m.badge)}</span>
              </div>
              <p>${esc(m.body)}</p>
            </button>`,
          ).join('')}
        </div>`;
    } else if (step.kind === 'permissions') {
      bodyHtml = `
        <h1 class="ob-title">${esc(step.title)}</h1>
        <p class="ob-sub">${esc(step.body)}</p>
        ${this._rowsHtml(rows)}
        ${restart ? '<button class="ob-btn ob-primary ob-restart" type="button" data-ob-restart>Restart Keyless to apply</button>' : ''}`;
    } else if (step.kind === 'ai') {
      bodyHtml = `
        <h1 class="ob-title">${esc(step.title)}</h1>
        <p class="ob-sub">${esc(step.body)}</p>
        ${this._aiStepHtml()}`;
    } else {
      const modeInfo = CONTROL_MODES.find((m) => m.id === activeMode(this.doc)) ?? CONTROL_MODES[0];
      bodyHtml = `
        ${BURST}
        <h1 class="ob-title">${esc(step.title)}</h1>
        <p class="ob-sub">${esc(step.body)}</p>
        <div class="ob-summary">
          <div class="ob-summary-row"><span>Mode</span><strong>${esc(modeInfo.title)}</strong></div>
          <div class="ob-summary-row"><span>Speech model</span><strong>${this.doc?.model?.ready ? 'Ready offline' : 'Download anytime in Settings'}</strong></div>
          <div class="ob-summary-row"><span>AI provider</span><strong>${esc(this._activeProviderName())}</strong></div>
        </div>`;
    }

    return `
      ${bodyHtml}
      ${this.info ? `<p class="ob-info" role="status">${esc(this.info)}</p>` : ''}
      ${this.error ? `<p class="ob-note" role="alert">${esc(this.error)}</p>` : ''}
      <div class="ob-actions">
        ${showBack ? '<button class="ob-btn ob-ghost" type="button" data-ob-back>Back</button>' : ''}
        <button class="ob-btn ob-primary" type="button" data-ob-advance>${esc(step.primary)}</button>
      </div>`;
  }

  private _activeProviderName(): string {
    if (!this.llm) return 'Auto';
    const found = this.llm.providers.find((p) => p.id === this.llm?.active_id);
    return found ? found.name : this.llm.active_id || 'Auto';
  }

  private _rowsHtml(rows: PermissionStep[]): string {
    if (!rows.length) {
      return '<div class="ob-empty-ok">All required system permissions are ready.</div>';
    }
    return `<div class="ob-rows">${rows
      .map((row) => {
        const granted = row.state === 'granted';
        const action = granted
          ? `<span class="ob-row-state is-ok">${row.needs_restart ? 'Allowed (restart)' : 'Granted'}</span>`
          : `<button class="ob-row-action is-primary" type="button" data-ob-allow="${esc(row.id)}">${row.state === 'denied' ? 'Open Settings' : 'Allow'}</button>`;
        return `<div class="ob-row${granted ? ' is-granted' : ''}">
          <span class="ob-dot" aria-hidden="true"></span>
          <span class="ob-row-text"><strong>${esc(row.title || row.id)}</strong><small>${esc(row.detail || '')}</small></span>
          ${action}</div>`;
      })
      .join('')}</div>`;
  }

  private _aiStepHtml(): string {
    const model = this.doc?.model;
    const job = model?.job;
    const busy = Boolean(job && (job.state === 'downloading' || job.state === 'verifying'));
    const pct = Math.max(0, Math.min(100, Math.round(job?.percent ?? 0)));
    const modelAction = model?.ready
      ? '<span class="ob-row-state is-ok">Ready offline</span>'
      : busy
        ? `<span class="ob-row-state">${job?.state === 'verifying' ? 'Verifying...' : `${pct}%`}</span>`
        : '<button class="ob-row-action is-primary" type="button" data-ob-dl-model>Download</button>';

    const providers = this.llm?.providers ?? [];
    const activeId = this.llm?.active_id ?? '';
    const llmHtml = providers.length
      ? `<div class="ob-llm-grid">${providers
          .slice(0, 6)
          .map(
            (p) => `
          <button class="ob-llm-chip${p.id === activeId ? ' selected' : ''}" type="button" data-ob-llm="${esc(p.id)}">
            <span>${esc(p.name)}</span>
            <small>${p.ready ? 'Ready' : 'Configure'}</small>
          </button>`,
          )
          .join('')}</div>`
      : '<p class="ob-row-sub">Configure an AI provider anytime in Settings → AI.</p>';

    return `
      <div class="ob-rows">
        <div class="ob-row${model?.ready ? ' is-granted' : ''}" data-ob-model-row>
          <span class="ob-dot" aria-hidden="true"></span>
          <span class="ob-row-text">
            <strong>Offline Speech Model</strong>
            <small>${esc(model?.display_name || model?.name || 'Parakeet offline speech recognition')}</small>
          </span>
          <span data-ob-model-action>${modelAction}</span>
        </div>
        <div class="ob-progress" data-ob-progress-wrap ${busy ? '' : 'hidden'}><span data-ob-progress-bar style="width:${pct}%"></span></div>
      </div>
      <div class="ob-section-label">Natural-language AI provider</div>
      ${llmHtml}`;
  }

  private _wire(step: SetupStep): void {
    if (!this.card) return;
    query<HTMLButtonElement>(this.card, '[data-ob-back]')?.addEventListener('click', () => {
      void this._stepAction('back');
    });
    query<HTMLButtonElement>(this.card, '[data-ob-advance]')?.addEventListener('click', () => {
      if (step.kind === 'done') {
        void this._finishAndStart();
      } else {
        void this._stepAction('advance');
      }
    });
    this.card.querySelectorAll<HTMLButtonElement>('[data-ob-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const chosen = CONTROL_MODES.find((m) => m.id === btn.dataset.obMode);
        if (chosen) void this._selectMode(chosen);
      });
    });
    this.card.querySelectorAll<HTMLButtonElement>('[data-ob-allow]').forEach((btn) => {
      btn.addEventListener('click', () => { void this._allow(btn); });
    });
    query<HTMLButtonElement>(this.card, '[data-ob-restart]')?.addEventListener('click', (ev) => {
      const btn = ev.currentTarget;
      if (btn instanceof HTMLButtonElement) void this._restart(btn);
    });
    query<HTMLButtonElement>(this.card, '[data-ob-dl-model]')?.addEventListener('click', () => {
      void this._downloadModel();
    });
    this.card.querySelectorAll<HTMLButtonElement>('[data-ob-llm]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.dataset.obLlm;
        if (id) void this._selectLlm(id);
      });
    });
  }

  private async _selectMode(mode: ModeOption): Promise<void> {
    this.error = '';
    this.info = '';
    try {
      await api('/v1/ui/action', { method: 'POST', body: { action: 'set_config', arg: mode.patch } });
      if (this.doc) {
        this.doc = { ...this.doc, config: { ...mode.patch } };
        this._render(this.doc.current, { first: true });
      }
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      if (this.doc) this._render(this.doc.current, { first: true });
    }
  }

  private async _selectLlm(id: string): Promise<void> {
    this.error = '';
    try {
      this.llm = await api<LlmProviders>('/v1/llm/select', { method: 'POST', body: { id } });
      if (this.doc) this._render(this.doc.current, { first: true });
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      if (this.doc) this._render(this.doc.current, { first: true });
    }
  }

  private _patchModelProgress(doc: SetupDocument): void {
    if (!this.card) return;
    const model = doc.model;
    const job = model?.job;
    const busy = Boolean(job && (job.state === 'downloading' || job.state === 'verifying'));
    const pct = Math.max(0, Math.min(100, Math.round(job?.percent ?? 0)));
    const row = query<HTMLElement>(this.card, '[data-ob-model-row]');
    const actionWrap = query<HTMLElement>(this.card, '[data-ob-model-action]');
    const progWrap = query<HTMLElement>(this.card, '[data-ob-progress-wrap]');
    const progBar = query<HTMLElement>(this.card, '[data-ob-progress-bar]');
    if (row) row.classList.toggle('is-granted', Boolean(model?.ready));
    if (progWrap) progWrap.hidden = !busy;
    if (progBar) progBar.style.width = `${pct}%`;
    if (actionWrap) {
      if (model?.ready) {
        actionWrap.innerHTML = '<span class="ob-row-state is-ok">Ready offline</span>';
      } else if (busy) {
        actionWrap.innerHTML = `<span class="ob-row-state">${job?.state === 'verifying' ? 'Verifying...' : `${pct}%`}</span>`;
      } else {
        actionWrap.innerHTML = '<button class="ob-row-action is-primary" type="button" data-ob-dl-model>Download</button>';
        query<HTMLButtonElement>(actionWrap, '[data-ob-dl-model]')?.addEventListener('click', () => {
          void this._downloadModel();
        });
      }
    }
  }

  private async _downloadModel(): Promise<void> {
    this.error = '';
    try {
      await api('/v1/ui/action', { method: 'POST', body: { action: 'models_download' } });
      await this._refresh(false);
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      if (this.doc) this._render(this.doc.current, { first: true });
    }
  }

  private async _allow(button: HTMLButtonElement): Promise<void> {
    if (!this.card) return;
    this.error = '';
    this.info = '';
    const pid = button.dataset.obAllow ?? '';
    this.card.querySelectorAll<HTMLButtonElement>('[data-ob-allow]').forEach((other) => { other.disabled = true; });
    try {
      if (this.doc?.host === 'linux' && pid === 'input_injection') {
        const res = await api<InputPermissionResult>('/v1/permissions/input', { method: 'POST', body: {} });
        if (!res.ok) this.error = res.message || res.manual_command || 'Could not grant input access.';
        else this.info = res.message || 'Input access granted.';
      } else {
        await api<PermissionRequestResult>('/v1/permissions/setup/request', {
          method: 'POST',
          body: { id: pid },
        });
      }
    } catch (error) {
      this.error = error instanceof Error ? error.message : String(error);
    }
    await this._refresh(true);
  }

  private async _stepAction(action: 'advance' | 'back'): Promise<void> {
    this.error = '';
    this.info = '';
    const doc = await api<SetupDocument>('/v1/setup', { method: 'POST', body: { action } }).catch(() => null);
    if (!doc) {
      this.error = 'Keyless did not respond. Try again.';
      if (this.doc) this._render(this.doc.current, { first: true });
      return;
    }
    this.doc = doc;
    if (doc.current.kind === 'ai' && !this.llm) {
      this.llm = await api<LlmProviders>('/v1/llm/providers').catch(() => null);
    }
    this._render(doc.current);
  }

  private async _goTo(step: string): Promise<void> {
    this.error = '';
    this.info = '';
    const doc = await api<SetupDocument>('/v1/setup', { method: 'POST', body: { action: 'go_to', step } }).catch(() => null);
    if (!doc) return;
    this.doc = doc;
    this._render(doc.current);
  }

  private async _finishAndStart(): Promise<void> {
    try { localStorage.setItem(DISMISS_KEY, '1'); } catch { /* optional */ }
    await api('/v1/setup', { method: 'POST', body: { action: 'complete' } }).catch(() => {});
    if (activeMode(this.doc) === 'silent') {
      await api('/v1/gaze/start', { method: 'POST', body: {} }).catch(() => {});
    }
    await api('/v1/ui/action', { method: 'POST', body: { action: 'start' } }).catch(() => {});
    this.close();
  }

  private _startPoll(step: SetupStep): void {
    this._stopPoll();
    if (step.kind === 'permissions' || step.kind === 'ai') {
      this.poll = window.setInterval(() => { void this._refresh(); }, POLL_MS);
    }
  }

  private _stopPoll(): void {
    if (this.poll !== null) {
      window.clearInterval(this.poll);
      this.poll = null;
    }
  }

  private async _refresh(force = false): Promise<void> {
    if (!this.root) return;
    const doc = await api<SetupDocument>('/v1/setup').catch(() => null);
    if (!doc || !this.root) return;
    this.doc = doc;
    if (doc.current.id !== this.step) {
      this._render(doc.current);
      return;
    }
    const nextRowSig = rowSignature(doc.permissions ?? []);
    const nextModelSig = this._modelSignature();
    if (doc.current.kind === 'ai' && !force && nextModelSig !== this.modelSig && this.card) {
      this.modelSig = nextModelSig;
      this._patchModelProgress(doc);
      return;
    }
    if (force || nextRowSig !== this.rowSig || nextModelSig !== this.modelSig) {
      this._render(doc.current, { first: true });
    }
  }

  private async _restart(button: HTMLButtonElement): Promise<void> {
    button.disabled = true;
    button.textContent = 'Restarting...';
    try { await api('/v1/app/restart', { method: 'POST', body: {} }); } catch { /* expected */ }
    for (let attempt = 0; attempt < 40; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      try {
        await api('/v1/status');
        await api('/v1/start', { method: 'POST', body: {} }).catch(() => {});
        location.reload();
        return;
      } catch {
        // Still restarting.
      }
    }
    button.disabled = false;
    button.textContent = 'Restart Keyless to apply';
  }
}
