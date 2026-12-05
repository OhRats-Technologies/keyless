// Observe/act handlers for the agent surface. Every result carries a typed
// outcome and the observable effect, so the agent never has to guess.

import { executeDomAction } from './actions.js';
import {
  collectRoots,
  extractLabels,
  getRegisteredElement,
  isEditableElement,
  isVisible,
  refFor,
  walkElements,
} from './dom.js';
import type { Outcome } from './protocol.js';

export interface Reply {
  ok: boolean;
  data: Record<string, unknown>;
  error?: string;
}

interface Effect {
  url: string;
  scroll_y: number;
  focused_ref: number | null;
}

function effect(): Effect {
  const active = document.activeElement;
  return {
    url: location.href,
    scroll_y: Math.round(window.scrollY),
    focused_ref: active && active !== document.body ? refFor(active) : null,
  };
}

function done(outcome: Outcome, extra: Record<string, unknown> = {}): Reply {
  const good = outcome === 'ok' || outcome === 'unchanged';
  return {
    ok: good,
    data: { outcome, effect: effect(), ...extra },
    error: good ? undefined : outcome,
  };
}

function resolve(ref: number): Element | null {
  return getRegisteredElement(ref);
}

function inView(rect: DOMRect): boolean {
  return rect.bottom > 0 && rect.top < window.innerHeight && rect.right > 0 && rect.left < window.innerWidth;
}

function checkedState(el: Element): boolean | null {
  if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) return el.checked;
  const aria = el.getAttribute('aria-checked');
  return aria === null ? null : aria === 'true';
}

function describe(el: Element): Record<string, unknown> {
  const rect = el.getBoundingClientRect();
  const labels = extractLabels(el);
  const editable = isEditableElement(el);
  const item: Record<string, unknown> = {
    ref: refFor(el),
    tag: el.tagName.toLowerCase(),
    role: (el.getAttribute('role') || el.tagName).toLowerCase(),
    name: labels.primary,
    editable,
    in_view: inView(rect),
    x: Math.round(rect.left),
    y: Math.round(rect.top),
    w: Math.round(rect.width),
    h: Math.round(rect.height),
  };
  const checked = checkedState(el);
  if (checked !== null) item.checked = checked;
  if (editable && el instanceof HTMLInputElement && el.type !== 'password') item.value = el.value.slice(0, 80);
  if (el instanceof HTMLTextAreaElement) item.value = el.value.slice(0, 80);
  return item;
}

export function snapshot(maxItems: number): Reply {
  const elements: Element[] = [];
  const seen = new Set<Element>();
  for (const root of collectRoots()) walkElements(root, elements, seen, 900);

  const items: Record<string, unknown>[] = [];
  for (const el of elements) {
    if (items.length >= maxItems) break;
    if (!isVisible(el)) continue;
    const labels = extractLabels(el);
    if (!labels.primary && !isEditableElement(el)) continue;
    items.push(describe(el));
  }

  const headings = Array.from(document.querySelectorAll('h1,h2,h3,[role="heading"]'))
    .slice(0, 40)
    .map((h) => ({ ...describe(h), name: (h.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100) }))
    .filter((h) => h.name);

  const doc = document.scrollingElement ?? document.documentElement;
  return done('ok', {
    url: location.href,
    title: document.title,
    scroll: { y: Math.round(window.scrollY), max: Math.max(0, doc.scrollHeight - window.innerHeight), vh: window.innerHeight },
    items,
    headings,
    text_excerpt: (document.body?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 1500),
  });
}

export function readText(ref: number | undefined): Reply {
  if (ref === undefined) {
    return done('ok', { text: (document.body?.innerText || '').slice(0, 8000) });
  }
  const el = resolve(ref);
  if (!el) return done('stale_ref');
  return done('ok', { text: ((el as HTMLElement).innerText ?? el.textContent ?? '').slice(0, 8000) });
}

export function find(query: string): Reply {
  const needle = query.trim().toLowerCase();
  if (!needle) return done('not_found', { matches: [] });
  const matches: Record<string, unknown>[] = [];
  const seen = new Set<Element>();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node && matches.length < 8; node = walker.nextNode()) {
    if (!(node.nodeValue || '').toLowerCase().includes(needle)) continue;
    const el = node.parentElement;
    if (!el || seen.has(el)) continue;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    seen.add(el);
    matches.push(describe(el));
  }
  return matches.length ? done('ok', { matches }) : done('not_found', { matches });
}

export function scrollTo(ref: number): Reply {
  const el = resolve(ref);
  if (!el) return done('stale_ref');
  const before = window.scrollY;
  const rect = el.getBoundingClientRect();
  const centered = rect.top >= 0 && rect.bottom <= window.innerHeight;
  el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' as ScrollBehavior });
  return done(centered && Math.abs(window.scrollY - before) < 2 ? 'unchanged' : 'ok');
}

export function scrollBy(dy: number): Reply {
  const before = window.scrollY;
  window.scrollBy({ top: dy, behavior: 'instant' as ScrollBehavior });
  return done(Math.abs(window.scrollY - before) < 1 ? 'unchanged' : 'ok');
}

function fire(el: Element, ...types: string[]): void {
  for (const t of types) el.dispatchEvent(new Event(t, { bubbles: true }));
}

