// Thin content-script entry point shared by Chrome MV3 and Firefox.
// Zero in-page HUD DOM injection; macOS uses the native glass NSPanel.

import { executeDomAction, executeMediaAction } from './actions.js';
import { scanDomCandidates, screenToViewport } from './dom.js';
import type { BridgeMessage } from './protocol.js';
import { executeScroll, stopContinuousScroll } from './scroll.js';

const ext = typeof browser !== 'undefined' ? browser : chrome!;

ext.runtime.onMessage.addListener((raw: unknown, _sender, sendResponse) => {
  const msg = raw as BridgeMessage | null;
  if (!msg || typeof msg !== 'object' || !('type' in msg)) {
    return false;
  }

  switch (msg.type) {
    case 'get_dom_candidates': {
      const candidates = scanDomCandidates(msg.gaze_x, msg.gaze_y);
      sendResponse({ ok: true, data: { candidates } });
      return true;
    }
    case 'execute_dom_action': {
      const res = executeDomAction(msg.dom_id, msg.action, msg.text ?? '', Boolean(msg.press_enter));
      sendResponse(
        res.ok
          ? { ok: true, data: { screen_x: res.screen_x, screen_y: res.screen_y } }
          : { ok: false, error: res.error },
      );
      return true;
    }
    case 'execute_media_action': {
      const res = executeMediaAction(msg.media_action);
      sendResponse(res.ok ? { ok: true, data: { ok: true } } : { ok: false, error: res.error });
      return true;
    }
    case 'scroll_dom': {
      const { vx, vy } = screenToViewport(msg.gaze_x, msg.gaze_y);
      const data = executeScroll(
        vx,
        vy,
        msg.direction ?? 'down',
        msg.amount ?? 'normal',
        msg.continuous ?? '',
      );
      sendResponse({ ok: true, data });
      return true;
    }
    case 'gaze_update':
    case 'pointer_anchor':
      sendResponse({ ok: true });
      return true;
    default:
      return false;
  }
});

window.addEventListener('pagehide', () => stopContinuousScroll());
