"""JavaScript injected into the visible page by the Playwright session."""

from __future__ import annotations

import json

SNAPSHOT_JS = r"""
(maxItems) => {
  const SELECTOR = [
    "a[href]", "button", "input", "textarea", "select", "summary",
    "[role='button']", "[role='link']", "[role='textbox']", "[role='searchbox']",
    "[role='combobox']", "[role='tab']", "[role='menuitem']", "[role='option']",
    "[role='checkbox']", "[role='switch']", "[contenteditable='true']"
  ].join(",");

  document.querySelectorAll("[data-keyless-ref]").forEach(el => el.removeAttribute("data-keyless-ref"));

  function collect(root, out) {
    root.querySelectorAll(SELECTOR).forEach(n => out.push(n));
    root.querySelectorAll("*").forEach(el => {
      if (el.shadowRoot) collect(el.shadowRoot, out);
    });
  }

  const raw = [];
  collect(document, raw);
  const candidates = [];

  for (const el of raw) {
    if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;

    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) continue;
    if (r.bottom < -100 || r.top > window.innerHeight + 300) continue;

    const st = window.getComputedStyle(el);
    if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) < 0.05) continue;

    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute("role") || (tag === "a" ? "link" : tag)).toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    const associatedLabel = el.labels
      ? Array.from(el.labels).map(label => label.innerText || "").join(" ")
      : "";
    const labelledBy = (el.getAttribute("aria-labelledby") || "")
      .split(/\s+/).map(id => document.getElementById(id)?.innerText || "").join(" ");
    const aria = (
      el.getAttribute("aria-label") ||
      labelledBy ||
      associatedLabel ||
      el.getAttribute("placeholder") ||
      el.getAttribute("title") ||
      el.getAttribute("name") ||
      ""
    ).replace(/\s+/g, " ").trim();
    const text = (el.innerText || el.value || "").replace(/\s+/g, " ").trim().slice(0, 80);
    const label = (aria && text && aria.toLowerCase() !== text.toLowerCase())
      ? `${aria} (${text})`
      : (aria || text);

    if (!label && !["input", "textarea"].includes(tag) && role !== "textbox") continue;

    const inView = r.top >= 0 && r.bottom <= window.innerHeight;
    const isInput = ["input", "textarea"].includes(tag) || role === "textbox" || role === "searchbox" || role === "combobox";
    const isVideoTitle = el.id === "video-title" || el.id === "video-title-link";
    const prio = (isInput ? 0 : isVideoTitle ? 1 : inView ? 2 : 3);
    let state = "";
    let choices = "";
    if (el.matches("input[type=checkbox], input[type=radio]")) {
      state = el.checked ? "checked" : "not checked";
    } else if (el.matches("select")) {
      state = el.selectedOptions?.[0]?.label ? `selected: ${el.selectedOptions[0].label}` : "";
      choices = Array.from(el.options).slice(0, 10)
        .map(option => (option.label || option.textContent || "").trim())
        .filter(Boolean).join(", ").slice(0, 180);
    } else if (el.getAttribute("aria-checked") === "true") {
      state = "checked";
    } else if (el.getAttribute("aria-checked") === "false") {
      state = "not checked";
    }
    candidates.push({ el, prio, top: r.top, role: type ? `${role}:${type}` : role, label: label.slice(0, 95), in_view: inView, state, choices });
  }

  candidates.sort((a, b) => (a.prio - b.prio) || (a.top - b.top));
  const items = [];
  let idx = 1;
  for (const c of candidates) {
    if (items.length >= maxItems) break;
    const ref = `e${idx++}`;
    c.el.setAttribute("data-keyless-ref", ref);
    items.push({
      ref,
      role: c.role,
      label: c.label,
      in_view: c.in_view,
      state: c.state,
      choices: c.choices
    });
  }

  const bodyText = (document.body?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 1800);
  return {
    url: window.location.href,
    title: document.title,
    scroll_y: Math.round(window.scrollY),
    max_scroll: Math.max(0, Math.round(document.documentElement.scrollHeight - window.innerHeight)),
    items,
    text_excerpt: bodyText
  };
}
"""

