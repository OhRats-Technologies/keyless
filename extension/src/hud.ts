// Green magnetic gaze-target highlight box, label badge, click ripple, and
// pointer-anchor viewport-origin calibration shared by Chrome MV3 and Firefox.

import { extractLabels, getRegisteredElement, isVisible, scanDomCandidates, viewportOffset } from './dom.js';

export const HUD_ROOT_ID = '__kk_gaze_hud';

let measuredOrigin: { x: number; y: number; valid: boolean } = { x: 0, y: 0, valid: false };
let pendingAnchor: { gx: number; gy: number; ts: number } | null = null;

let hudContainer: HTMLDivElement | null = null;
let hudBox: HTMLDivElement | null = null;
let hudBadge: HTMLDivElement | null = null;
let lastHudTickMs = 0;

if (typeof window !== 'undefined') {
  window.addEventListener(
    'mousemove',
    (ev: MouseEvent) => {
      const now = performance.now();
      if (pendingAnchor && now - pendingAnchor.ts <= 300) {
        measuredOrigin = {
          x: pendingAnchor.gx - ev.clientX,
          y: pendingAnchor.gy - ev.clientY,
          valid: true,
        };
        pendingAnchor = null;
      }
    },
    { capture: true, passive: true },
  );
  window.addEventListener('resize', () => {
    measuredOrigin.valid = false;
  });
  window.addEventListener('blur', () => hideHUD());
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) hideHUD();
  });
}

export function setPointerAnchor(globalX: number, globalY: number): void {
  pendingAnchor = { gx: globalX, gy: globalY, ts: performance.now() };
}

export function screenToViewportExact(
  screenX: number,
  screenY: number,
  monX = 0,
  monY = 0,
  monW = 0,
  monH = 0,
): { vx: number; vy: number } {
  if (measuredOrigin.valid) {
    return { vx: screenX - measuredOrigin.x, vy: screenY - measuredOrigin.y };
  }
  const win = window as Window & { mozInnerScreenX?: number; mozInnerScreenY?: number };
  if (typeof win.mozInnerScreenX === 'number' && typeof win.mozInnerScreenY === 'number') {
    let originX = win.mozInnerScreenX;
    let originY = win.mozInnerScreenY;
    // Wayland Firefox sometimes reports (0, 0) for mozInnerScreen on non-primary monitors.
    if (monW > 0 && monH > 0 && originX === 0 && originY === 0) {
      originX = monX + Math.max(0, Math.round((monW - window.innerWidth) * 0.5));
      originY = monY + Math.max(0, window.outerHeight - window.innerHeight);
    }
    return { vx: screenX - originX, vy: screenY - originY };
  }
  const { originX, originY } = viewportOffset();
  if (monW > 0 && monH > 0 && window.screenX === 0 && window.screenY === 0 && (monX !== 0 || monY !== 0)) {
    const ox = monX + Math.max(0, Math.round((window.outerWidth - window.innerWidth) * 0.5));
    const oy = monY + Math.max(0, window.outerHeight - window.innerHeight);
    return { vx: screenX - ox, vy: screenY - oy };
  }
  return { vx: screenX - originX, vy: screenY - originY };
}

function ensureHUD(): void {
  if (hudContainer && document.documentElement.contains(hudContainer)) return;
  hudContainer = document.createElement('div');
  hudContainer.id = HUD_ROOT_ID;
  Object.assign(hudContainer.style, {
    position: 'fixed',
    inset: '0',
    pointerEvents: 'none',
    zIndex: '2147483647',
    overflow: 'hidden',
  });

  hudBox = document.createElement('div');
  Object.assign(hudBox.style, {
    position: 'fixed',
    border: '2px solid rgba(50, 240, 130, 0.85)',
    backgroundColor: 'rgba(50, 240, 130, 0.08)',
    borderRadius: '8px',
    boxShadow: '0 0 12px rgba(50, 240, 130, 0.35)',
    transition: 'all 65ms ease-out',
    display: 'none',
    pointerEvents: 'none',
  });

  hudBadge = document.createElement('div');
  Object.assign(hudBadge.style, {
    position: 'fixed',
    backgroundColor: 'rgba(15, 18, 24, 0.92)',
    color: '#50fa7b',
    border: '1px solid rgba(80, 250, 123, 0.6)',
    borderRadius: '5px',
    padding: '2px 7px',
    fontSize: '11px',
    fontFamily: 'system-ui, sans-serif',
    fontWeight: '600',
    whiteSpace: 'nowrap',
    display: 'none',
    pointerEvents: 'none',
    boxShadow: '0 2px 6px rgba(0,0,0,0.4)',
  });

  hudContainer.appendChild(hudBox);
  hudContainer.appendChild(hudBadge);
  document.documentElement.appendChild(hudContainer);
}

