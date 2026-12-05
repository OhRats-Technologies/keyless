// Wire protocol shared with src/keyless/browser/bridge_protocol.py.

export type DomAction = 'click' | 'double_click' | 'type_into' | 'focus' | 'hover' | 'locate';
export type TabDirection = 'next' | 'prev';
export type HistoryDirection = 'back' | 'forward' | 'reload';
export type AgentState = 'running' | 'done' | 'stopped' | 'failed' | 'idle';
export type Outcome = 'ok' | 'unchanged' | 'stale_ref' | 'not_found' | 'failed' | 'timeout';

export interface AgentStep {
  n: number;
  label: string;
  detail?: string;
  outcome?: Outcome | 'pending';
}

export interface AgentStatusWire {
  type: 'agent_status';
  state: AgentState;
  goal?: string;
  steps?: AgentStep[];
}

export interface DomCandidateWire {
  dom_id: number;
  tag: string;
  role: string;
  primary_label: string;
  visible_text: string;
  aria_label: string;
  icon_hints: string;
  aliases: string[];
  gaze_dist_px: number;
  screen_x: number;
  screen_y: number;
  is_editable: boolean;
}

export interface TabInfoWire {
  id: number;
  windowId: number;
  index: number;
  active: boolean;
  title: string;
  url: string;
}

export type BridgeMessage =
  | { type: 'gaze_update'; gaze_x: number; gaze_y: number; mon_x?: number; mon_y?: number; mon_w?: number; mon_h?: number }
  | { type: 'pointer_anchor'; global_x: number; global_y: number }
  | { type: 'get_dom_candidates'; req_id?: string; gaze_x: number; gaze_y: number; mon_x?: number; mon_y?: number; mon_w?: number; mon_h?: number }
  | { type: 'execute_dom_action'; req_id?: string; dom_id: number; action: DomAction; text?: string; press_enter?: boolean; tab_id?: number }
  | { type: 'execute_media_action'; req_id?: string; media_action: string }
  | { type: 'scroll_dom'; req_id?: string; gaze_x: number; gaze_y: number; direction?: string; amount?: string; continuous?: string }
  | { type: 'get_active_tab'; req_id?: string }
  | { type: 'list_tabs'; req_id?: string }
  | { type: 'switch_tab'; req_id?: string; tab_id?: number; direction?: TabDirection }
  | { type: 'new_tab'; req_id?: string; url?: string }
  | { type: 'close_tab'; req_id?: string; tab_id?: number }
  | { type: 'snapshot'; req_id?: string; max_items?: number; tab_id?: number }
  | { type: 'read_text'; req_id?: string; ref?: number; tab_id?: number }
  | { type: 'find'; req_id?: string; query: string; tab_id?: number }
  | { type: 'screenshot'; req_id?: string; tab_id?: number }
  | { type: 'scroll_by'; req_id?: string; dy: number; tab_id?: number }
  | { type: 'scroll_to'; req_id?: string; ref: number; tab_id?: number }
  | { type: 'select_option'; req_id?: string; ref: number; option: string; tab_id?: number }
  | { type: 'set_checked'; req_id?: string; ref: number; checked?: boolean; tab_id?: number }
  | { type: 'press_key'; req_id?: string; key: string; tab_id?: number }
  | { type: 'drag'; req_id?: string; from_ref: number; to_ref: number; tab_id?: number }
  | { type: 'navigate'; req_id?: string; url: string; tab_id?: number }
  | { type: 'history'; req_id?: string; direction: HistoryDirection; tab_id?: number }
  | { type: 'wait_for'; req_id?: string; text?: string; timeout_ms?: number; tab_id?: number }
  | AgentStatusWire;

export interface BridgeResponse {
  req_id: string;
  ok: boolean;
  data?: Record<string, unknown> | null;
  error?: string;
}