export function selectOption(ref: number, option: string): Reply {
  const el = resolve(ref);
  if (!el) return done('stale_ref');
  if (!(el instanceof HTMLSelectElement)) return done('failed', { reason: 'not a select' });
  const want = option.trim().toLowerCase();
  const match = Array.from(el.options).find(
    (o) => o.text.trim().toLowerCase() === want || o.value.toLowerCase() === want,
  ) ?? Array.from(el.options).find((o) => o.text.toLowerCase().includes(want));
  if (!match) return done('not_found', { options: Array.from(el.options).map((o) => o.text).slice(0, 30) });
  if (el.value === match.value) return done('unchanged');
  el.value = match.value;
  fire(el, 'input', 'change');
  return done('ok');
}

export function setChecked(ref: number, checked: boolean): Reply {
  const el = resolve(ref);
  if (!el) return done('stale_ref');
  const state = checkedState(el);
  if (state === null) return done('failed', { reason: 'not checkable' });
  if (state === checked) return done('unchanged');
  executeDomAction(ref, 'click', '', false);
  return checkedState(el) === checked ? done('ok') : done('failed', { reason: 'state did not change' });
}

export function clickLike(ref: number, action: Parameters<typeof executeDomAction>[1], text: string, enter: boolean): Reply {
  if (!resolve(ref)) return done('stale_ref');
  const before = effect();
  const res = executeDomAction(ref, action, text, enter);
  if (!res.ok) return done('failed', { reason: res.error });
  const after = effect();
  const changed = before.url !== after.url || before.focused_ref !== after.focused_ref || action === 'type_into';
  return done(changed ? 'ok' : 'ok', { screen_x: res.screen_x, screen_y: res.screen_y });
}

const KEY_CODES: Record<string, number> = { Enter: 13, Escape: 27, Tab: 9, Backspace: 8, ' ': 32, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, PageUp: 33, PageDown: 34, Home: 36, End: 35 };

export function pressKey(spec: string): Reply {
  const parts = spec.split('+').map((p) => p.trim());
  const key = parts.pop() ?? '';
  if (!key) return done('failed', { reason: 'empty key' });
  const mods = parts.map((p) => p.toLowerCase());
  const init: KeyboardEventInit = {
    key,
    bubbles: true,
    cancelable: true,
    ctrlKey: mods.includes('ctrl') || mods.includes('control'),
    metaKey: mods.includes('meta') || mods.includes('cmd'),
    altKey: mods.includes('alt'),
    shiftKey: mods.includes('shift'),
  };
  const target = document.activeElement ?? document.body;
  const code = KEY_CODES[key];
  const before = effect();
  const down = new KeyboardEvent('keydown', { ...init, keyCode: code } as KeyboardEventInit);
  target.dispatchEvent(down);
  if (key.length === 1) target.dispatchEvent(new KeyboardEvent('keypress', init));
  target.dispatchEvent(new KeyboardEvent('keyup', init));
  if (key === 'Enter' && !down.defaultPrevented && target instanceof HTMLInputElement) {
    target.form?.requestSubmit();
  }
  const after = effect();
  return done(JSON.stringify(before) === JSON.stringify(after) ? 'unchanged' : 'ok');
}

export function drag(fromRef: number, toRef: number): Reply {
  const from = resolve(fromRef);
  const to = resolve(toRef);
  if (!from || !to) return done('stale_ref');
  const a = from.getBoundingClientRect();
  const b = to.getBoundingClientRect();
  const at = (r: DOMRect) => ({ clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, bubbles: true, cancelable: true });
  const transfer = new DataTransfer();
  from.dispatchEvent(new PointerEvent('pointerdown', at(a)));
  from.dispatchEvent(new MouseEvent('mousedown', at(a)));
  from.dispatchEvent(new DragEvent('dragstart', { ...at(a), dataTransfer: transfer }));
  to.dispatchEvent(new PointerEvent('pointermove', at(b)));
  to.dispatchEvent(new MouseEvent('mousemove', at(b)));
  to.dispatchEvent(new DragEvent('dragover', { ...at(b), dataTransfer: transfer }));
  to.dispatchEvent(new DragEvent('drop', { ...at(b), dataTransfer: transfer }));
  to.dispatchEvent(new PointerEvent('pointerup', at(b)));
  to.dispatchEvent(new MouseEvent('mouseup', at(b)));
  from.dispatchEvent(new DragEvent('dragend', { ...at(b), dataTransfer: transfer }));
  return done('ok');
}

export function waitFor(text: string, timeoutMs: number): Promise<Reply> {
  const needle = text.trim().toLowerCase();
  const limit = Math.min(Math.max(timeoutMs, 200), 20000);
  return new Promise((resolveReply) => {
    const started = Date.now();
    let lastMutation = Date.now();
    const observer = new MutationObserver(() => {
      lastMutation = Date.now();
    });
    observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
    const tick = (): void => {
      const present = needle ? (document.body?.innerText || '').toLowerCase().includes(needle) : Date.now() - lastMutation > 300;
      if (present || Date.now() - started > limit) {
        observer.disconnect();
        resolveReply(done(present ? 'ok' : 'timeout'));
        return;
      }
      window.setTimeout(tick, 100);
    };
    tick();
  });
}
