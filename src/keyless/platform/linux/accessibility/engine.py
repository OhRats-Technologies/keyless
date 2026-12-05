"""In-process AT-SPI2 engine (PyGObject ``gi.repository.Atspi``)."""

from __future__ import annotations

import logging
from typing import Any

from keyless.platform.linux.accessibility.model import (
    EDITABLE_ROLES,
    INTERACTIVE_ROLES,
    LIST_OR_MENU_ROLES,
    ORDINAL_WORDS,
    fuzzy_ratio,
    normalized_query,
)

logger = logging.getLogger(__name__)


class AtspiDirectEngine:
    """Reads and activates native widgets through AT-SPI2 in this process."""

    def __init__(self) -> None:
        import gi  # type: ignore

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # type: ignore

        # Best-effort enable toolkit accessibility. Never toggle
        # ScreenReaderEnabled: that launches GNOME's spoken screen reader.
        try:
            gi.require_version("Gio", "2.0")
            gi.require_version("GLib", "2.0")
            from gi.repository import Gio, GLib  # type: ignore

            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call_sync(
                "org.a11y.Bus",
                "/org/a11y/bus",
                "org.freedesktop.DBus.Properties",
                "Set",
                GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled", GLib.Variant("b", True))),
                None,
                Gio.DBusCallFlags.NONE,
                250,
                None,
            )
        except Exception:
            pass

        self._Atspi = Atspi
        Atspi.init()
        self._node_refs: dict[str, Any] = {}

    def _get_active_app_and_window(self) -> tuple[Any | None, Any | None, str, str]:
        Atspi = self._Atspi
        desktop = Atspi.get_desktop(0)
        if desktop is None:
            return None, None, "", ""

        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is None:
                continue
            app_name = app.get_name() or ""
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if win is None:
                    continue
                try:
                    states = win.get_state_set()
                    if states is not None and states.contains(Atspi.StateType.ACTIVE):
                        return app, win, app_name, (win.get_name() or "")
                except Exception:
                    continue
        return None, None, "", ""

    def get_active_window_info(self) -> dict[str, str]:
        _, _, app_name, win_title = self._get_active_app_and_window()
        return {"app_name": app_name, "window_title": win_title}

    def focus_window(self, target_query: str) -> bool:
        """Activate a top-level window matching an application name or window title."""
        query = normalized_query(target_query)
        if not query:
            return False

        desktop = self._Atspi.get_desktop(0)
        if desktop is None:
            return False

        best_window: Any | None = None
        best_score = 0.0
        for app_index in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(app_index)
            if app is None:
                continue
            app_name = str(app.get_name() or "").lower()
            for window_index in range(app.get_child_count()):
                window = app.get_child_at_index(window_index)
                if window is None:
                    continue
                try:
                    states = window.get_state_set()
                    if states is not None and not states.contains(self._Atspi.StateType.SHOWING):
                        continue
                except Exception:
                    continue
                title = str(window.get_name() or "").lower()
                labels = [label for label in (app_name, title) if label]
                score = max((fuzzy_ratio(query, label) for label in labels), default=0.0)
                if any(query in label for label in labels):
                    score = max(score, 95.0)
                if score > best_score:
                    best_score = score
                    best_window = window

        if best_window is None or best_score < 70.0:
            return False

        try:
            window_iface = best_window.get_window_iface()
            if window_iface is not None and window_iface.activate():
                return True
        except Exception:
            pass

        try:
            action_iface = best_window.get_action_iface()
            if action_iface is not None:
                for index in range(action_iface.get_n_actions()):
                    name = str(action_iface.get_action_name(index) or "").lower()
                    if name in ("activate", "raise", "focus") and action_iface.do_action(index):
                        return True
        except Exception:
            pass
        return False

    def scan_active_window(self, max_nodes: int = 160, max_depth: int = 14) -> list[dict[str, Any]]:
        Atspi = self._Atspi
        app, active_win, _, _ = self._get_active_app_and_window()
        if app is None or active_win is None:
            self._node_refs.clear()
            return []

        roots = [active_win]
        # Include showing popups, menus and dialogs owned by the active app.
        for j in range(app.get_child_count()):
            sibling = app.get_child_at_index(j)
            if sibling is None or sibling == active_win:
                continue
            try:
                states = sibling.get_state_set()
                if states is not None and states.contains(Atspi.StateType.SHOWING):
                    roots.append(sibling)
            except Exception:
                continue

        self._node_refs.clear()
        nodes: list[dict[str, Any]] = []
        ordinal_counter = 0
        seq = 0

        def walk(acc: Any, depth: int) -> None:
            nonlocal ordinal_counter, seq
            if len(nodes) >= max_nodes or depth > max_depth or acc is None:
                return

            try:
                states = acc.get_state_set()
                if states is not None:
                    if not states.contains(Atspi.StateType.VISIBLE) or not states.contains(
                        Atspi.StateType.SHOWING
                    ):
                        return
            except Exception:
                return

            role_name = ""
            try:
                role_name = (acc.get_role_name() or "").lower()
            except Exception:
                pass

            name = ""
            description = ""
            try:
                name = (acc.get_name() or "").strip()
            except Exception:
                pass
            try:
                description = (acc.get_description() or "").strip()
            except Exception:
                pass

            is_editable = role_name in EDITABLE_ROLES
            if states is not None and states.contains(Atspi.StateType.EDITABLE):
                is_editable = True

            has_action = False
            try:
                action_iface = acc.get_action_iface()
                has_action = action_iface is not None and action_iface.get_n_actions() > 0
            except Exception:
                pass

            if role_name in INTERACTIVE_ROLES or has_action or is_editable:
                try:
                    comp = acc.get_component_iface()
                    if comp is not None:
                        rect = comp.get_extents(Atspi.CoordType.SCREEN)
                        w, h = int(rect.width), int(rect.height)
                        if w > 4 and h > 4 and (name or description or is_editable):
                            cx = int(rect.x + w // 2)
                            cy = int(rect.y + h // 2)
                            seq += 1
                            node_id = f"atspi_{seq}"
                            aliases: list[str] = []
                            if name:
                                aliases.append(name.lower())
                            if description and description.lower() != name.lower():
                                aliases.append(description.lower())

                            ordinal = 0
                            if role_name in LIST_OR_MENU_ROLES and ordinal_counter < 12:
                                ordinal_counter += 1
                                ordinal = ordinal_counter
                                ord_word = ORDINAL_WORDS[ordinal - 1]
                                aliases.extend(
                                    [
                                        f"result {ordinal}",
                                        f"{ord_word} result",
                                        f"option {ordinal}",
                                        f"{ord_word} option",
                                        f"item {ordinal}",
                                        f"{ord_word} item",
                                        str(ordinal),
                                    ]
                                )

                            self._node_refs[node_id] = acc
                            nodes.append(
                                {
                                    "node_id": node_id,
                                    "role": role_name,
                                    "name": name,
                                    "description": description,
                                    "cx": cx,
                                    "cy": cy,
                                    "w": w,
                                    "h": h,
                                    "is_editable": is_editable,
                                    "is_clickable": bool(has_action or role_name in INTERACTIVE_ROLES),
                                    "aliases": aliases,
                                    "ordinal": ordinal,
                                }
                            )
                except Exception:
                    pass

            try:
                child_count = min(acc.get_child_count(), 120)
                for idx in range(child_count):
                    if len(nodes) >= max_nodes:
                        break
                    walk(acc.get_child_at_index(idx), depth + 1)
            except Exception:
                pass

        for root in roots:
            walk(root, 0)
            if len(nodes) >= max_nodes:
                break

        return nodes

    def invoke(self, node_id: str, action: str = "click") -> dict[str, Any]:
        acc = self._node_refs.get(node_id)
        if acc is None:
            return {"ok": False, "invoked": False}

        if action == "type":
            try:
                comp = acc.get_component_iface()
                if comp is not None:
                    comp.grab_focus()
                    return {"ok": True, "invoked": False}
            except Exception:
                pass
            return {"ok": True, "invoked": False}

        try:
            action_iface = acc.get_action_iface()
            if action_iface is not None and action_iface.get_n_actions() > 0:
                if action_iface.do_action(0):
                    return {"ok": True, "invoked": True}
        except Exception:
            pass

        try:
            comp = acc.get_component_iface()
            if comp is not None:
                comp.grab_focus()
        except Exception:
            pass
        return {"ok": True, "invoked": False}


__all__ = ["AtspiDirectEngine"]
