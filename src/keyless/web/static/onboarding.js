// Keyless onboarding: every screen is the server's step table rendered as-is.
// The only presentation choices here are keyed by StepSpec.kind.

const DISMISS_KEY = 'keyless.onboard.dismissed';
const POLL_MS = 2000;
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function esc(value) {
  return String(value).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'Content-Type': 'application/json' } : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function unresolved(rows) {
  return (rows || []).filter((row) => row.state !== 'granted' || row.needs_restart);
}

function rowSignature(rows) {
  return rows.map((row) => `${row.id}:${row.state}:${row.needs_restart}`).join('|');
}

const BURST = `<div class="ob-hero"><div class="ob-burst">
  <svg viewBox="0 0 120 120" aria-hidden="true">
    <circle class="disc" cx="60" cy="60" r="44"></circle>
    <path class="tick" d="M41 61 l13 13 l26 -28" pathLength="1"></path>
  </svg>
  ${Array.from({ length: 12 }, (_, i) => `<i style="--a:${i * 30}deg"></i>`).join('')}
</div></div>`;

const VISUALS = {
  intro: () => '<div class="ob-hero"><span class="ob-led" aria-hidden="true"></span></div>',
  permissions: () => '',
  done: () => BURST,
};

export class Onboarding {
  constructor({ onClose } = {}) {
    this.onClose = onClose || (() => {});
    this.root = null;
    this.card = null;
    this.doc = null;
    this.step = '';
    this._poll = null;
    this._error = '';
    this._keys = (event) => this._onKey(event);
  }

  static async shouldAutoOpen() {
    try {
      if (localStorage.getItem(DISMISS_KEY) === '1') return false;
    } catch {}
    const doc = await api('/v1/setup').catch(() => null);
    return !!(doc && doc.auto_open);
  }

  async open() {
    if (this.root) return;
    const doc = await api('/v1/setup').catch(() => null);
    if (!doc || !doc.current) return;
    this.doc = doc;
    this._error = '';
    this.root = document.createElement('div');
    this.root.className = 'ob';
    this.root.setAttribute('role', 'dialog');
    this.root.setAttribute('aria-modal', 'true');
    this.root.setAttribute('aria-label', 'Set up Keyless');
    this.root.innerHTML = `
      <div class="ob-glow"></div>
      <div class="ob-top">
        <div class="ob-pips" aria-hidden="true">${(doc.steps || []).map((step) => `<i data-step="${esc(step.id)}"></i>`).join('')}</div>
        <button class="ob-close" type="button" aria-label="Close">Not now</button>
      </div>
      <div class="ob-stage"></div>`;
    document.body.appendChild(this.root);
    this.root.querySelector('.ob-close').addEventListener('click', () => this.close({ dismissed: true }));
    document.addEventListener('keydown', this._keys);
    requestAnimationFrame(() => this.root.classList.add('in'));
    this._render(doc.current, { first: true });
  }

  close({ dismissed = false } = {}) {
    if (!this.root) return;
    if (dismissed) {
      try { localStorage.setItem(DISMISS_KEY, '1'); } catch {}
    }
    this._stopPoll();
    document.removeEventListener('keydown', this._keys);
    const root = this.root;
    this.root = null;
    this.card = null;
    root.classList.remove('in');
    root.classList.add('out');
    setTimeout(() => root.remove(), REDUCED ? 0 : 260);
    this.onClose();
  }

  _onKey(event) {
    if (event.key === 'Escape') {
      event.preventDefault();
      this.close({ dismissed: true });
      return;
    }
    if (event.key !== 'Enter') return;
    const button = this.root && this.root.querySelector(
      '.ob-primary:not([disabled]), .ob-row-action.is-primary:not([disabled])',
    );
    if (!button) return;
    event.preventDefault();
    button.click();
  }

  _pips(stepId) {
    const steps = (this.doc && this.doc.steps) || [];
    const index = steps.findIndex((step) => step.id === stepId);
    this.root.querySelectorAll('.ob-pips i').forEach((el, i) => {
      el.classList.toggle('on', i === index);
      el.classList.toggle('past', i < index);
    });
  }

