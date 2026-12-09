// Accessible DOM + open shadow-DOM + portal/overlay scanner.
// Prioritizes open menus/dialogs/popovers (CDK overlays, React portals) so
// dropdown items like "Share conversation" are always surfaced first.

import type { DomCandidateWire } from './protocol.js';

const INTERACTIVE_TAGS = new Set([
  'a', 'button', 'input', 'textarea', 'select', 'summary', 'option',
]);

const INTERACTIVE_ROLES = new Set([
  'button', 'link', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio',
  'option', 'switch', 'checkbox', 'radio', 'textbox', 'searchbox', 'combobox',
  'treeitem', 'listitem', 'slider',
]);

const EDITABLE_ROLES = new Set(['textbox', 'searchbox', 'combobox']);

const OVERLAY_SELECTOR =
  '[role="menu"], [role="listbox"], [role="dialog"], [aria-modal="true"], .cdk-overlay-pane, [popover]:popover-open';

const MAX_CANDIDATES = 220;

// Refs are stable for an element's lifetime: the same element keeps its id across
// scans, and an id whose element is gone or disconnected resolves to null (stale).
let nextDomId = 1;
const elementRegistry = new Map<number, WeakRef<Element>>();
const idByElement = new WeakMap<Element, number>();

export function refFor(el: Element): number {
  let id = idByElement.get(el);
  if (id === undefined) {
    id = nextDomId++;
    idByElement.set(el, id);
    elementRegistry.set(id, new WeakRef(el));
  }
  return id;
}

export function getRegisteredElement(domId: number): Element | null {
  const el = elementRegistry.get(domId)?.deref() ?? null;
  if (!el || !el.isConnected) {
    elementRegistry.delete(domId);
    return null;
  }
  return el;
}

export function viewportOffset(): { originX: number; originY: number } {
  const chromeH = Math.max(0, window.outerHeight - window.innerHeight);
  const chromeW = Math.max(0, window.outerWidth - window.innerWidth);
  return {
    originX: window.screenX + Math.round(chromeW * 0.5),
    originY: window.screenY + chromeH,
  };
}

export function screenToViewport(screenX: number, screenY: number): { vx: number; vy: number } {
  const { originX, originY } = viewportOffset();
  return { vx: screenX - originX, vy: screenY - originY };
}

export function isEditableElement(el: Element): boolean {
  const tag = el.tagName.toLowerCase();
  if (tag === 'textarea' || tag === 'select') return true;
  if (tag === 'input') {
    const type = ((el as HTMLInputElement).type || 'text').toLowerCase();
    return !['button', 'submit', 'reset', 'checkbox', 'radio', 'hidden', 'image'].includes(type);
  }
  if (el instanceof HTMLElement && el.isContentEditable) return true;
  const role = (el.getAttribute('role') || '').toLowerCase();
  return EDITABLE_ROLES.has(role);
}

function isInteractive(el: Element): boolean {
  const tag = el.tagName.toLowerCase();
  if (INTERACTIVE_TAGS.has(tag)) {
    if (tag === 'input' && (el as HTMLInputElement).type === 'hidden') return false;
    return true;
  }
  const role = (el.getAttribute('role') || '').toLowerCase();
  if (INTERACTIVE_ROLES.has(role)) return true;
  if (el instanceof HTMLElement && el.isContentEditable) return true;
  const tabIdx = el.getAttribute('tabindex');
  if (tabIdx !== null && tabIdx !== '-1') return true;
  if (el.hasAttribute('onclick')) return true;
  return false;
}

export function isVisible(el: Element): DOMRect | null {
  if (el.getAttribute('aria-hidden') === 'true') return null;
  if (el instanceof HTMLElement && el.hidden) return null;
  const rect = el.getBoundingClientRect();
  if (rect.width < 4 || rect.height < 4) return null;
  if (
    rect.bottom < 0 ||
    rect.top > window.innerHeight ||
    rect.right < 0 ||
    rect.left > window.innerWidth
  ) {
    return null;
  }
  const style = getComputedStyle(el);
  if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
    return null;
  }
  return rect;
}

function resolveAriaLabelledBy(el: Element): string {
  const ids = (el.getAttribute('aria-labelledby') || '').trim();
  if (!ids) return '';
  const root = el.getRootNode();
  const doc = root instanceof ShadowRoot ? root : document;
  const parts: string[] = [];
  for (const id of ids.split(/\s+/)) {
    const ref = doc.getElementById(id);
    const txt = (ref?.textContent || '').trim();
    if (txt) parts.push(txt);
  }
  return parts.join(' ').trim();
}

