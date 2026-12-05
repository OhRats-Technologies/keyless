# Browser Agent Surface Delta Spec

## ADDED Requirements

### Requirement: Whole-page observation
The bridge SHALL return a snapshot of the active tab's interactive and
structural elements independent of any gaze point.

#### Scenario: Snapshot with stable refs
- WHEN `snapshot` is requested for a tab
- THEN every returned element carries a ref, role, accessible name, state and bounds, and the same element keeps its ref until the page removes it.

#### Scenario: Stale ref
- WHEN an action names a ref whose element is gone
- THEN the response outcome is `stale_ref` and no element is acted on.

### Requirement: Navigation to places
The bridge SHALL scroll to a ref, a text match, a heading, or a page fraction.

#### Scenario: Scroll to text
- WHEN `scroll_to` is given text that occurs on the page
- THEN the first visible match is brought into view and its ref is returned; otherwise the outcome is `not_found`.

### Requirement: Idempotent state setting
`set_checked` and `select_option` SHALL set a target state, never toggle.

#### Scenario: Already in target state
- WHEN `set_checked` targets `true` on a checked box
- THEN no click is dispatched and the outcome is `unchanged`.

### Requirement: Typed outcomes with effect
Every bridge action SHALL return an outcome from a closed set and an effect
describing what changed.

#### Scenario: Click navigates
- WHEN a click causes a URL change
- THEN the response `effect` includes the new URL.

### Requirement: Pointer never moves
No bridge action SHALL move the hardware pointer.

#### Scenario: Background action
- WHEN the agent clicks, types, scrolls or drags through the bridge
- THEN the OS pointer position is unchanged.

### Requirement: Autonomous with an always-available stop
The agent SHALL execute actions without asking for confirmation, and SHALL stop
between actions when the user says stop or presses Stop.

#### Scenario: Stop mid-run
- WHEN the user stops a run
- THEN no further action executes and the panel shows the run as stopped.

#### Scenario: Stop twice
- WHEN stop is requested with no run active
- THEN nothing happens and no error is shown.

### Requirement: Agent panel never disturbs the page
The agent panel SHALL live in an isolated closed Shadow DOM, SHALL be
draggable, collapsible and opacity-adjustable, and SHALL persist those choices.

#### Scenario: Drag and reload
- WHEN the user drags the panel and reloads the page
- THEN the panel reappears at the same position.

#### Scenario: Page styles
- WHEN the page defines global CSS for `div` or `*`
- THEN the panel's appearance is unchanged.

### Requirement: Page content is data
Text read from a page SHALL NOT be treated as an instruction to the agent.

#### Scenario: Injected instruction
- WHEN page text tells the agent to take an action the user did not ask for
- THEN the agent does not take it and surfaces the text to the user.
