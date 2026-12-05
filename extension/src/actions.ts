// Background DOM action execution (click, double_click, hover, focus, type_into)
// and HTML5 media control without moving or stealing the OS mouse pointer.

import { getRegisteredElement, viewportOffset } from './dom.js';
import type { DomAction } from './protocol.js';

function dispatchMouseSequence(el: Element, types: readonly string[]): void {
  const rect = el.getBoundingClientRect();
  const clientX = Math.round(rect.left + rect.width * 0.5);
  const clientY = Math.round(rect.top + rect.height * 0.5);
  for (const type of types) {
    const init: MouseEventInit = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX,
      clientY,
      button: 0,
      buttons: type.includes('down') ? 1 : 0,
    };
    if (type.startsWith('pointer')) {
      el.dispatchEvent(new PointerEvent(type, { ...init, pointerId: 1, pointerType: 'mouse', isPrimary: true }));
    } else {
      el.dispatchEvent(new MouseEvent(type, init));
    }
  }
}

function setNativeInputValue(el: HTMLInputElement | HTMLTextAreaElement, text: string): void {
  const proto =
    el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  if (setter) {
    setter.call(el, text);
  } else {
    el.value = text;
  }
  el.dispatchEvent(new InputEvent('input', { bubbles: true, composed: true, data: text, inputType: 'insertText' }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

function insertIntoEditable(el: Element, text: string, pressEnter: boolean): void {
  if (el instanceof HTMLElement) el.focus();
  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
    setNativeInputValue(el, text);
  } else if (el instanceof HTMLElement && el.isContentEditable) {
    const inserted = typeof document.execCommand === 'function' && document.execCommand('insertText', false, text);
    if (!inserted) {
      el.textContent = text;
      el.dispatchEvent(new InputEvent('input', { bubbles: true, composed: true, data: text, inputType: 'insertText' }));
    }
  }
  if (pressEnter) {
    for (const type of ['keydown', 'keypress', 'keyup'] as const) {
      el.dispatchEvent(
        new KeyboardEvent(type, {
          key: 'Enter',
          code: 'Enter',
          keyCode: 13,
          which: 13,
          bubbles: true,
          cancelable: true,
          composed: true,
        }),
      );
    }
    if (el instanceof HTMLInputElement && el.form) {
      el.form.requestSubmit();
    }
  }
}

export function executeDomAction(
  domId: number,
  action: DomAction,
  text = '',
  pressEnter = false,
): { ok: boolean; screen_x?: number; screen_y?: number; error?: string } {
  const el = getRegisteredElement(domId);
  if (!el) {
    return { ok: false, error: `stale dom_id ${domId}` };
  }

  el.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
  const rect = el.getBoundingClientRect();
  const { originX, originY } = viewportOffset();
  const screenX = Math.round(originX + rect.left + rect.width * 0.5);
  const screenY = Math.round(originY + rect.top + rect.height * 0.5);

  if (action === 'locate') {
    // Coordinates only: the daemon performs a trusted OS click for controls
    // (the Fullscreen API and some player buttons ignore synthetic clicks).
    return { ok: true, screen_x: screenX, screen_y: screenY };
  }
  if (action === 'hover') {
    dispatchMouseSequence(el, ['pointerover', 'pointerenter', 'mouseover', 'mouseenter', 'mousemove']);
  } else if (action === 'focus') {
    if (el instanceof HTMLElement) el.focus();
  } else if (action === 'double_click') {
    dispatchMouseSequence(el, ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click', 'dblclick']);
  } else if (action === 'type_into') {
    dispatchMouseSequence(el, ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']);
    insertIntoEditable(el, text, pressEnter);
  } else {
    dispatchMouseSequence(el, ['pointerdown', 'mousedown', 'pointerup', 'mouseup']);
    if (el instanceof HTMLElement) {
      el.click();
    } else {
      dispatchMouseSequence(el, ['click']);
    }
  }

  return { ok: true, screen_x: screenX, screen_y: screenY };
}

function findBestMediaElement(): HTMLMediaElement | null {
  const media = Array.from(document.querySelectorAll<HTMLMediaElement>('video, audio'));
  if (!media.length) return null;
  const playing = media.find((m) => !m.paused && !m.ended);
  if (playing) return playing;
  const videos = media.filter((m) => m.tagName.toLowerCase() === 'video');
  if (videos.length) {
    videos.sort((a, b) => {
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      return rb.width * rb.height - ra.width * ra.height;
    });
    return videos[0] ?? null;
  }
  return media[0] ?? null;
}

export function executeMediaAction(mediaAction: string): { ok: boolean; error?: string } {
  const el = findBestMediaElement();
  if (!el) return { ok: false, error: 'no media element' };

  switch (mediaAction) {
    case 'play_pause':
      if (el.paused) void el.play().catch(() => {});
      else el.pause();
      return { ok: true };
    case 'play':
      void el.play().catch(() => {});
      return { ok: true };
    case 'pause':
      el.pause();
      return { ok: true };
    case 'mute':
      el.muted = true;
      return { ok: true };
    case 'unmute':
      el.muted = false;
      return { ok: true };
    case 'toggle_mute':
      el.muted = !el.muted;
      return { ok: true };
    case 'fullscreen':
      if (!document.fullscreenElement) {
        void el.requestFullscreen?.().catch(() => {});
      }
      return { ok: true };
    case 'exit_fullscreen':
      if (document.fullscreenElement) {
        void document.exitFullscreen?.().catch(() => {});
      }
      return { ok: true };
    default:
      return { ok: false, error: `unsupported media action: ${mediaAction}` };
  }
}