  _render(step, { first = false } = {}) {
    if (!this.root) return;
    this.step = step.id;
    this._pips(step.id);
    this.root.dataset.step = step.id;
    const stage = this.root.querySelector('.ob-stage');
    const old = stage.querySelector('.ob-card');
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
      const rows = unresolved(this.doc.permissions);
      this.hadUnresolved = rows.length > 0;
      this._rowSig = rowSignature(rows);
    }
    this._startPoll(step);
  }

  _cardHtml(step) {
    const visual = (VISUALS[step.kind] || VISUALS.intro)(step, this.doc);
    const rows = step.kind === 'permissions' ? unresolved(this.doc.permissions) : [];
    const restart = rows.some((row) => row.needs_restart);
    const rowActions = rows.filter((row) => row.state !== 'granted');
    const stepAccent = step.kind !== 'permissions' || (!restart && rowActions.length === 0);
    return `
      ${visual}
      <h1 class="ob-title">${esc(step.title)}</h1>
      <p class="ob-sub">${esc(step.body)}</p>
      ${step.kind === 'permissions' ? this._rowsHtml(rows) : ''}
      ${this._error ? `<p class="ob-note" role="alert">${esc(this._error)}</p>` : ''}
      ${restart ? '<button class="ob-btn ob-primary ob-restart" type="button" data-ob-restart>Restart Keyless to apply</button>' : ''}
      <div class="ob-actions">
        <button class="ob-btn ${stepAccent ? 'ob-primary' : 'ob-ghost'}" type="button" data-ob-advance>${esc(step.primary)}</button>
      </div>`;
  }

  _rowsHtml(rows) {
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

  _wire(step) {
    const advance = this.card.querySelector('[data-ob-advance]');
    if (advance) {
      advance.addEventListener('click', () => {
        if (step.kind === 'done') {
          try { localStorage.setItem(DISMISS_KEY, '1'); } catch {}
          this.close();
        } else {
          this._advance();
        }
      });
    }
    this.card.querySelectorAll('[data-ob-allow]').forEach((button) => {
      button.addEventListener('click', () => this._allow(button));
    });
    const restart = this.card.querySelector('[data-ob-restart]');
    if (restart) restart.addEventListener('click', () => this._restart(restart));
  }

  async _allow(button) {
    this._error = '';
    this.card.querySelectorAll('[data-ob-allow]').forEach((other) => { other.disabled = true; });
    try {
      await api('/v1/permissions/setup/request', {
        method: 'POST',
        body: { id: button.dataset.obAllow },
      });
    } catch (err) {
      this._error = String(err.message || err);
    }
    await this._refresh(true);
  }

  async _advance() {
    this._error = '';
    const doc = await api('/v1/setup', { method: 'POST', body: { action: 'advance' } }).catch(() => null);
    if (!doc || !this.root) {
      if (this.root) {
        this._error = 'Keyless did not respond. Try again.';
        this._render(this.doc.current);
      }
      return;
    }
    this.doc = doc;
    this._render(doc.current);
  }

  _startPoll(step) {
    this._stopPoll();
    if (step.kind === 'permissions') this._poll = setInterval(() => this._refresh(), POLL_MS);
  }

  _stopPoll() {
    if (this._poll) { clearInterval(this._poll); this._poll = null; }
  }

  async _refresh(force = false) {
    if (!this.root) return;
    const doc = await api('/v1/setup').catch(() => null);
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
    if (force || rowSignature(rows) !== this._rowSig) this._render(doc.current);
  }

  async _restart(button) {
    button.disabled = true;
    button.textContent = 'Restarting...';
    try { await api('/v1/app/restart', { method: 'POST', body: {} }); } catch {}
    for (let attempt = 0; attempt < 40; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      try {
        await api('/v1/status');
        await api('/v1/start', { method: 'POST', body: {} }).catch(() => {});
        location.reload();
        return;
      } catch {}
    }
    button.disabled = false;
    button.textContent = 'Restart Keyless to apply';
  }
}
