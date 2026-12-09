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
  var idByElement = new WeakMap;
  function refFor(el) {
    let id = idByElement.get(el);
    if (id === undefined) {
      id = nextDomId++;
      idByElement.set(el, id);
      elementRegistry.set(id, new WeakRef(el));
    }
    return id;
  }
  function getRegisteredElement(domId) {
    const el = elementRegistry.get(domId)?.deref() ?? null;
    if (!el || !el.isConnected) {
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
      if (!(node instanceof Element) || seen.has(node) || node.id === "__kk_gaze_hud")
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
      const domId = refFor(el);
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
    if (action === "locate") {
      return { ok: true, screen_x: screenX, screen_y: screenY };
    }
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

  // src/agent_surface.ts
  function effect() {
    const active = document.activeElement;
    return {
      url: location.href,
      scroll_y: Math.round(window.scrollY),
      focused_ref: active && active !== document.body ? refFor(active) : null
    };
  }
  function done(outcome, extra = {}) {
    const good = outcome === "ok" || outcome === "unchanged";
    return {
      ok: good,
      data: { outcome, effect: effect(), ...extra },
      error: good ? undefined : outcome
    };
  }
  function resolve(ref) {
    return getRegisteredElement(ref);
  }
  function inView(rect) {
    return rect.bottom > 0 && rect.top < window.innerHeight && rect.right > 0 && rect.left < window.innerWidth;
  }
  function checkedState(el) {
    if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio"))
      return el.checked;
    const aria = el.getAttribute("aria-checked");
    return aria === null ? null : aria === "true";
  }
  function describe(el) {
    const rect = el.getBoundingClientRect();
    const labels = extractLabels(el);
    const editable = isEditableElement(el);
    const item = {
      ref: refFor(el),
      tag: el.tagName.toLowerCase(),
      role: (el.getAttribute("role") || el.tagName).toLowerCase(),
      name: labels.primary,
      editable,
      in_view: inView(rect),
      x: Math.round(rect.left),
      y: Math.round(rect.top),
      w: Math.round(rect.width),
      h: Math.round(rect.height)
    };
    const checked = checkedState(el);
    if (checked !== null)
      item.checked = checked;
    if (editable && el instanceof HTMLInputElement && el.type !== "password")
      item.value = el.value.slice(0, 80);
    if (el instanceof HTMLTextAreaElement)
      item.value = el.value.slice(0, 80);
    return item;
  }
  function snapshot(maxItems) {
    const elements = [];
    const seen = new Set;
    for (const root of collectRoots())
      walkElements(root, elements, seen, 900);
    const items = [];
    for (const el of elements) {
      if (items.length >= maxItems)
        break;
      if (!isVisible(el))
        continue;
      const labels = extractLabels(el);
      if (!labels.primary && !isEditableElement(el))
        continue;
      items.push(describe(el));
    }
    const headings = Array.from(document.querySelectorAll('h1,h2,h3,[role="heading"]')).slice(0, 40).map((h) => ({ ...describe(h), name: (h.textContent || "").replace(/\s+/g, " ").trim().slice(0, 100) })).filter((h) => h.name);
    const doc = document.scrollingElement ?? document.documentElement;
    return done("ok", {
      url: location.href,
      title: document.title,
      scroll: { y: Math.round(window.scrollY), max: Math.max(0, doc.scrollHeight - window.innerHeight), vh: window.innerHeight },
      items,
      headings,
      text_excerpt: (document.body?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 1500)
    });
  }
  function readText(ref) {
    if (ref === undefined) {
      return done("ok", { text: (document.body?.innerText || "").slice(0, 8000) });
    }
    const el = resolve(ref);
    if (!el)
      return done("stale_ref");
    return done("ok", { text: (el.innerText ?? el.textContent ?? "").slice(0, 8000) });
  }
  function find(query) {
    const needle = query.trim().toLowerCase();
    if (!needle)
      return done("not_found", { matches: [] });
    const matches = [];
    const seen = new Set;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode();node && matches.length < 8; node = walker.nextNode()) {
      if (!(node.nodeValue || "").toLowerCase().includes(needle))
        continue;
      const el = node.parentElement;
      if (!el || seen.has(el))
        continue;
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden")
        continue;
      seen.add(el);
      matches.push(describe(el));
    }
    return matches.length ? done("ok", { matches }) : done("not_found", { matches });
  }
  function scrollTo(ref) {
    const el = resolve(ref);
    if (!el)
      return done("stale_ref");
    const before = window.scrollY;
    const rect = el.getBoundingClientRect();
    const centered = rect.top >= 0 && rect.bottom <= window.innerHeight;
    el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    return done(centered && Math.abs(window.scrollY - before) < 2 ? "unchanged" : "ok");
  }
  function scrollBy(dy) {
    const before = window.scrollY;
    window.scrollBy({ top: dy, behavior: "instant" });
    return done(Math.abs(window.scrollY - before) < 1 ? "unchanged" : "ok");
  }
  function fire(el, ...types) {
    for (const t of types)
      el.dispatchEvent(new Event(t, { bubbles: true }));
  }
  function selectOption(ref, option) {
    const el = resolve(ref);
    if (!el)
      return done("stale_ref");
    if (!(el instanceof HTMLSelectElement))
      return done("failed", { reason: "not a select" });
    const want = option.trim().toLowerCase();
    const match = Array.from(el.options).find((o) => o.text.trim().toLowerCase() === want || o.value.toLowerCase() === want) ?? Array.from(el.options).find((o) => o.text.toLowerCase().includes(want));
    if (!match)
      return done("not_found", { options: Array.from(el.options).map((o) => o.text).slice(0, 30) });
    if (el.value === match.value)
      return done("unchanged");
    el.value = match.value;
    fire(el, "input", "change");
    return done("ok");
  }
  function setChecked(ref, checked) {
    const el = resolve(ref);
    if (!el)
      return done("stale_ref");
    const state = checkedState(el);
    if (state === null)
      return done("failed", { reason: "not checkable" });
    if (state === checked)
      return done("unchanged");
    executeDomAction(ref, "click", "", false);
    return checkedState(el) === checked ? done("ok") : done("failed", { reason: "state did not change" });
  }
  function clickLike(ref, action, text, enter) {
    if (!resolve(ref))
      return done("stale_ref");
    const before = effect();
    const res = executeDomAction(ref, action, text, enter);
    if (!res.ok)
      return done("failed", { reason: res.error });
    const after = effect();
    const changed = before.url !== after.url || before.focused_ref !== after.focused_ref || action === "type_into";
    return done(changed ? "ok" : "ok", { screen_x: res.screen_x, screen_y: res.screen_y });
  }
  var KEY_CODES = { Enter: 13, Escape: 27, Tab: 9, Backspace: 8, " ": 32, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, PageUp: 33, PageDown: 34, Home: 36, End: 35 };
  function pressKey(spec) {
    const parts = spec.split("+").map((p) => p.trim());
    const key = parts.pop() ?? "";
    if (!key)
      return done("failed", { reason: "empty key" });
    const mods = parts.map((p) => p.toLowerCase());
    const init = {
      key,
      bubbles: true,
      cancelable: true,
      ctrlKey: mods.includes("ctrl") || mods.includes("control"),
      metaKey: mods.includes("meta") || mods.includes("cmd"),
      altKey: mods.includes("alt"),
      shiftKey: mods.includes("shift")
    };
    const target = document.activeElement ?? document.body;
    const code = KEY_CODES[key];
    const before = effect();
    const down = new KeyboardEvent("keydown", { ...init, keyCode: code });
    target.dispatchEvent(down);
    if (key.length === 1)
      target.dispatchEvent(new KeyboardEvent("keypress", init));
    target.dispatchEvent(new KeyboardEvent("keyup", init));
    if (key === "Enter" && !down.defaultPrevented && target instanceof HTMLInputElement) {
      target.form?.requestSubmit();
    }
    const after = effect();
    return done(JSON.stringify(before) === JSON.stringify(after) ? "unchanged" : "ok");
  }
  function drag(fromRef, toRef) {
    const from = resolve(fromRef);
    const to = resolve(toRef);
    if (!from || !to)
      return done("stale_ref");
    const a = from.getBoundingClientRect();
    const b = to.getBoundingClientRect();
    const at = (r) => ({ clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, bubbles: true, cancelable: true });
    const transfer = new DataTransfer;
    from.dispatchEvent(new PointerEvent("pointerdown", at(a)));
    from.dispatchEvent(new MouseEvent("mousedown", at(a)));
    from.dispatchEvent(new DragEvent("dragstart", { ...at(a), dataTransfer: transfer }));
    to.dispatchEvent(new PointerEvent("pointermove", at(b)));
    to.dispatchEvent(new MouseEvent("mousemove", at(b)));
    to.dispatchEvent(new DragEvent("dragover", { ...at(b), dataTransfer: transfer }));
    to.dispatchEvent(new DragEvent("drop", { ...at(b), dataTransfer: transfer }));
    to.dispatchEvent(new PointerEvent("pointerup", at(b)));
    to.dispatchEvent(new MouseEvent("mouseup", at(b)));
    from.dispatchEvent(new DragEvent("dragend", { ...at(b), dataTransfer: transfer }));
    return done("ok");
  }
  function waitFor(text, timeoutMs) {
    const needle = text.trim().toLowerCase();
    const limit = Math.min(Math.max(timeoutMs, 200), 20000);
    return new Promise((resolveReply) => {
      const started = Date.now();
      let lastMutation = Date.now();
      const observer = new MutationObserver(() => {
        lastMutation = Date.now();
      });
      observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
      const tick = () => {
        const present = needle ? (document.body?.innerText || "").toLowerCase().includes(needle) : Date.now() - lastMutation > 300;
        if (present || Date.now() - started > limit) {
          observer.disconnect();
          resolveReply(done(present ? "ok" : "timeout"));
          return;
        }
        window.setTimeout(tick, 100);
      };
      tick();
    });
  }

  // src/hud.ts
  var HUD_ROOT_ID = "__kk_gaze_hud";
  var measuredOrigin = { x: 0, y: 0, valid: false };
  var pendingAnchor = null;
  var hudContainer = null;
  var hudBox = null;
  var hudBadge = null;
  var lastHudTickMs = 0;
  if (typeof window !== "undefined") {
    window.addEventListener("mousemove", (ev) => {
      const now = performance.now();
      if (pendingAnchor && now - pendingAnchor.ts <= 300) {
        measuredOrigin = {
          x: pendingAnchor.gx - ev.clientX,
          y: pendingAnchor.gy - ev.clientY,
          valid: true
        };
        pendingAnchor = null;
      }
    }, { capture: true, passive: true });
    window.addEventListener("resize", () => {
      measuredOrigin.valid = false;
    });
    window.addEventListener("blur", () => hideHUD());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden)
        hideHUD();
    });
  }
  function setPointerAnchor(globalX, globalY) {
    pendingAnchor = { gx: globalX, gy: globalY, ts: performance.now() };
  }
  function screenToViewportExact(screenX, screenY, monX = 0, monY = 0, monW = 0, monH = 0) {
    if (measuredOrigin.valid) {
      return { vx: screenX - measuredOrigin.x, vy: screenY - measuredOrigin.y };
    }
    const win = window;
    if (typeof win.mozInnerScreenX === "number" && typeof win.mozInnerScreenY === "number") {
      let originX = win.mozInnerScreenX;
      let originY = win.mozInnerScreenY;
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
  function ensureHUD() {
    if (hudContainer && document.documentElement.contains(hudContainer))
      return;
    hudContainer = document.createElement("div");
    hudContainer.id = HUD_ROOT_ID;
    Object.assign(hudContainer.style, {
      position: "fixed",
      inset: "0",
      pointerEvents: "none",
      zIndex: "2147483647",
      overflow: "hidden"
    });
    hudBox = document.createElement("div");
    Object.assign(hudBox.style, {
      position: "fixed",
      border: "2px solid rgba(50, 240, 130, 0.85)",
      backgroundColor: "rgba(50, 240, 130, 0.08)",
      borderRadius: "8px",
      boxShadow: "0 0 12px rgba(50, 240, 130, 0.35)",
      transition: "all 65ms ease-out",
      display: "none",
      pointerEvents: "none"
    });
    hudBadge = document.createElement("div");
    Object.assign(hudBadge.style, {
      position: "fixed",
      backgroundColor: "rgba(15, 18, 24, 0.92)",
      color: "#50fa7b",
      border: "1px solid rgba(80, 250, 123, 0.6)",
      borderRadius: "5px",
      padding: "2px 7px",
      fontSize: "11px",
      fontFamily: "system-ui, sans-serif",
      fontWeight: "600",
      whiteSpace: "nowrap",
      display: "none",
      pointerEvents: "none",
      boxShadow: "0 2px 6px rgba(0,0,0,0.4)"
    });
    hudContainer.appendChild(hudBox);
    hudContainer.appendChild(hudBadge);
    document.documentElement.appendChild(hudContainer);
  }
  function hideHUD() {
    if (hudBox)
      hudBox.style.display = "none";
    if (hudBadge)
      hudBadge.style.display = "none";
  }
  function updateMagneticHUD(gazeScreenX, gazeScreenY, monX = 0, monY = 0, monW = 0, monH = 0) {
    const now = performance.now();
    if (now - lastHudTickMs < 40)
      return;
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
    let bestEl = null;
    let bestRect = null;
    let bestLabel = "";
    let bestDist = Infinity;
    for (const cand of candidates) {
      const el = getRegisteredElement(cand.dom_id);
      if (!el)
        continue;
      const r = isVisible(el);
      if (!r)
        continue;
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
    if (!hudBox || !hudBadge)
      return;
    hudBox.style.display = "block";
    hudBox.style.left = `${bestRect.left - 3}px`;
    hudBox.style.top = `${bestRect.top - 3}px`;
    hudBox.style.width = `${bestRect.width + 6}px`;
    hudBox.style.height = `${bestRect.height + 6}px`;
    const badgeText = (bestLabel || bestEl.tagName.toLowerCase()).slice(0, 34);
    hudBadge.textContent = badgeText;
    hudBadge.style.display = "block";
    hudBadge.style.left = `${Math.max(6, Math.min(window.innerWidth - 180, bestRect.left))}px`;
    hudBadge.style.top = `${bestRect.top > 28 ? bestRect.top - 24 : bestRect.top + bestRect.height + 6}px`;
  }
  function flashClickRipple(domId) {
    const el = getRegisteredElement(domId);
    if (!el)
      return;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2)
      return;
    const ripple = document.createElement("div");
    Object.assign(ripple.style, {
      position: "fixed",
      left: `${r.left - 4}px`,
      top: `${r.top - 4}px`,
      width: `${r.width + 8}px`,
      height: `${r.height + 8}px`,
      border: "2px solid #50fa7b",
      backgroundColor: "rgba(80, 250, 123, 0.22)",
      borderRadius: "8px",
      pointerEvents: "none",
      zIndex: "2147483647",
      transition: "opacity 280ms ease-out, transform 280ms ease-out"
    });
    document.documentElement.appendChild(ripple);
    requestAnimationFrame(() => {
      ripple.style.opacity = "0";
      ripple.style.transform = "scale(1.06)";
    });
    setTimeout(() => ripple.remove(), 300);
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
        flashClickRipple(msg.dom_id);
        sendResponse(clickLike(msg.dom_id, msg.action, msg.text ?? "", Boolean(msg.press_enter)));
        return true;
      }
      case "snapshot":
        sendResponse(snapshot(msg.max_items ?? 120));
        return true;
      case "read_text":
        sendResponse(readText(msg.ref));
        return true;
      case "find":
        sendResponse(find(msg.query));
        return true;
      case "scroll_to":
        sendResponse(scrollTo(msg.ref));
        return true;
      case "scroll_by":
        sendResponse(scrollBy(msg.dy));
        return true;
      case "select_option":
        sendResponse(selectOption(msg.ref, msg.option));
        return true;
      case "set_checked":
        sendResponse(setChecked(msg.ref, msg.checked ?? true));
        return true;
      case "press_key":
        sendResponse(pressKey(msg.key));
        return true;
      case "drag":
        sendResponse(drag(msg.from_ref, msg.to_ref));
        return true;
      case "wait_for":
        waitFor(msg.text ?? "", msg.timeout_ms ?? 5000).then(sendResponse);
        return true;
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
        updateMagneticHUD(msg.gaze_x, msg.gaze_y, msg.mon_x ?? 0, msg.mon_y ?? 0, msg.mon_w ?? 0, msg.mon_h ?? 0);
        sendResponse({ ok: true });
        return true;
      case "pointer_anchor":
        setPointerAnchor(msg.global_x, msg.global_y);
        sendResponse({ ok: true });
        return true;
      default:
        return false;
    }
  });
  window.addEventListener("pagehide", () => {
    stopContinuousScroll();
    hideHUD();
  });
})();