export function extractLabels(el: Element): {
  primary: string;
  visible: string;
  aria: string;
  hints: string;
  aliases: string[];
} {
  const aria = (
    el.getAttribute('aria-label') ||
    resolveAriaLabelledBy(el) ||
    ''
  ).replace(/\s+/g, ' ').trim();
  const title = (el.getAttribute('title') || el.getAttribute('data-tooltip') || '').replace(/\s+/g, ' ').trim();
  const placeholder = (el.getAttribute('placeholder') || '').replace(/\s+/g, ' ').trim();
  const alt = (el.getAttribute('alt') || el.querySelector('img[alt]')?.getAttribute('alt') || '').trim();
  const visible = (el instanceof HTMLElement ? el.innerText : el.textContent || '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 120);

  const primary = aria || visible || title || placeholder || alt;
  const hints = [title, placeholder, alt].filter(Boolean).join(' ').slice(0, 120);
  const aliasSet = new Set<string>();
  for (const item of [aria, visible, title, placeholder, alt]) {
    if (item) aliasSet.add(item.toLowerCase());
  }
  return {
    primary: primary.slice(0, 120),
    visible,
    aria: aria.slice(0, 120),
    hints,
    aliases: Array.from(aliasSet),
  };
}

export function collectRoots(): ParentNode[] {
  const roots: ParentNode[] = [];
  const seen = new Set<ParentNode>();
  // 1. Open overlays/menus/dialogs first so dropdown items always win budget.
  for (const overlay of document.querySelectorAll(OVERLAY_SELECTOR)) {
    if (!seen.has(overlay)) {
      seen.add(overlay);
      roots.push(overlay);
    }
  }
  if (document.body && !seen.has(document.body)) {
    roots.push(document.body);
  }
  return roots;
}

export function walkElements(root: ParentNode, out: Element[], seen: Set<Element>, maxCount: number): void {
  const stack: Node[] = [];
  const pushChildren = (node: ParentNode): void => {
    const kids = node.children;
    for (let i = kids.length - 1; i >= 0; i -= 1) {
      const child = kids[i];
      if (child) stack.push(child);
    }
  };
  pushChildren(root);

  while (stack.length > 0 && out.length < maxCount) {
    const node = stack.pop();
    if (!(node instanceof Element) || seen.has(node) || node.id === '__kk_gaze_hud') continue;
    seen.add(node);

    if (isInteractive(node)) {
      out.push(node);
    }
    if (node.shadowRoot) {
      pushChildren(node.shadowRoot);
    }
    if (node instanceof HTMLSlotElement) {
      const assigned = node.assignedElements({ flatten: true });
      for (let i = assigned.length - 1; i >= 0; i -= 1) {
        const a = assigned[i];
        if (a) stack.push(a);
      }
    }
    pushChildren(node);
  }
}

export function scanDomCandidates(gazeX: number, gazeY: number): DomCandidateWire[] {
  const elements: Element[] = [];
  const seen = new Set<Element>();
  for (const root of collectRoots()) {
    walkElements(root, elements, seen, MAX_CANDIDATES * 3);
    if (elements.length >= MAX_CANDIDATES * 3) break;
  }

  const { originX, originY } = viewportOffset();
  const results: DomCandidateWire[] = [];

  for (const el of elements) {
    if (results.length >= MAX_CANDIDATES) break;
    const rect = isVisible(el);
    if (!rect) continue;

    const editable = isEditableElement(el);
    const labels = extractLabels(el);
    if (!labels.primary && !editable) continue;

    const screenX = Math.round(originX + rect.left + rect.width * 0.5);
    const screenY = Math.round(originY + rect.top + rect.height * 0.5);
    const dist = Math.round(Math.hypot(screenX - gazeX, screenY - gazeY) * 10) / 10;

    const domId = refFor(el);
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || (editable ? 'textbox' : tag)).toLowerCase();

    results.push({
      dom_id: domId,
      tag,
      role,
      primary_label: labels.primary,
      visible_text: labels.visible,
      aria_label: labels.aria,
      icon_hints: labels.hints,
      aliases: labels.aliases,
      gaze_dist_px: dist,
      screen_x: screenX,
      screen_y: screenY,
      is_editable: editable,
    });
  }

  return results;
}
