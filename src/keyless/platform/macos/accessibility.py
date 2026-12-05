"""Native macOS Accessibility (AXUIElement) bridge via ctypes + AppKit.

Provides exact screen-coordinate UI element bounding boxes, roles, labels,
direct ``AXPress`` invocation, active-window metadata, and app focusing on
macOS without any extra pyobjc bindings.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from keyless.platform.macos.permissions import _ax_trusted

logger = logging.getLogger(__name__)

# CoreFoundation / AX constants
_K_CF_STRING_ENCODING_UTF8 = 0x08000100
_K_AX_ERROR_SUCCESS = 0
_K_AX_VALUE_CGPOINT = 1
_K_AX_VALUE_CGSIZE = 2

# Map macOS AXRole strings to the normalized cross-platform role vocabulary.
_AX_ROLE_MAP = {
    "AXButton": "push button",
    "AXPopUpButton": "combo box",
    "AXMenuButton": "push button",
    "AXCheckBox": "check box",
    "AXRadioButton": "radio button",
    "AXSwitch": "toggle button",
    "AXMenuItem": "menu item",
    "AXMenuBarItem": "menu item",
    "AXTab": "page tab",
    "AXTabGroup": "page tab",
    "AXComboBox": "combo box",
    "AXTextField": "text",
    "AXTextArea": "text",
    "AXSearchField": "text",
    "AXLink": "link",
    "AXRow": "list item",
    "AXCell": "list item",
    "AXOutlineRow": "tree item",
    "AXSlider": "slider",
    "AXStaticText": "static text",
    "AXImage": "icon",
    "AXToolbar": "toolbar",
    "AXGroup": "group",
}

_INTERACTIVE_ROLES = frozenset({
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "menu item",
    "page tab",
    "combo box",
    "text",
    "link",
    "list item",
    "tree item",
    "slider",
    "icon",
})

_EDITABLE_ROLES = frozenset({"text", "combo box"})


@dataclass
class MacAccessibleNode:
    """Interactive widget discovered via macOS AXUIElement."""

    node_id: str
    role: str
    name: str
    description: str
    cx: int
    cy: int
    w: int
    h: int
    is_editable: bool = False
    is_clickable: bool = True
    aliases: list[str] = field(default_factory=list)
    ordinal: int = 0


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _AXBackend:
    """Thin ctypes wrapper around ApplicationServices + CoreFoundation."""

    def __init__(self) -> None:
        app_path = (
            ctypes.util.find_library("ApplicationServices")
            or "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        cf_path = (
            ctypes.util.find_library("CoreFoundation")
            or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        self.ax = ctypes.CDLL(app_path)
        self.cf = ctypes.CDLL(cf_path)
        self._bind()
        self._str_type_id = int(self.cf.CFStringGetTypeID())
        self._arr_type_id = int(self.cf.CFArrayGetTypeID())
        self._ax_val_type_id = int(self.ax.AXValueGetTypeID())
        self._cf_true = ctypes.c_void_p.in_dll(self.cf, "kCFBooleanTrue").value
        self._attr_cache: dict[str, int] = {}

    def _bind(self) -> None:
        cf, ax = self.cf, self.ax
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        cf.CFRetain.argtypes = [ctypes.c_void_p]
        cf.CFRetain.restype = ctypes.c_void_p
        cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFStringGetTypeID.argtypes = []
        cf.CFStringGetTypeID.restype = ctypes.c_ulong
        cf.CFArrayGetTypeID.argtypes = []
        cf.CFArrayGetTypeID.restype = ctypes.c_ulong
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
        cf.CFStringGetLength.restype = ctypes.c_long
        cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
        cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p

        ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
        ax.AXUIElementCreateApplication.restype = ctypes.c_void_p
        ax.AXUIElementCopyAttributeValue.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementSetAttributeValue.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        ax.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        ax.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        ax.AXUIElementPerformAction.restype = ctypes.c_int32
        ax.AXValueGetTypeID.argtypes = []
        ax.AXValueGetTypeID.restype = ctypes.c_ulong
        ax.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p]
        ax.AXValueGetValue.restype = ctypes.c_bool
        if hasattr(ax, "AXUIElementSetMessagingTimeout"):
            ax.AXUIElementSetMessagingTimeout.argtypes = [ctypes.c_void_p, ctypes.c_float]
            ax.AXUIElementSetMessagingTimeout.restype = ctypes.c_int32

    def cfstr(self, text: str) -> int:
        cached = self._attr_cache.get(text)
        if cached is not None:
            return cached
        ref = self.cf.CFStringCreateWithCString(None, text.encode("utf-8"), _K_CF_STRING_ENCODING_UTF8)
        if not ref:
            raise OSError(f"CFStringCreateWithCString failed for {text!r}")
        self._attr_cache[text] = int(ref)
        return int(ref)

    def release(self, ref: int | None) -> None:
        if ref:
            self.cf.CFRelease(ctypes.c_void_p(ref))

    def retain(self, ref: int) -> int:
        return int(self.cf.CFRetain(ctypes.c_void_p(ref)))

    def copy_attr(self, element: int, name: str) -> int | None:
        out = ctypes.c_void_p()
        err = self.ax.AXUIElementCopyAttributeValue(
            ctypes.c_void_p(element),
            ctypes.c_void_p(self.cfstr(name)),
            ctypes.byref(out),
        )
        if err != _K_AX_ERROR_SUCCESS or not out.value:
            return None
        return int(out.value)

    def get_string(self, element: int, name: str) -> str:
        ref = self.copy_attr(element, name)
        if ref is None:
            return ""
        try:
            if int(self.cf.CFGetTypeID(ctypes.c_void_p(ref))) != self._str_type_id:
                return ""
            length = int(self.cf.CFStringGetLength(ctypes.c_void_p(ref)))
            if length <= 0:
                return ""
            max_bytes = int(
                self.cf.CFStringGetMaximumSizeForEncoding(length, _K_CF_STRING_ENCODING_UTF8)
            ) + 1
            buf = ctypes.create_string_buffer(max_bytes)
            ok = self.cf.CFStringGetCString(
                ctypes.c_void_p(ref), buf, max_bytes, _K_CF_STRING_ENCODING_UTF8
            )
            return buf.value.decode("utf-8", errors="replace").strip() if ok else ""
        finally:
            self.release(ref)

    def get_frame(self, element: int) -> tuple[int, int, int, int] | None:
        pos_ref = self.copy_attr(element, "AXPosition")
        size_ref = self.copy_attr(element, "AXSize")
        try:
            if pos_ref is None or size_ref is None:
                return None
            if (
                int(self.cf.CFGetTypeID(ctypes.c_void_p(pos_ref))) != self._ax_val_type_id
                or int(self.cf.CFGetTypeID(ctypes.c_void_p(size_ref))) != self._ax_val_type_id
            ):
                return None
            pt = _CGPoint()
            sz = _CGSize()
            if not self.ax.AXValueGetValue(
                ctypes.c_void_p(pos_ref), _K_AX_VALUE_CGPOINT, ctypes.byref(pt)
            ):
                return None
            if not self.ax.AXValueGetValue(
                ctypes.c_void_p(size_ref), _K_AX_VALUE_CGSIZE, ctypes.byref(sz)
            ):
                return None
            w, h = int(round(sz.width)), int(round(sz.height))
            if w <= 1 or h <= 1:
                return None
            return int(round(pt.x)), int(round(pt.y)), w, h
        finally:
            self.release(pos_ref)
            self.release(size_ref)

    def get_children(self, element: int, *, limit: int = 80) -> list[int]:
        arr_ref = self.copy_attr(element, "AXChildren")
        if arr_ref is None:
            return []
        out: list[int] = []
        try:
            if int(self.cf.CFGetTypeID(ctypes.c_void_p(arr_ref))) != self._arr_type_id:
                return []
            count = min(int(self.cf.CFArrayGetCount(ctypes.c_void_p(arr_ref))), limit)
            for idx in range(count):
                child = self.cf.CFArrayGetValueAtIndex(ctypes.c_void_p(arr_ref), idx)
                if child:
                    out.append(self.retain(int(child)))
            return out
        finally:
            self.release(arr_ref)

    def enable_manual_accessibility(self, app_ref: int) -> None:
        """Unlock web/Electron accessibility trees (Chrome, VS Code, Slack)."""
        for attr in ("AXEnhancedUserInterface", "AXManualAccessibility"):
            try:
                self.ax.AXUIElementSetAttributeValue(
                    ctypes.c_void_p(app_ref),
                    ctypes.c_void_p(self.cfstr(attr)),
                    ctypes.c_void_p(self._cf_true),
                )
            except Exception:
                pass

    def perform_action(self, element: int, action_name: str) -> bool:
        err = self.ax.AXUIElementPerformAction(
            ctypes.c_void_p(element), ctypes.c_void_p(self.cfstr(action_name))
        )
        return err == _K_AX_ERROR_SUCCESS


def _frontmost_app() -> tuple[int, str] | None:
    try:
        from AppKit import NSWorkspace  # type: ignore[import-not-found]

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return None
        pid = int(app.processIdentifier())
        name = str(app.localizedName() or "").strip()
        return pid, name
    except Exception:
        return None


def _normalize_role(ax_role: str) -> str:
    if ax_role in _AX_ROLE_MAP:
        return _AX_ROLE_MAP[ax_role]
    if ax_role.startswith("AX"):
        return ax_role[2:].lower()
    return ax_role.lower()


def _node_label(backend: _AXBackend, element: int, role: str) -> tuple[str, str]:
    title = backend.get_string(element, "AXTitle")
    desc = backend.get_string(element, "AXDescription")
    help_text = backend.get_string(element, "AXHelp")
    value = backend.get_string(element, "AXValue") if role in ("static text", "text", "push button") else ""
    name = title or desc or value or help_text
    secondary = desc if desc and desc != name else (help_text if help_text != name else "")
    return name[:160], secondary[:160]


class MacOSDesktopAccessibilityBridge:
    """AXUIElement bridge for inspecting and invoking native macOS UI widgets."""

    def __init__(self, *, backend: _AXBackend | None = None) -> None:
        self._backend: _AXBackend | None = backend
        if self._backend is None and sys.platform == "darwin":
            try:
                self._backend = _AXBackend()
            except Exception as exc:
                logger.warning("macOS AX backend failed to load: %s", exc)
                self._backend = None
        self._cached_refs: dict[str, int] = {}
        self._enhanced_pids: set[int] = set()

    @property
    def available(self) -> bool:
        if self._backend is None or sys.platform != "darwin":
            return False
        return _ax_trusted(prompt=False) is True

    def _clear_cache(self) -> None:
        if self._backend is not None:
            for ref in self._cached_refs.values():
                self._backend.release(ref)
        self._cached_refs.clear()

    def _focused_window_ref(self, pid: int) -> tuple[int, int | None]:
        assert self._backend is not None
        app_ref = int(self._backend.ax.AXUIElementCreateApplication(pid))
        if hasattr(self._backend.ax, "AXUIElementSetMessagingTimeout"):
            try:
                self._backend.ax.AXUIElementSetMessagingTimeout(ctypes.c_void_p(app_ref), 0.15)
            except Exception:
                pass
        if pid not in self._enhanced_pids:
            self._backend.enable_manual_accessibility(app_ref)
            self._enhanced_pids.add(pid)
        win_ref = self._backend.copy_attr(app_ref, "AXFocusedWindow")
        if win_ref is None:
            win_ref = self._backend.copy_attr(app_ref, "AXMainWindow")
        return app_ref, win_ref

    def get_active_window_info(self) -> tuple[str, str]:
        front = _frontmost_app()
        if front is None:
            return "", ""
        pid, app_name = front
        if not self.available or self._backend is None:
            return app_name, ""
        app_ref, win_ref = self._focused_window_ref(pid)
        try:
            title = self._backend.get_string(win_ref, "AXTitle") if win_ref else ""
            return app_name, title
        finally:
            self._backend.release(win_ref)
            self._backend.release(app_ref)

    def get_active_window_rect(self) -> tuple[int, int, int, int] | None:
        front = _frontmost_app()
        if front is None or not self.available or self._backend is None:
            return None
        pid, _ = front
        app_ref, win_ref = self._focused_window_ref(pid)
        try:
            if win_ref is None:
                return None
            return self._backend.get_frame(win_ref)
        finally:
            self._backend.release(win_ref)
            self._backend.release(app_ref)

    def scan_active_window(
        self,
        max_nodes: int = 240,
        max_depth: int = 30,
        budget_ms: float = 150.0,
    ) -> list[MacAccessibleNode]:
        if not self.available or self._backend is None:
            return []
        front = _frontmost_app()
        if front is None:
            return []
        pid, _app_name = front
        self._clear_cache()

        app_ref, win_ref = self._focused_window_ref(pid)
        if win_ref is None:
            self._backend.release(app_ref)
            return []

        win_frame = self._backend.get_frame(win_ref)
        deadline = time.monotonic() + (budget_ms / 1000.0)
        nodes: list[MacAccessibleNode] = []
        queue: deque[tuple[int, int]] = deque([(win_ref, 0)])
        visited = 0
        max_visits = max_nodes * 10

        try:
            while queue and len(nodes) < max_nodes and visited < max_visits:
                if time.monotonic() >= deadline:
                    break
                elem, depth = queue.popleft()
                visited += 1
                keep_ref = False
                try:
                    ax_role = self._backend.get_string(elem, "AXRole")
                    role = _normalize_role(ax_role)
                    if role in _INTERACTIVE_ROLES:
                        frame = self._backend.get_frame(elem)
                        if frame is not None:
                            x, y, w, h = frame
                            cx = x + w // 2
                            cy = y + h // 2
                            if win_frame is not None:
                                wx, wy, ww, wh = win_frame
                                if not (wx - 8 <= cx <= wx + ww + 8 and wy - 8 <= cy <= wy + wh + 8):
                                    frame = None
                        if frame is not None:
                            x, y, w, h = frame
                            name, desc = _node_label(self._backend, elem, role)
                            if name or desc or role in _EDITABLE_ROLES:
                                node_id = f"ax-{len(nodes) + 1}"
                                aliases = [a.lower() for a in (name, desc) if a]
                                nodes.append(
                                    MacAccessibleNode(
                                        node_id=node_id,
                                        role=role,
                                        name=name,
                                        description=desc,
                                        cx=x + w // 2,
                                        cy=y + h // 2,
                                        w=w,
                                        h=h,
                                        is_editable=role in _EDITABLE_ROLES,
                                        is_clickable=True,
                                        aliases=aliases,
                                        ordinal=len(nodes) + 1,
                                    )
                                )
                                self._cached_refs[node_id] = elem
                                keep_ref = True
                    if depth < max_depth:
                        children = self._backend.get_children(elem)
                        if ax_role in ("AXWebArea", "AXWindow") and len(children) > 4:
                            # Web apps append open dropdowns/modals (CDK overlays, React portals)
                            # as the last children of AXWebArea/AXWindow; visit tail overlays first.
                            head, tail = children[:-4], children[-4:]
                            for child in reversed(tail):
                                queue.appendleft((child, depth + 1))
                            for child in head:
                                queue.append((child, depth + 1))
                        else:
                            for child in children:
                                queue.append((child, depth + 1))
                finally:
                    if not keep_ref:
                        self._backend.release(elem)
        finally:
            while queue:
                rem, _ = queue.popleft()
                self._backend.release(rem)
            self._backend.release(app_ref)
        return nodes

    def invoke(self, node_id: str, action: str = "click") -> bool:
        if not self.available or self._backend is None:
            return False
        ref = self._cached_refs.get(node_id)
        if ref is None:
            return False
        if action in ("click", "press"):
            return self._backend.perform_action(ref, "AXPress") or self._backend.perform_action(
                ref, "AXConfirm"
            )
        if action == "type":
            return self._backend.perform_action(ref, "AXPress")
        return False

    @staticmethod
    def _clean_app_query(app_query: str) -> str:
        import re

        aliases = {
            "chrome": "google chrome",
            "vscode": "visual studio code",
            "vs code": "visual studio code",
            "code": "visual studio code",
            "claw": "claude",
        }
        cleaned = re.sub(
            r"\s+(?:desktop|app|application|window)(?:\s+(?:app|application|window))*$",
            "",
            app_query.strip(),
            flags=re.IGNORECASE,
        ).strip()
        cleaned = re.sub(r"^(?:the)\s+", "", cleaned, flags=re.IGNORECASE).strip()
        return aliases.get(cleaned.lower(), cleaned.lower())

    @staticmethod
    def _find_installed_bundle(target: str) -> str | None:
        from pathlib import Path
        from rapidfuzz import fuzz

        roots = (
            Path("/Applications"),
            Path("/System/Applications"),
            Path("/System/Applications/Utilities"),
            Path.home() / "Applications",
        )
        bundles: list[tuple[str, str]] = []
        for root in roots:
            if not root.is_dir():
                continue
            try:
                for entry in root.iterdir():
                    if entry.suffix == ".app":
                        bundles.append((entry.stem.lower(), str(entry)))
            except OSError:
                continue
        if not bundles:
            return None

        # 1. Exact stem match
        for stem, path in bundles:
            if stem == target:
                return path
        # 2. Prefix or whole-word match (e.g. "cluely" -> "Cluely (New)", "outlook" -> "Microsoft Outlook")
        for stem, path in bundles:
            if stem.startswith(target + " ") or stem.endswith(" " + target):
                return path
        # 3. High-confidence fuzzy match (handles minor ASR slips)
        best_path: str | None = None
        best_score = 0.0
        for stem, path in bundles:
            if len(target) >= 4 and target[0] == stem[0]:
                score = max(float(fuzz.ratio(target, stem)), float(fuzz.token_set_ratio(target, stem)))
                if score >= 82.0 and score > best_score:
                    best_score = score
                    best_path = path
        return best_path

    def focus_window(self, app_query: str) -> bool:
        target = self._clean_app_query(app_query)
        if not target:
            return False
        try:
            from AppKit import (  # type: ignore[import-not-found]
                NSApplicationActivateIgnoringOtherApps,
                NSWorkspace,
            )

            apps = NSWorkspace.sharedWorkspace().runningApplications()
            for app in apps:
                name = str(app.localizedName() or "").lower()
                bid = str(app.bundleIdentifier() or "").lower()
                if name == target or target in name or (len(target) >= 4 and target in bid):
                    return bool(app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps))
        except Exception:
            pass
        bundle_path = self._find_installed_bundle(target)
        try:
            import subprocess

            cmd = ["/usr/bin/open", bundle_path] if bundle_path else ["/usr/bin/open", "-a", target]
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            return res.returncode == 0
        except Exception:
            return False

    def close(self) -> None:
        self._clear_cache()


__all__ = ["MacAccessibleNode", "MacOSDesktopAccessibilityBridge"]
