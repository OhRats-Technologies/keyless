// Keyless onboarding: every screen is the server's step table rendered as-is.
// The only presentation choices here are keyed by StepSpec.kind.
import type { ApiOptions, PermissionRequestResult, PermissionStep, SetupDocument, SetupStep } from './types.js';

const DISMISS_KEY = 'keyless.onboard.dismissed';
const POLL_MS = 2000;
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function esc(value: unknown): string {
  return String(value).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c] ?? c));
}

function errorText(payload: unknown, status: number): string {
  if (typeof payload === 'object' && payload !== null && 'error' in payload) {
    const error = (payload as {error?: unknown}).error;
    if (typeof error === 'string' && error) return error;
  }
  return `HTTP ${status}`;
}

async function api<T>(path: string, opts: ApiOptions = {}): Promise<T> {
  const res = await fetch(path, {
    method: opts.method ?? 'GET',
    headers: opts.body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: opts.body === undefined
      ? undefined
      : typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body),
  });
  const data: unknown = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(errorText(data, res.status));
  return data as T;
}

function query<T extends Element>(root: ParentNode, selector: string): T | null {
  return root.querySelector<T>(selector);
}

function unresolved(rows: PermissionStep[] | undefined): PermissionStep[] {
  return (rows ?? []).filter((row) => row.state !== 'granted' || row.needs_restart);
}

function rowSignature(rows: PermissionStep[]): string {
  return rows.map((row) => `${row.id}:${row.state}:${row.needs_restart}`).join('|');
}

const BURST = `<div class="ob-hero"><div class="ob-burst">
  <svg viewBox="0 0 120 120" aria-hidden="true">
    <circle class="disc" cx="60" cy="60" r="44"></circle>
    <path class="tick" d="M41 61 l13 13 l26 -28" pathLength="1"></path>
  </svg>
</div></div>`;

const VISUALS: Record<SetupStep['kind'], () => string> = {
  intro: () => '<div class="ob-hero"><span class="ob-led" aria-hidden="true"></span></div>',
  permissions: () => '',
  done: () => BURST,
};

export class Onboarding {
  private onClose: () => void;
  private root: HTMLDivElement | null = null;
  private card: HTMLDivElement | null = null;
  private doc: SetupDocument | null = null;
  private step: SetupStep['id'] | '' = '';
  private poll: number | null = null;
  private error = '';
  private keys = (event: KeyboardEvent): void => this._onKey(event);
  private hadUnresolved = false;
  private rowSig = '';

  constructor({ onClose }: { onClose?: () => void } = {}) {
    this.onClose = onClose ?? (() => {});
  }

  static async shouldAutoOpen(): Promise<boolean> {
    try {
      if (localStorage.getItem(DISMISS_KEY) === '1') return false;
    } catch {
      // Storage is optional; opening setup is still safe.
    }
    const doc = await api<SetupDocument>('/v1/setup').catch(() => null);
    return Boolean(doc && doc.auto_open);
  }

  async open(): Promise<void> {
    if (this.root) return;
    const doc = await api<SetupDocument>('/v1/setup').catch(() => null);
    if (!doc) return;
    this.doc = doc;
    this.error = '';
    this.root = document.createElement('div');
    this.root.className = 'ob';
    this.root.setAttribute('role', 'dialog');
    this.root.setAttribute('aria-modal', 'true');
    this.root.setAttribute('aria-label', 'Set up Keyless');
    this.root.innerHTML = `
      <div class="ob-top">
        <div class="ob-pips" aria-hidden="true">${doc.steps.map((step) => `<i data-step="${esc(step.id)}"></i>`).join('')}</div>
        <button class="ob-close" type="button" aria-label="Close">Not now</button>
      </div>
      <div class="ob-stage"></div>`;
    document.body.appendChild(this.root);
    query<HTMLButtonElement>(this.root, '.ob-close')?.addEventListener('click', () => this.close({ dismissed: true }));
    document.addEventListener('keydown', this.keys);
    requestAnimationFrame(() => this.root?.classList.add('in'));
    this._render(doc.current, { first: true });
  }

  close({ dismissed = false }: { dismissed?: boolean } = {}): void {
    if (!this.root) return;
    if (dismissed) {
      try { localStorage.setItem(DISMISS_KEY, '1'); } catch {
        // Storage is optional.
      }
    }
    this._stopPoll();
    document.removeEventListener('keydown', this.keys);
    const root = this.root;
    this.root = null;
    this.card = null;
    root.classList.remove('in');
    root.classList.add('out');
    setTimeout(() => root.remove(), REDUCED ? 0 : 260);
    this.onClose();
  }