GAZE_SCROLL_JS = r"""
({ gazeX, gazeY, winX, winY, direction, amountPx, continuous }) => {
  if (continuous === "faster" || continuous === "slower") {
    const curSpeed = window.__kkAutoScrollSpeed || 135;
    window.__kkAutoScrollSpeed = continuous === "faster"
      ? Math.min(600, Math.round(curSpeed * 1.45))
      : Math.max(40, Math.round(curSpeed * 0.65));
    return { ok: true, mode: continuous, speed: window.__kkAutoScrollSpeed };
  }

  if (window.__kkAutoScrollRAF) {
    cancelAnimationFrame(window.__kkAutoScrollRAF);
    window.__kkAutoScrollRAF = null;
  }
  if (continuous === "stop") return { ok: true, mode: "stopped" };

  const dpr = window.devicePixelRatio || 1;
  const topChrome = Math.max(0, window.outerHeight - window.innerHeight);
  const leftChrome = Math.max(0, Math.round((window.outerWidth - window.innerWidth) / 2));
  const baseWinX = (typeof winX === "number") ? winX : (window.screenX || 0);
  const baseWinY = (typeof winY === "number") ? winY : (window.screenY || 0);

  let vx = gazeX - (baseWinX + leftChrome);
  let vy = gazeY - (baseWinY + topChrome);
  if ((vx < -150 || vx > window.innerWidth + 150) && dpr > 1.05) {
    vx = (gazeX / dpr) - (baseWinX / dpr + leftChrome);
    vy = (gazeY / dpr) - (baseWinY / dpr + topChrome);
  }
  vx = Math.max(8, Math.min(window.innerWidth - 8, vx));
  vy = Math.max(8, Math.min(window.innerHeight - 8, vy));

  const isHoriz = direction === "left" || direction === "right";
  const dirSign = (direction === "up" || direction === "left" || direction === "top") ? -1 : 1;

  function canScroll(el, checkBounds) {
    if (!el || el === document.body || el === document.documentElement) return false;
    const tag = (el.tagName || "").toLowerCase();
    if ((tag === "input" || tag === "textarea" || el.isContentEditable) && el.clientHeight < 220) {
      return false;
    }
    const st = window.getComputedStyle(el);
    const ov = isHoriz ? st.overflowX : st.overflowY;
    if (ov !== "auto" && ov !== "scroll" && ov !== "overlay") return false;
    if (isHoriz) {
      if (el.scrollWidth <= el.clientWidth + 12) return false;
      if (checkBounds && dirSign < 0 && el.scrollLeft <= 1) return false;
      if (checkBounds && dirSign > 0 && el.scrollLeft + el.clientWidth >= el.scrollWidth - 2) return false;
      return true;
    }
    if (el.scrollHeight <= el.clientHeight + 12) return false;
    if (checkBounds && dirSign < 0 && el.scrollTop <= 1) return false;
    if (checkBounds && dirSign > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 2) return false;
    return true;
  }

  let target = null;
  const hitStack = document.elementsFromPoint(vx, vy);
  for (const checkBounds of [true, false]) {
    for (const node of hitStack) {
      let cur = node;
      while (cur && cur !== document.body && cur !== document.documentElement) {
        if (canScroll(cur, checkBounds)) { target = cur; break; }
        cur = cur.parentElement || (cur.getRootNode && cur.getRootNode().host) || null;
      }
      if (target) break;
    }
    if (target) break;
  }

  if (!target) {
    const root = document.scrollingElement || document.documentElement;
    if (!isHoriz && root && root.scrollHeight > window.innerHeight + 20) {
      target = root;
    } else {
      let bestArea = 0;
      for (const el of document.querySelectorAll("div, main, section, aside, ytd-app, pre")) {
        if (!canScroll(el, false)) continue;
        const r = el.getBoundingClientRect();
        const area = r.width * r.height;
        if (area > bestArea) { bestArea = area; target = el; }
      }
      target = target || root;
    }
  }

  // Subtle 250ms cyan border flash showing which pane your gaze selected
  const rect = (target === document.documentElement || target === document.scrollingElement)
    ? { left: 2, top: 2, width: window.innerWidth - 4, height: window.innerHeight - 4 }
    : target.getBoundingClientRect();
  const flash = document.createElement("div");
  Object.assign(flash.style, {
    position: "fixed",
    left: `${rect.left}px`, top: `${rect.top}px`,
    width: `${rect.width}px`, height: `${rect.height}px`,
    border: "2px solid rgba(0, 220, 255, 0.55)",
    borderRadius: "6px", pointerEvents: "none", zIndex: "2147483647",
    transition: "opacity 260ms ease-out"
  });
  document.documentElement.appendChild(flash);
  setTimeout(() => { flash.style.opacity = "0"; setTimeout(() => flash.remove(), 280); }, 90);

  if (continuous === "start") {
    let last = performance.now();
    window.__kkAutoScrollSpeed = window.__kkAutoScrollSpeed || 135;
    const step = (now) => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const speed = window.__kkAutoScrollSpeed || 135;
      if (target === document.documentElement || target === document.scrollingElement) {
        window.scrollBy(0, dirSign * speed * dt);
      } else {
        target.scrollTop += dirSign * speed * dt;
      }
      window.__kkAutoScrollRAF = requestAnimationFrame(step);
    };
    window.__kkAutoScrollRAF = requestAnimationFrame(step);
    return { ok: true, mode: "auto_scroll_started", tag: target.tagName };
  }

  if (direction === "top") {
    target.scrollTo({ top: 0, behavior: "smooth" });
    return { ok: true, tag: target.tagName, direction };
  }
  if (direction === "bottom") {
    target.scrollTo({ top: target.scrollHeight, behavior: "smooth" });
    return { ok: true, tag: target.tagName, direction };
  }

  const delta = Math.abs(amountPx || 520) * dirSign;
  if (isHoriz) target.scrollBy({ left: delta, behavior: "smooth" });
  else target.scrollBy({ top: delta, behavior: "smooth" });
  return { ok: true, tag: target.tagName, vx: Math.round(vx), vy: Math.round(vy), delta };
}
"""

