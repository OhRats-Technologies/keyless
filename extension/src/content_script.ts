// Thin content-script entry point shared by Chrome MV3 and Firefox.
// No in-page UI: the agent overlay is the native desktop HUD.

import { executeMediaAction } from './actions.js';
import {
  clickLike, drag, find, pressKey, readText, scrollBy, scrollTo, selectOption, setChecked, snapshot, waitFor,
} from './agent_surface.js';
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
      sendResponse(clickLike(msg.dom_id, msg.action, msg.text ?? '', Boolean(msg.press_enter)));
      return true;
    }
    case 'snapshot':
      sendResponse(snapshot(msg.max_items ?? 120));
      return true;
    case 'read_text':
      sendResponse(readText(msg.ref));
      return true;
    case 'find':
      sendResponse(find(msg.query));
      return true;
    case 'scroll_to':
      sendResponse(scrollTo(msg.ref));
      return true;
    case 'scroll_by':
      sendResponse(scrollBy(msg.dy));
      return true;
    case 'select_option':
      sendResponse(selectOption(msg.ref, msg.option));
      return true;
    case 'set_checked':
      sendResponse(setChecked(msg.ref, msg.checked ?? true));
      return true;
    case 'press_key':
      sendResponse(pressKey(msg.key));
      return true;
    case 'drag':
      sendResponse(drag(msg.from_ref, msg.to_ref));
      return true;
    case 'wait_for':
      void waitFor(msg.text ?? '', msg.timeout_ms ?? 5000).then(sendResponse);
      return true;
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
