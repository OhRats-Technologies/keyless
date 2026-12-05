# Targeting & System-1 Routing Delta Spec

## ADDED Requirements

### Requirement: Native macOS Accessibility Bridge
On macOS when Accessibility permission is granted, `desktop_bridge()` SHALL return a live `MacOSDesktopAccessibilityBridge` backed by `AXUIElement`.

#### Scenario: Active window inspection
- WHEN `get_active_window_info()` is called on macOS
- THEN it returns `(app_name, window_title)` for the frontmost application without crashing if no window is focused.

#### Scenario: Active window node scan
- WHEN `scan_active_window(max_nodes=160)` is called on a focused macOS window
- THEN it returns accessible UI nodes with exact screen-coordinate bounding boxes (`cx`, `cy`, `w`, `h`), role, title/description, and stable `node_id` within 50 ms.

#### Scenario: Direct element invocation
- WHEN `invoke(node_id, action="click")` is called for a scanned node
- THEN it invokes `AXPress` on the underlying `AXUIElement` and returns `True` on success or `False` if the element is stale/unsupported.

#### Scenario: Graceful fallback when Accessibility is denied
- WHEN Accessibility permission is not granted on macOS
- THEN `bridge.available` is `False` and `scan_active_window()` returns `[]` without raising.

### Requirement: System-1 Decision Gate (Phase 2)
When `d1-2B` System-1 is enabled, voice routing SHALL evaluate `is_command` (`noul`) and `intent` (`choice`) in a single zero-output-token forward pass before invoking any generative System-2 LLM.

#### Scenario: Casual speech rejection
- WHEN `is_command` probability is below the calibrated threshold (default 0.85)
- THEN the utterance is ignored without executing any pointer, keyboard, or System-2 LLM action.