INIT_JS = """
(() => {
  window.__kkLastFocusAt = document.hasFocus() ? Date.now() : 0;
  window.addEventListener("focus", () => { window.__kkLastFocusAt = Date.now(); }, true);
  window.addEventListener("pointerdown", () => { window.__kkLastFocusAt = Date.now(); }, true);
})();
"""

def split_view_js(act: str) -> str:
    return f"""(() => {{
          const win = Services.wm.getMostRecentBrowserWindow();
          if (!win || !win.gBrowser) return false;
          const gb = win.gBrowser;
          const act = {json.dumps(act)};
          if (act === "add") {{
            const cmd = win.document.getElementById("Browser:AddTabSplitView");
            if (!cmd) return false;
            cmd.doCommand();
            return Boolean(gb.activeSplitView);
          }}
          if (act === "separate") {{
            const cmd = win.document.getElementById("Browser:SeparateTabSplitView")
              || win.document.getElementById("splitViewCmd_separateTabs");
            if (!cmd) return false;
            cmd.doCommand();
            return true;
          }}
          if (act === "reverse") {{
            const cmd = win.document.getElementById("splitViewCmd_reverseTabs");
            if (!cmd) return false;
            cmd.doCommand();
            return true;
          }}
          const sv = gb.activeSplitView;
          if (!sv || !sv.tabs || sv.tabs.length < 2) return false;
          let targetTab = null;
          if (act === "left") targetTab = sv.tabs[0];
          else if (act === "right") targetTab = sv.tabs[1];
          else if (act === "switch") {{
            const idx = sv.tabs.indexOf(gb.selectedTab);
            targetTab = sv.tabs[idx === 0 ? 1 : 0];
          }}
          if (!targetTab) return false;
          gb.selectedTab = targetTab;
          if (gb.selectedBrowser) gb.selectedBrowser.focus();
          return true;
        }})()"""