  private _onKey(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault();
      this.close({ dismissed: true });
      return;
    }
    if (event.key !== 'Enter' || !this.root) return;
    const button = query<HTMLButtonElement>(
      this.root,
      '.ob-primary:not([disabled]), .ob-row-action.is-primary:not([disabled])',
    );
    if (!button) return;
    event.preventDefault();
    button.click();
  }

  private _pips(stepId: SetupStep['id']): void {
    const steps = this.doc?.steps ?? [];
    const index = steps.findIndex((step) => step.id === stepId);
    this.root?.querySelectorAll('.ob-pips i').forEach((el, i) => {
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
      setTimeout(() => old.remove(), 200);
    } else if (old) {
      old.remove();
    }
    stage.appendChild(card);
    requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add('enter')));
    this.card = card;
    this._wire(step);
    if (step.kind === 'permissions') {
      const rows = unresolved(this.doc?.permissions);
      this.hadUnresolved = rows.length > 0;
      this.rowSig = rowSignature(rows);
    }
    this._startPoll(step);
  }

  private _cardHtml(step: SetupStep): string {
    const visual = VISUALS[step.kind]();
    const rows = step.kind === 'permissions' ? unresolved(this.doc?.permissions) : [];
    const restart = rows.some((row) => row.needs_restart);
    const rowActions = rows.filter((row) => row.state !== 'granted');
    const stepAccent = step.kind !== 'permissions' || (!restart && rowActions.length === 0);
    return `
      ${visual}
      <h1 class="ob-title">${esc(step.title)}</h1>
      <p class="ob-sub">${esc(step.body)}</p>
      ${step.kind === 'permissions' ? this._rowsHtml(rows) : ''}
      ${this.error ? `<p class="ob-note" role="alert">${esc(this.error)}</p>` : ''}
      ${restart ? '<button class="ob-btn ob-primary ob-restart" type="button" data-ob-restart>Restart Keyless to apply</button>' : ''}
      <div class="ob-actions">
        <button class="ob-btn ${stepAccent ? 'ob-primary' : 'ob-ghost'}" type="button" data-ob-advance>${esc(step.primary)}</button>
      </div>`;
  }

  private _rowsHtml(rows: PermissionStep[]): string {
    if (!rows.length) return '';
    const restart = rows.some((row) => row.needs_restart);
    const firstAction = rows.find((row) => row.state !== 'granted');
    return `<div class="ob-rows">${rows.map((row) => {
      const granted = row.state === 'granted';
      const accent = !restart && !granted && row === firstAction;
      const action = granted
        ? `<span class="ob-row-state">${row.needs_restart ? 'Allowed, needs restart' : 'Allowed'}</span>`
        : `<button class="ob-row-action${accent ? ' is-primary' : ''}" type="button" data-ob-allow="${esc(row.id)}">${row.state === 'denied' ? 'Open Settings' : 'Allow'}</button>`;
      return `<div class="ob-row${granted ? ' is-granted' : ''}">
        <span class="ob-dot" aria-hidden="true"></span>
        <span class="ob-row-text"><strong>${esc(row.title || row.id)}</strong><small>${esc(row.detail || '')}</small></span>
        ${action}</div>`;
    }).join('')}</div>`;
  }

  private _wire(step: SetupStep): void {
    if (!this.card) return;
    query<HTMLButtonElement>(this.card, '[data-ob-advance]')?.addEventListener('click', () => {
      if (step.kind === 'done') {
        try { localStorage.setItem(DISMISS_KEY, '1'); } catch {
          // Storage is optional.
        }
        this.close();
      } else {
        void this._advance();
      }
    });
    this.card.querySelectorAll<HTMLButtonElement>('[data-ob-allow]').forEach((button) => {
      button.addEventListener('click', () => { void this._allow(button); });
    });
    const restart = query<HTMLButtonElement>(this.card, '[data-ob-restart]');
    if (restart) restart.addEventListener('click', () => { void this._restart(restart); });
  }

  private async _allow(button: HTMLButtonElement): Promise<void> {
    if (!this.card) return;
    this.error = '';
    this.card.querySelectorAll<HTMLButtonElement>('[data-ob-allow]').forEach((other) => { other.disabled = true; });
    try {
      await api<PermissionRequestResult>('/v1/permissions/setup/request', {
        method: 'POST',
        body: { id: button.dataset.obAllow ?? '' },
      });
    } catch (error) {
      this.error = error instanceof Error ? error.message : String(error);
    }
    await this._refresh(true);
  }

  private async _advance(): Promise<void> {
    this.error = '';
    const doc = await api<SetupDocument>('/v1/setup', { method: 'POST', body: { action: 'advance' } }).catch(() => null);
    if (!doc) {
      if (this.root && this.doc) {
        this.error = 'Keyless did not respond. Try again.';
        this._render(this.doc.current);
      }
      return;
    }
    this.doc = doc;
    this._render(doc.current);
  }

  private _startPoll(step: SetupStep): void {
    this._stopPoll();
    if (step.kind === 'permissions') this.poll = window.setInterval(() => { void this._refresh(); }, POLL_MS);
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
    if (doc.current.kind !== 'permissions') return;
    const rows = unresolved(doc.permissions);
    if (this.hadUnresolved && rows.length === 0) {
      this.hadUnresolved = false;
      await this._advance();
      return;
    }
    if (force || rowSignature(rows) !== this.rowSig) this._render(doc.current);
  }

  private async _restart(button: HTMLButtonElement): Promise<void> {
    button.disabled = true;
    button.textContent = 'Restarting...';
    try { await api('/v1/app/restart', { method: 'POST', body: {} }); } catch {
      // The connection drops while the daemon re-execs.
    }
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