export function hideHUD(): void {
  if (hudBox) hudBox.style.display = 'none';
  if (hudBadge) hudBadge.style.display = 'none';
}

export function updateMagneticHUD(
  gazeScreenX: number,
  gazeScreenY: number,
  monX = 0,
  monY = 0,
  monW = 0,
  monH = 0,
): void {
  const now = performance.now();
  if (now - lastHudTickMs < 40) return;
  lastHudTickMs = now;

  if (document.hidden || !document.hasFocus()) {
    hideHUD();
    return;
  }

  const { vx, vy } = screenToViewportExact(gazeScreenX, gazeScreenY, monX, monY, monW, monH);
  if (vx < -40 || vx > window.innerWidth + 40 || vy < -40 || vy > window.innerHeight + 40) {
    hideHUD();
    return;
  }

  const candidates = scanDomCandidates(gazeScreenX, gazeScreenY);
  let bestEl: Element | null = null;
  let bestRect: DOMRect | null = null;
  let bestLabel = '';
  let bestDist = Infinity;

  for (const cand of candidates) {
    const el = getRegisteredElement(cand.dom_id);
    if (!el) continue;
    const r = isVisible(el);
    if (!r) continue;
    const cx = r.left + r.width * 0.5;
    const cy = r.top + r.height * 0.5;
    const d = Math.hypot(cx - vx, cy - vy);
    if (d < bestDist) {
      bestDist = d;
      bestEl = el;
      bestRect = r;
      bestLabel = cand.primary_label || extractLabels(el).primary;
    }
  }

  if (!bestEl || !bestRect || bestDist > 420) {
    hideHUD();
    return;
  }

  ensureHUD();
  if (!hudBox || !hudBadge) return;

  hudBox.style.display = 'block';
  hudBox.style.left = `${bestRect.left - 3}px`;
  hudBox.style.top = `${bestRect.top - 3}px`;
  hudBox.style.width = `${bestRect.width + 6}px`;
  hudBox.style.height = `${bestRect.height + 6}px`;

  const badgeText = (bestLabel || bestEl.tagName.toLowerCase()).slice(0, 34);
  hudBadge.textContent = badgeText;
  hudBadge.style.display = 'block';
  hudBadge.style.left = `${Math.max(6, Math.min(window.innerWidth - 180, bestRect.left))}px`;
  hudBadge.style.top = `${bestRect.top > 28 ? bestRect.top - 24 : bestRect.top + bestRect.height + 6}px`;
}

export function flashClickRipple(domId: number): void {
  const el = getRegisteredElement(domId);
  if (!el) return;
  const r = el.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return;
  const ripple = document.createElement('div');
  Object.assign(ripple.style, {
    position: 'fixed',
    left: `${r.left - 4}px`,
    top: `${r.top - 4}px`,
    width: `${r.width + 8}px`,
    height: `${r.height + 8}px`,
    border: '2px solid #50fa7b',
    backgroundColor: 'rgba(80, 250, 123, 0.22)',
    borderRadius: '8px',
    pointerEvents: 'none',
    zIndex: '2147483647',
    transition: 'opacity 280ms ease-out, transform 280ms ease-out',
  });
  document.documentElement.appendChild(ripple);
  requestAnimationFrame(() => {
    ripple.style.opacity = '0';
    ripple.style.transform = 'scale(1.06)';
  });
  setTimeout(() => ripple.remove(), 300);
}
