(() => {
  // src/dom.ts
  var INTERACTIVE_TAGS = new Set([
    "a",
    "button",
    "input",
    "textarea",
    "select",
    "summary",
    "option"
  ]);
  var INTERACTIVE_ROLES = new Set([
    "button",
    "link",
    "tab",
    "menuitem",
    "menuitemcheckbox",
    "menuitemradio",
    "option",
    "switch",
    "checkbox",
    "radio",
    "textbox",
    "searchbox",
    "combobox",
    "treeitem",
    "listitem",
    "slider"
  ]);
  var EDITABLE_ROLES = new Set(["textbox", "searchbox", "combobox"]);
  var OVERLAY_SELECTOR = '[role="menu"], [role="listbox"], [role="dialog"], [aria-modal="true"], .cdk-overlay-pane, [popover]:popover-open';
  var MAX_CANDIDATES = 220;
  var nextDomId = 1;
  var elementRegistry = new Map;
  function getRegisteredElement(domId) {
    const el = elementRegistry.get(domId) ?? null;
    if (el && !el.isConnected) {
      elementRegistry.delete(domId);
      return null;
    }
    return el;
  }
  function viewportOffset() {
    const chromeH = Math.max(0, window.outerHeight - window.innerHeight);
    const chromeW = Math.max(0, window.outerWidth - window.innerWidth);
    return {
      originX: window.screenX + Math.round(chromeW * 0.5),
      originY: window.screenY + chromeH
    };
  }
  function screenToViewport(screenX, screenY) {
    const { originX, originY } = viewportOffset();
    return { vx: screenX - originX, vy: screenY - originY };
  }
  function isEditableElement(el) {
    const tag = el.tagName.toLowerCase();
    if (tag === "textarea" || tag === "select")
      return true;
    if (tag === "input") {
      const type = (el.type || "text").toLowerCase();
      return !["button", "submit", "reset", "checkbox", "radio", "hidden", "image"].includes(type);
    }
    if (el instanceof HTMLElement && el.isContentEditable)
      return true;
    const role = (el.getAttribute("role") || "").toLowerCase();
    return EDITABLE_ROLES.has(role);
  }
  function isInteractive(el) {
    const tag = el.tagName.toLowerCase();
    if (INTERACTIVE_TAGS.has(tag)) {
      if (tag === "input" && el.type === "hidden")
        return false;
      return true;
    }
    const role = (el.getAttribute("role") || "").toLowerCase();
    if (INTERACTIVE_ROLES.has(role))
      return true;
    if (el instanceof HTMLElement && el.isContentEditable)
      return true;
    const tabIdx = el.getAttribute("tabindex");
    if (tabIdx !== null && tabIdx !== "-1")
      return true;
    if (el.hasAttribute("onclick"))
      return true;
    return false;
  }
  function isVisible(el) {
    if (el.getAttribute("aria-hidden") === "true")
      return null;
    if (el instanceof HTMLElement && el.hidden)
      return null;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4)
      return null;
    if (rect.bottom < 0 || rect.top > window.innerHeight || rect.right < 0 || rect.left > window.innerWidth) {
      return null;
    }
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
      return null;
    }
    return rect;
  }
  function resolveAriaLabelledBy(el) {
    const ids = (el.getAttribute("aria-labelledby") || "").trim();
    if (!ids)
      return "";
    const root = el.getRootNode();
    const doc = root instanceof ShadowRoot ? root : document;
    const parts = [];
    for (const id of ids.split(/\s+/)) {
      const ref = doc.getElementById(id);
      const txt = (ref?.textContent || "").trim();
      if (txt)
        parts.push(txt);
    }
    return parts.join(" ").trim();
  }
  function extractLabels(el) {
    const aria = (el.getAttribute("aria-label") || resolveAriaLabelledBy(el) || "").replace(/\s+/g, " ").trim();
    const title = (el.getAttribute("title") || el.getAttribute("data-tooltip") || "").replace(/\s+/g, " ").trim();
    const placeholder = (el.getAttribute("placeholder") || "").replace(/\s+/g, " ").trim();
    const alt = (el.getAttribute("alt") || el.querySelector("img[alt]")?.getAttribute("alt") || "").trim();
    const visible = (el instanceof HTMLElement ? el.innerText : el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 120);
    const primary = aria || visible || title || placeholder || alt;
    const hints = [title, placeholder, alt].filter(Boolean).join(" ").slice(0, 120);
    const aliasSet = new Set;
    for (const item of [aria, visible, title, placeholder, alt]) {
      if (item)
        aliasSet.add(item.toLowerCase());
    }
    return {
      primary: primary.slice(0, 120),
      visible,
      aria: aria.slice(0, 120),
      hints,
      aliases: Array.from(aliasSet)
    };
  }
  function collectRoots() {
    const roots = [];
    const seen = new Set;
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
  function walkElements(root, out, seen, maxCount) {
    const stack = [];
    const pushChildren = (node) => {
      const kids = node.children;
      for (let i = kids.length - 1;i >= 0; i -= 1) {
        const child = kids[i];
        if (child)
          stack.push(child);
      }
    };
    pushChildren(root);
    while (stack.length > 0 && out.length < maxCount) {
      const node = stack.pop();
      if (!(node instanceof Element) || seen.has(node))
        continue;
      seen.add(node);
      if (isInteractive(node)) {
        out.push(node);
      }
      if (node.shadowRoot) {
        pushChildren(node.shadowRoot);
      }
      if (node instanceof HTMLSlotElement) {
        const assigned = node.assignedElements({ flatten: true });
        for (let i = assigned.length - 1;i >= 0; i -= 1) {
          const a = assigned[i];
          if (a)
            stack.push(a);
        }
      }
      pushChildren(node);
    }
  }
  function scanDomCandidates(gazeX, gazeY) {
    elementRegistry.clear();
    nextDomId = 1;
    const elements = [];
    const seen = new Set;
    for (const root of collectRoots()) {
      walkElements(root, elements, seen, MAX_CANDIDATES * 3);
      if (elements.length >= MAX_CANDIDATES * 3)
        break;
    }
    const { originX, originY } = viewportOffset();
    const results = [];
    for (const el of elements) {
      if (results.length >= MAX_CANDIDATES)
        break;
      const rect = isVisible(el);
      if (!rect)
        continue;
      const editable = isEditableElement(el);
      const labels = extractLabels(el);
      if (!labels.primary && !editable)
        continue;
      const screenX = Math.round(originX + rect.left + rect.width * 0.5);
      const screenY = Math.round(originY + rect.top + rect.height * 0.5);
      const dist = Math.round(Math.hypot(screenX - gazeX, screenY - gazeY) * 10) / 10;
      const domId = nextDomId++;
      elementRegistry.set(domId, el);
      const tag = el.tagName.toLowerCase();
      const role = (el.getAttribute("role") || (editable ? "textbox" : tag)).toLowerCase();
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
        is_editable: editable
      });
    }
    return results;
  }

  // src/actions.ts
  function dispatchMouseSequence(el, types) {
    const rect = el.getBoundingClientRect();
    const clientX = Math.round(rect.left + rect.width * 0.5);
    const clientY = Math.round(rect.top + rect.height * 0.5);
    for (const type of types) {
      const init = {
        bubbles: true,
        cancelable: true,
        composed: true,
        view: window,
        clientX,
        clientY,
        button: 0,
        buttons: type.includes("down") ? 1 : 0
      };
      if (type.startsWith("pointer")) {
        el.dispatchEvent(new PointerEvent(type, { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }));
      } else {
        el.dispatchEvent(new MouseEvent(type, init));
      }
    }
  }
  function setNativeInputValue(el, text) {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) {
      setter.call(el, text);
    } else {
      el.value = text;
    }
    el.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, data: text, inputType: "insertText" }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function insertIntoEditable(el, text, pressEnter) {
    if (el instanceof HTMLElement)
      el.focus();
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      setNativeInputValue(el, text);
    } else if (el instanceof HTMLElement && el.isContentEditable) {
      const inserted = typeof document.execCommand === "function" && document.execCommand("insertText", false, text);
      if (!inserted) {
        el.textContent = text;
        el.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, data: text, inputType: "insertText" }));
      }
    }
    if (pressEnter) {
      for (const type of ["keydown", "keypress", "keyup"]) {
        el.dispatchEvent(new KeyboardEvent(type, {
          key: "Enter",
          code: "Enter",
          keyCode: 13,
          which: 13,
          bubbles: true,
          cancelable: true,
          composed: true
        }));
      }
      if (el instanceof HTMLInputElement && el.form) {
        el.form.requestSubmit();
      }
    }
  }
  function executeDomAction(domId, action, text = "", pressEnter = false) {
    const el = getRegisteredElement(domId);
    if (!el) {
      return { ok: false, error: `stale dom_id ${domId}` };
    }
    el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
    const rect = el.getBoundingClientRect();
    const { originX, originY } = viewportOffset();
    const screenX = Math.round(originX + rect.left + rect.width * 0.5);
    const screenY = Math.round(originY + rect.top + rect.height * 0.5);
    if (action === "hover") {
      dispatchMouseSequence(el, ["pointerover", "pointerenter", "mouseover", "mouseenter", "mousemove"]);
    } else if (action === "focus") {
      if (el instanceof HTMLElement)
        el.focus();
    } else if (action === "double_click") {
      dispatchMouseSequence(el, ["pointerdown", "mousedown", "pointerup", "mouseup", "click", "dblclick"]);
    } else if (action === "type_into") {
      dispatchMouseSequence(el, ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]);
      insertIntoEditable(el, text, pressEnter);
    } else {
      dispatchMouseSequence(el, ["pointerdown", "mousedown", "pointerup", "mouseup"]);
      if (el instanceof HTMLElement) {
        el.click();
      } else {
        dispatchMouseSequence(el, ["click"]);
      }
    }
    return { ok: true, screen_x: screenX, screen_y: screenY };
  }
  function findBestMediaElement() {
    const media = Array.from(document.querySelectorAll("video, audio"));
    if (!media.length)
      return null;
    const playing = media.find((m) => !m.paused && !m.ended);
    if (playing)
      return playing;
    const videos = media.filter((m) => m.tagName.toLowerCase() === "video");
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
  function executeMediaAction(mediaAction) {
    const el = findBestMediaElement();
    if (!el)
      return { ok: false, error: "no media element" };
    switch (mediaAction) {
      case "play_pause":
        if (el.paused)
          el.play().catch(() => {});
        else
          el.pause();
        return { ok: true };
      case "play":
        el.play().catch(() => {});
        return { ok: true };
      case "pause":
        el.pause();
        return { ok: true };
      case "mute":
        el.muted = true;
        return { ok: true };
      case "unmute":
        el.muted = false;
        return { ok: true };
      case "toggle_mute":
        el.muted = !el.muted;
        return { ok: true };
      case "fullscreen":
        if (!document.fullscreenElement) {
          el.requestFullscreen?.().catch(() => {});
        }
        return { ok: true };
      case "exit_fullscreen":
        if (document.fullscreenElement) {
          document.exitFullscreen?.().catch(() => {});
        }
        return { ok: true };
      default:
        return { ok: false, error: `unsupported media action: ${mediaAction}` };
    }
  }

  // src/scroll.ts
  var activeContinuous = null;
  function isScrollableY(el) {
    if (el.scrollHeight <= el.clientHeight + 8)
      return false;
    const style = getComputedStyle(el);
    const ov = style.overflowY;
    return ov === "auto" || ov === "scroll" || ov === "overlay";
  }
  function isScrollableX(el) {
    if (el.scrollWidth <= el.clientWidth + 8)
      return false;
    const style = getComputedStyle(el);
    const ov = style.overflowX;
    return ov === "auto" || ov === "scroll" || ov === "overlay";
  }
  function findScrollableAncestor(start, horizontal) {
    let cur = start;
    while (cur && cur !== document.documentElement && cur !== document.body) {
      if (horizontal ? isScrollableX(cur) : isScrollableY(cur)) {
        return cur;
      }
      const parent = cur.parentElement;
      if (parent) {
        cur = parent;
      } else {
        const root = cur.getRootNode();
        cur = root instanceof ShadowRoot ? root.host : null;
      }
    }
    return null;
  }
  function findPrimaryScrollContainer(horizontal) {
    const root = document.scrollingElement;
    if (root) {
      const canScroll = horizontal ? root.scrollWidth > root.clientWidth + 16 : root.scrollHeight > root.clientHeight + 16;
      if (canScroll)
        return window;
    }
    let best = null;
    let bestArea = 0;
    const candidates = document.querySelectorAll('main, [role="main"], infinite-scroller, section, div');
    const limit = Math.min(candidates.length, 400);
    for (let i = 0;i < limit; i += 1) {
      const el = candidates[i];
      if (!el)
        continue;
      if (!(horizontal ? isScrollableX(el) : isScrollableY(el)))
        continue;
      const r = el.getBoundingClientRect();
      if (r.width < 160 || r.height < 160)
        continue;
      const area = r.width * r.height;
      if (area > bestArea) {
        bestArea = area;
        best = el;
      }
    }
    return best ?? window;
  }
  function resolveScrollTarget(viewportX, viewportY, horizontal) {
    if (Number.isFinite(viewportX) && Number.isFinite(viewportY) && viewportX >= 0 && viewportY >= 0 && viewportX <= window.innerWidth && viewportY <= window.innerHeight) {
      const hit = document.elementFromPoint(viewportX, viewportY);
      const anc = findScrollableAncestor(hit, horizontal);
      if (anc)
        return anc;
    }
    return findPrimaryScrollContainer(horizontal);
  }
  function stopContinuousScroll() {
    if (activeContinuous !== null) {
      cancelAnimationFrame(activeContinuous.rafId);
      activeContinuous = null;
    }
  }
  function startContinuous(target, direction) {
    stopContinuousScroll();
    const state = {
      rafId: 0,
      direction,
      pxPerFrame: 4.5,
      target
    };
    const tick = () => {
      if (activeContinuous !== state)
        return;
      const dx = state.direction === "right" ? state.pxPerFrame : state.direction === "left" ? -state.pxPerFrame : 0;
      const dy = state.direction === "down" ? state.pxPerFrame : state.direction === "up" ? -state.pxPerFrame : 0;
      state.target.scrollBy({ left: dx, top: dy, behavior: "auto" });
      state.rafId = requestAnimationFrame(tick);
    };
    activeContinuous = state;
    state.rafId = requestAnimationFrame(tick);
  }
  function executeScroll(viewportX, viewportY, direction, amount, continuous) {
    if (continuous === "stop") {
      stopContinuousScroll();
      return { scrolled: true, direction: "stop" };
    }
    if (continuous === "faster" && activeContinuous) {
      activeContinuous.pxPerFrame = Math.min(24, activeContinuous.pxPerFrame * 1.5);
      return { scrolled: true, direction: activeContinuous.direction };
    }
    if (continuous === "slower" && activeContinuous) {
      activeContinuous.pxPerFrame = Math.max(1.2, activeContinuous.pxPerFrame * 0.65);
      return { scrolled: true, direction: activeContinuous.direction };
    }
    const horizontal = direction === "left" || direction === "right";
    const target = resolveScrollTarget(viewportX, viewportY, horizontal);
    if (continuous === "start") {
      const dir = direction === "up" || direction === "left" || direction === "right" ? direction : "down";
      startContinuous(target, dir);
      return { scrolled: true, direction: dir };
    }
    stopContinuousScroll();
    if (direction === "top") {
      target.scrollTo({ top: 0, behavior: "smooth" });
      return { scrolled: true, direction: "top" };
    }
    if (direction === "bottom") {
      const maxY = target instanceof Window ? Math.max(document.documentElement.scrollHeight, document.body?.scrollHeight ?? 0) : target.scrollHeight;
      target.scrollTo({ top: maxY, behavior: "smooth" });
      return { scrolled: true, direction: "bottom" };
    }
    const frac = amount === "small" ? 0.25 : amount === "large" ? 0.85 : 0.55;
    const viewW = target instanceof Window ? window.innerWidth : target.clientWidth;
    const viewH = target instanceof Window ? window.innerHeight : target.clientHeight;
    const stepX = Math.round(viewW * frac);
    const stepY = Math.round(viewH * frac);
    const dx = direction === "right" ? stepX : direction === "left" ? -stepX : 0;
    const dy = direction === "down" ? stepY : direction === "up" ? -stepY : 0;
    target.scrollBy({ left: dx, top: dy, behavior: "smooth" });
    return { scrolled: true, direction };
  }

  // src/content_script.ts
  var ext = typeof browser !== "undefined" ? browser : chrome;
  ext.runtime.onMessage.addListener((raw, _sender, sendResponse) => {
    const msg = raw;
    if (!msg || typeof msg !== "object" || !("type" in msg)) {
      return false;
    }
    switch (msg.type) {
      case "get_dom_candidates": {
        const candidates = scanDomCandidates(msg.gaze_x, msg.gaze_y);
        sendResponse({ ok: true, data: { candidates } });
        return true;
      }
      case "execute_dom_action": {
        const res = executeDomAction(msg.dom_id, msg.action, msg.text ?? "", Boolean(msg.press_enter));
        sendResponse(res.ok ? { ok: true, data: { screen_x: res.screen_x, screen_y: res.screen_y } } : { ok: false, error: res.error });
        return true;
      }
      case "execute_media_action": {
        const res = executeMediaAction(msg.media_action);
        sendResponse(res.ok ? { ok: true, data: { ok: true } } : { ok: false, error: res.error });
        return true;
      }
      case "scroll_dom": {
        const { vx, vy } = screenToViewport(msg.gaze_x, msg.gaze_y);
        const data = executeScroll(vx, vy, msg.direction ?? "down", msg.amount ?? "normal", msg.continuous ?? "");
        sendResponse({ ok: true, data });
        return true;
      }
      case "gaze_update":
      case "pointer_anchor":
        sendResponse({ ok: true });
        return true;
      default:
        return false;
    }
  });
  window.addEventListener("pagehide", () => stopContinuousScroll());
})();
