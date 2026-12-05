// Zero-cursor-stealing DOM scroller for Chrome and Firefox.
// Handles both standard document scrolling and SPA inner scroll containers
// (YouTube ytd-app, Gemini Angular chat/sidebar panes, Notion, Slack, etc.).

interface ContinuousState {
  rafId: number;
  direction: 'up' | 'down' | 'left' | 'right';
  pxPerFrame: number;
  target: Element | Window;
}

let activeContinuous: ContinuousState | null = null;

function isScrollableY(el: Element): boolean {
  if (el.scrollHeight <= el.clientHeight + 8) return false;
  const style = getComputedStyle(el);
  const ov = style.overflowY;
  return ov === 'auto' || ov === 'scroll' || ov === 'overlay';
}

function isScrollableX(el: Element): boolean {
  if (el.scrollWidth <= el.clientWidth + 8) return false;
  const style = getComputedStyle(el);
  const ov = style.overflowX;
  return ov === 'auto' || ov === 'scroll' || ov === 'overlay';
}

function findScrollableAncestor(start: Element | null, horizontal: boolean): Element | null {
  let cur: Element | null = start;
  while (cur && cur !== document.documentElement && cur !== document.body) {
    if (horizontal ? isScrollableX(cur) : isScrollableY(cur)) {
      return cur;
    }
    const parent: Element | null = cur.parentElement;
    if (parent) {
      cur = parent;
    } else {
      const root = cur.getRootNode();
      cur = root instanceof ShadowRoot ? root.host : null;
    }
  }
  return null;
}

function findPrimaryScrollContainer(horizontal: boolean): Element | Window {
  const root = document.scrollingElement;
  if (root) {
    const canScroll = horizontal
      ? root.scrollWidth > root.clientWidth + 16
      : root.scrollHeight > root.clientHeight + 16;
    if (canScroll) return window;
  }

  // SPA fallback: pick the largest visible scrollable container on screen
  // (e.g. Gemini main chat pane, Slack message list, Discord channel).
  let best: Element | null = null;
  let bestArea = 0;
  const candidates = document.querySelectorAll('main, [role="main"], infinite-scroller, section, div');
  const limit = Math.min(candidates.length, 400);
  for (let i = 0; i < limit; i += 1) {
    const el = candidates[i];
    if (!el) continue;
    if (!(horizontal ? isScrollableX(el) : isScrollableY(el))) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 160 || r.height < 160) continue;
    const area = r.width * r.height;
    if (area > bestArea) {
      bestArea = area;
      best = el;
    }
  }
  return best ?? window;
}

function resolveScrollTarget(viewportX: number, viewportY: number, horizontal: boolean): Element | Window {
  if (
    Number.isFinite(viewportX) &&
    Number.isFinite(viewportY) &&
    viewportX >= 0 &&
    viewportY >= 0 &&
    viewportX <= window.innerWidth &&
    viewportY <= window.innerHeight
  ) {
    const hit = document.elementFromPoint(viewportX, viewportY);
    const anc = findScrollableAncestor(hit, horizontal);
    if (anc) return anc;
  }
  return findPrimaryScrollContainer(horizontal);
}

export function stopContinuousScroll(): void {
  if (activeContinuous !== null) {
    cancelAnimationFrame(activeContinuous.rafId);
    activeContinuous = null;
  }
}

function startContinuous(
  target: Element | Window,
  direction: 'up' | 'down' | 'left' | 'right',
): void {
  stopContinuousScroll();
  const state: ContinuousState = {
    rafId: 0,
    direction,
    pxPerFrame: 4.5,
    target,
  };
  const tick = (): void => {
    if (activeContinuous !== state) return;
    const dx = state.direction === 'right' ? state.pxPerFrame : state.direction === 'left' ? -state.pxPerFrame : 0;
    const dy = state.direction === 'down' ? state.pxPerFrame : state.direction === 'up' ? -state.pxPerFrame : 0;
    state.target.scrollBy({ left: dx, top: dy, behavior: 'auto' });
    state.rafId = requestAnimationFrame(tick);
  };
  activeContinuous = state;
  state.rafId = requestAnimationFrame(tick);
}

export function executeScroll(
  viewportX: number,
  viewportY: number,
  direction: string,
  amount: string,
  continuous: string,
): { scrolled: boolean; direction: string } {
  if (continuous === 'stop') {
    stopContinuousScroll();
    return { scrolled: true, direction: 'stop' };
  }
  if (continuous === 'faster' && activeContinuous) {
    activeContinuous.pxPerFrame = Math.min(24, activeContinuous.pxPerFrame * 1.5);
    return { scrolled: true, direction: activeContinuous.direction };
  }
  if (continuous === 'slower' && activeContinuous) {
    activeContinuous.pxPerFrame = Math.max(1.2, activeContinuous.pxPerFrame * 0.65);
    return { scrolled: true, direction: activeContinuous.direction };
  }

  const horizontal = direction === 'left' || direction === 'right';
  const target = resolveScrollTarget(viewportX, viewportY, horizontal);

  if (continuous === 'start') {
    const dir = (direction === 'up' || direction === 'left' || direction === 'right' ? direction : 'down');
    startContinuous(target, dir);
    return { scrolled: true, direction: dir };
  }

  stopContinuousScroll();

  if (direction === 'top') {
    target.scrollTo({ top: 0, behavior: 'smooth' });
    return { scrolled: true, direction: 'top' };
  }
  if (direction === 'bottom') {
    const maxY =
      target instanceof Window
        ? Math.max(document.documentElement.scrollHeight, document.body?.scrollHeight ?? 0)
        : target.scrollHeight;
    target.scrollTo({ top: maxY, behavior: 'smooth' });
    return { scrolled: true, direction: 'bottom' };
  }

  const frac = amount === 'small' ? 0.25 : amount === 'large' ? 0.85 : 0.55;
  const viewW = target instanceof Window ? window.innerWidth : target.clientWidth;
  const viewH = target instanceof Window ? window.innerHeight : target.clientHeight;
  const stepX = Math.round(viewW * frac);
  const stepY = Math.round(viewH * frac);

  const dx = direction === 'right' ? stepX : direction === 'left' ? -stepX : 0;
  const dy = direction === 'down' ? stepY : direction === 'up' ? -stepY : 0;
  target.scrollBy({ left: dx, top: dy, behavior: 'smooth' });
  return { scrolled: true, direction };
}
