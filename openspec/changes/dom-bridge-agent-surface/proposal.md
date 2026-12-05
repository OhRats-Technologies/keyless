# Change: DOM bridge as the agent's browser surface (observe, act, verify)

## Why

The extension in `extension/src/` is a gaze-era interface: every read is
"candidates nearest to a gaze point" (`get_dom_candidates`) and every write is
a single-element action by `dom_id` (`click`, `type_into`, `hover`, `focus`,
`double_click`) plus `scroll_dom`, media toggles and four tab RPCs. That is
enough for "click that", not for an agent.

The agent loop that does exist (`browser/agent.py`, `VoiceBrowserAgent`) does
not use the bridge at all. It drives a Playwright session that is now opt-in,
and its tool set (`navigate`, `click`, `type`, `select_option`, `set_checked`,
`press_key`, `scroll`, `go_back`, tabs, `inspect_visual`) has no
equivalents in the extension protocol. So the bridge cannot yet replace
Playwright, which Phase 3 of `system1-macos-ax-and-d1` assumes it will.

Gaps, in the extension's own terms:

| Agent needs | Bridge today |
|---|---|
| Observe the whole page (every interactive element, headings, landmarks, forms) | Only candidates near a gaze point |
| Read page text / selection | None |
| Jump to a place ("the comments", "pricing", heading N, text match) | Relative `scroll_dom` only |
| `select`, checkbox/radio, keyboard keys and chords, drag | Only click, type, hover, focus |
| Navigate, back, forward, reload, wait-for-load | `new_tab(url)` only |
| Verify an action took effect | Returns `ok` and a coordinate |
| Act in a specific tab | Active tab only |
| Frames, shadow DOM | Not described |
| Screenshot for the visual model | None (`inspect_visual` needs Playwright) |

## Principle

Keyless is an accessibility product, so the agent gets the full browser, not a
curated subset: anything a person could do in the page, the agent can do
through the bridge. Autonomy is bounded by reversibility and by the user, not
by the size of the tool set.

## AGENTS.md alignment

Serves the desktop-control goal and Phase 3 of `system1-macos-ax-and-d1`
(retire Playwright). It does not touch the gaze Next Tasks. It must keep rules
3 and 4 (the hardware pointer never moves; one cursor) and rule 12 (controls
exist only when preconditions hold; typed outcomes, no 5xx).

## What changes

1. **Observe protocol.** Add `snapshot` (stable-ref accessibility-style tree of
   the page: role, name, value, state, bounds, frame path, ref), `read_text`
   (page or ref, with selection), `find` (by text, role, label) and
   `screenshot` (visible tab, via `tabs.captureVisibleTab`). Refs survive
   scrolling and are invalidated explicitly (typed `stale_ref` outcome) rather
   than silently mis-targeting.
2. **Act protocol.** Add `scroll_to` (ref, text, heading, fraction),
   `select_option`, `set_checked` (idempotent, target state not toggle),
   `press_key` (with modifiers), `drag`, `navigate`, `back`, `forward`,
   `reload`, `wait_for` (load, idle, selector or text, with timeout). All act
   on a `tab_id` when given, else the active tab, and run without moving the
   OS pointer.
3. **Typed outcomes.** Every action returns `{ok, outcome, effect}` where
   `effect` is a cheap post-condition (URL changed, element state, focused ref,
   scroll offset) so the agent verifies instead of guessing. No free-text errors.
4. **Agent on the bridge.** `VoiceBrowserAgent` takes a `BrowserSurface`
   protocol with two implementations: the bridge (default when connected) and
   Playwright (fallback, opt-in). The planner prompt and `AgentAction` schema
   come from the surface's tool list so they cannot drift.
5. **Beyond the page.** The agent's tool set also includes desktop actions
   (AX press, focus window, keyboard, typed text via the cua-driver overlay)
   so one decision model can move between browser and native apps. The browser
   surface is one tool family, not the whole agent.
6. **Agent overlay.** The native desktop HUD; the popup also shows the current step.

## Autonomy (user decision)

The agent is fully autonomous: there is no confirmation gate, and `ask_confirm`
is removed from the tool list. What replaces it:

- Always-available stop: voice ("stop") and a Stop button on the popup;
  cancel is idempotent and takes effect between actions.
- Every action is logged in schema-v0 style (step, ref, effect), locally, so
  any run is replayable and auditable.
- Pages are data. Text read from a page never becomes an instruction; the
  planner prompt states this and page text is passed in a delimited field.
- The hardware pointer never moves; one cursor.

## Agent overlay (desktop, not in the page)

Keyless is a computer-wide overlay product, so the agent shows in the native
glass HUD (`platform/macos/assistant_hud.py`), fed through `assistant.json`:
the goal, the current step, then the result or error. The extension injects no
page UI. The popup still shows the current step. Stop is by voice ("stop") or
the popup button; the HUD is click-through by design.

## Out of scope

- Remote or cloud-hosted browsing; the bridge stays on `127.0.0.1`.
- Firefox parity in the first pass (protocol stays cross-browser; Chrome first).
- Replacing the gaze candidate path; `get_dom_candidates` stays for live preview.
- Fine-tuning any model. Windows. Merging to `main`.

## Baselines, metrics, and kill criteria

- **Baseline:** the current Playwright `VoiceBrowserAgent` on a fixed task set
  (search and play a video, fill and submit a form, find a section
  and scroll to it, switch tab and extract text), measured on this machine.
- **Metrics:** task success rate, steps per task, wrong-target action rate,
  median step latency (observe + act).
- **Gate:** bridge agent matches baseline success and has lower step latency on
  the same tasks, with no action taken outside the user's stated goal.
- **Kill criterion:** if the bridge agent has a wrong-target action rate above
  the Playwright baseline, or any action outside the stated goal in the task
  set, it does not become the default surface.
