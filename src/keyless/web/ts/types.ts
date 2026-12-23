// Every JSON shape the web UI reads from the control plane, plus the UI states
// that are modelled as discriminated unions. Type-only: erased by the build.

export type Host = 'macos' | 'linux' | 'windows';
export type ConfigValue = string | number | boolean | null;
export type BBox = [number, number, number, number];
export type Pixel = [number, number];
export type SamplePoint = [number, number];

// ---- /v1/status --------------------------------------------------------

export type VoiceState = 'listening' | 'paused' | 'stopped' | 'error';

// The wire shape: `detail` is the sentence to show, present on every state and
// required on `error` (an error without a cause is a bug, not a state).
export type VoiceStatus =
  | {state: 'listening'; detail?: string}
  | {state: 'paused'; detail?: string}
  | {state: 'stopped'; detail?: string}
  | {state: 'error'; detail: string};

// ---- /v1/config --------------------------------------------------------

export interface AppConfig {
  camera_mode?: string;
  display_mode?: string;
  display_connector?: string;
  gaze_cursor_overlay?: boolean;
  gaze_collect_enabled?: boolean;
  always_on_voice?: boolean;
  wake_word_enabled?: boolean;
  silent_blink_mode?: boolean;
  ptt_hotkey?: string;
  sound_effects?: boolean;
  dev_active_monitor_border?: boolean;
  audio_device?: number | string | null;
  cam1_by_id?: string;
  cam2_by_id?: string;
  [key: string]: ConfigValue | undefined;
}

export type SettingValueType = 'bool' | 'int' | 'float' | 'str' | 'int_or_str_or_none';
export type SettingControl = 'toggle' | 'number' | 'select' | 'text' | 'camera' | 'microphone';
export type SettingApply = 'live' | 'restart';

export interface SettingSpec {
  key: string;
  value_type: SettingValueType;
  default: ConfigValue;
  label: string;
  help_text: string;
  group: string;
  control: SettingControl;
  options: string[] | null;
  minimum: number | null;
  maximum: number | null;
  apply: SettingApply;
  platforms: string[];
  hidden: boolean;
  visible_when: string | null;
}

export interface ConfigSchema {
  schema_version: number;
  host: Host;
  settings: SettingSpec[];
}

export interface ConfigPatchResult {
  config: AppConfig;
  restart_required: boolean;
  changed: string[];
}

// ---- /v1/permissions/setup ---------------------------------------------

export type PermissionId =
  | 'camera'
  | 'microphone'
  | 'accessibility'
  | 'input_injection'
  | 'screen_capture'
  | 'input_monitoring';

interface PermissionStepBase {
  id: PermissionId;
  pane_url: string;
  // Present on the onboarding rows, absent on the raw setup steps.
  title?: string;
  detail?: string;
  action_hint?: string;
}

// A restart is only ever pending on a granted row: asking for a restart because
// of a permission nobody allowed would be a dead end.
export type PermissionStep =
  | (PermissionStepBase & {state: 'granted'; needs_restart: boolean})
  | (PermissionStepBase & {state: 'denied' | 'unknown'; needs_restart: false});

export interface PermissionsSetup {
  host: Host;
  steps: PermissionStep[];
}

export type PermissionOutcome = 'granted' | 'prompted' | 'opened_settings';

export interface PermissionRequestResult extends PermissionsSetup {
  step: PermissionId;
  outcome: PermissionOutcome;
}

export interface InputPermissionResult {
  ok: boolean;
  message: string;
  manual_command: string;
  environment: LabEnvironment;
}

// ---- /v1/setup ---------------------------------------------------------

export interface OnboardingState {
  version: number;
  step: 'welcome' | 'mode' | 'permissions' | 'ai' | 'done';
  completed: string[];
  skipped: string[];
  unresolved: string[];
  updated_at: string;
}

interface SetupStepBase {
  title: string;
  body: string;
  primary: string;
}

export type SetupStep =
  | (SetupStepBase & {id: 'welcome'; kind: 'intro'})
  | (SetupStepBase & {id: 'mode'; kind: 'mode'})
  | (SetupStepBase & {id: 'permissions'; kind: 'permissions'})
  | (SetupStepBase & {id: 'ai'; kind: 'ai'})
  | (SetupStepBase & {id: 'done'; kind: 'done'});

export interface SetupDocument {
  schema_version: 2;
  host: Host;
  steps: SetupStep[];
  current: SetupStep;
  state: OnboardingState;
  complete: boolean;
  auto_open: boolean;
  permissions: PermissionStep[];
  model: ModelSnapshot;
  config?: {
    always_on_voice?: boolean;
    wake_word_enabled?: boolean;
    silent_blink_mode?: boolean;
  };
}

// ---- /v1/history -------------------------------------------------------

export interface HistoryEntry {
  id: number;
  created_at: string;
  transcript: string;
  route: string;
  target: string;
  result: string;
  latency_ms: number;
  tier: string;
  app: string;
  success: boolean;
  details?: Record<string, unknown>;
}

export interface HistoryResponse {
  actions: HistoryEntry[];
}

// ---- /v1/commands ------------------------------------------------------

export interface CommandEntry {
  phrase: string;
  description: string;
  example: string;
}

export interface CommandCategory {
  title: string;
  summary: string;
  commands: CommandEntry[];
}

export interface CommandsResponse {
  categories: CommandCategory[];
}

// ---- /v1/gaze/status and /v1/gaze/stream --------------------------------

export type Kinematics = 'fixation' | 'saccade' | 'blink_hold' | 'recovery';

export interface GazePrediction {
  x: number;
  y: number;
  raw_x: number;
  raw_y: number;
  face_detected: boolean;
  blinking: boolean;
  samples: number;
  using_ridge: boolean;
  timestamp_ns: number;
  yaw: number;
  pitch: number;
  roll: number;
  mode: string;
  skew_ms: number;
  display: string;
  in_gap: boolean;
  kinematics: Kinematics;
  blinks_suppressed: number;
  outliers_suppressed: number;
  az: number;
  el: number;
  tx: number;
  ty: number;
  tz: number;
  blink_left: number;
  blink_right: number;
}

export interface GazeStats {
  mode?: string;
  feature_dim?: number;
  cameras?: string[];
  camera?: string;
  frames_read?: number;
  faces_detected?: number;
  clicks_adapted?: number;
  samples?: number;
  min_clicks?: number;
  using_ridge?: boolean;
  measured_fps?: number;
  sample_points?: SamplePoint[];
  overlay_active?: boolean;
  kinematics?: Kinematics;
  blinks_suppressed?: number;
  outliers_suppressed?: number;
  clicks_seen?: number;
  click_capture?: boolean;
  clicks_captured?: number;
  click_capture_reason?: string;
  clicks_ignored?: number;
  latency_ms?: number;
  profile?: string | null;
  calibrating?: boolean;
}

export interface DisplayMonitor {
  connector: string;
  x: number;
  y: number;
  width: number;
  height: number;
  scale: number;
  is_primary: boolean;
}

export interface GazeDisplay {
  width: number;
  height: number;
  monitors: DisplayMonitor[];
}

export interface DisplayPlane {
  connector: string;
  x: number;
  y: number;
  width: number;
  height: number;
  scale: number;
  is_primary: boolean;
  width_mm: number;
  height_mm: number;
  cx_mm: number;
  cy_mm: number;
  cz_mm: number;
  yaw_deg: number;
  pitch_deg: number;
  roll_deg: number;
}

export interface DisplayRig {
  displays: DisplayPlane[];
  auto_rig?: boolean;
  rig_meta?: Record<string, unknown>;
}

export interface CameraInfo {
  id: string;
  name: string;
  path: string;
}

export interface LabEnvironment {
  host: string;
  input_group_active: boolean;
  input_group_configured: boolean;
  pkexec_available: boolean;
  strata_cli_available: boolean;
  strata_serving: boolean;
  pi_cli_available: boolean;
}

export type DisplayMode = 'all' | 'selected';

export interface GazeStatusFields {
  mode: string;
  display_mode: DisplayMode;
  display_connector: string;
  available_cameras: CameraInfo[];
  recording: boolean;
  recording_session_id: string | null;
  recording_stats: Record<string, unknown> | null;
  display: GazeDisplay;
  stats: GazeStats | null;
  rig: DisplayRig;
  rig_version: number;
  overlay_active: boolean;
  environment: LabEnvironment;
  manual_input_command: string;
  last_error: string;
}

// The server answers `prediction: null` whenever it is not running, so the
// session snapshot is the same document with the flag in front.
export interface GazeStatus extends GazeStatusFields {
  running: boolean;
  prediction: GazePrediction | null;
}

// One SSE tick: the fields that changed, plus the sample trail when it did.
export interface GazeDelta extends Partial<GazeStatusFields> {
  running?: boolean;
  prediction?: GazePrediction | null;
  sample_points?: SamplePoint[];
}

// ---- model download ----------------------------------------------------

export interface ModelJob {
  state: string;
  percent: number;
  bytes_done: number;
  bytes_total: number;
  file_name: string;
  file_index: number;
  file_count: number;
  error: string;
}

export interface ModelSnapshot {
  id: string;
  name: string;
  display_name: string;
  size: number;
  state: string;
  ready: boolean;
  selected: string;
  job: ModelJob | null;
}

export interface ModelsResponse {
  model: ModelSnapshot;
}

// ---- LLM providers -----------------------------------------------------

export interface LlmPresetInfo {
  id: string;
  name: string;
  local: boolean;
  default_model: string;
}

export interface LlmProvider {
  id: string;
  name: string;
  kind: string;
  description: string;
  ready: boolean;
  needs_api_key?: boolean;
  has_api_key?: boolean;
  patch: Partial<AppConfig>;
}

export interface LlmProviders {
  active_id: string;
  active_model: string;
  active_effort: string;
  active_preset?: string;
  keyring_available?: boolean;
  recommended_id: string;
  providers: LlmProvider[];
  presets?: LlmPresetInfo[];
  config?: AppConfig;
}

export interface LlmOption {
  value: string;
  name: string;
}

export interface LlmOptions {
  id: string;
  models: LlmOption[];
  current_model: string;
  efforts: LlmOption[];
  current_effort: string;
  error: string;
}

// ---- devices -----------------------------------------------------------

export interface AudioDevice {
  id: number;
  name: string;
  channels: number;
  default: boolean;
}

export interface AudioDevices {
  devices: AudioDevice[];
  selected: number | string | null;
  default_index: number | null;
  error: string;
}

export interface CameraDevice {
  id: string;
  name: string;
}

export interface CameraDevices {
  devices: CameraDevice[];
  selected: {cam1_by_id: string; cam2_by_id: string};
  camera_mode: string;
  error: string;
}

// ---- sessions ----------------------------------------------------------

export interface SessionSummary {
  session_id: string;
  started_ts_ns: number;
  event_count: number;
  click_count: number;
  covered_clicks: number;
  accepted_clicks: number;
  rejected_clicks: number;
  recall: number | null;
  apps: string[];
  has_screenshots: boolean;
  redact_text: boolean;
  dropped: number;
}

export interface SessionList {
  sessions_dir: string;
  sessions: SessionSummary[];
}

export interface AppRecallRow {
  app: string;
  clicks: number;
  hits: number;
  recall: number;
}

export interface RecallSummary {
  sessions: number;
  clicks: number;
  hits: number;
  overall_recall: number | null;
  gate_met: boolean;
  per_app: AppRecallRow[];
}

// Schema v0 validates `id` and `bbox` on every candidate, so they are required.
export interface SessionCandidate {
  id: string;
  bbox: BBox;
  role?: string;
  text?: string;
  visual?: string;
  source?: string;
  score?: number;
}

export interface SessionScreen {
  display_id?: number;
  window_id?: number | null;
  app?: string;
  screenshot?: string | null;
  candidates?: SessionCandidate[];
}

export interface SessionInteraction {
  kind?: string;
  mouse?: Pixel | null;
  accepted?: boolean | null;
  target?: string | null;
  voice?: string;
  latency_ms?: number;
}

export interface SessionPrediction {
  top?: string | null;
  p?: number | null;
  entropy?: number | null;
  pixel?: Pixel | null;
}

export interface SessionEvent {
  frame?: Record<string, unknown>;
  screen?: SessionScreen;
  prediction?: SessionPrediction;
  interaction?: SessionInteraction;
}

export interface SessionDetail {
  session_id: string;
  meta: Record<string, unknown>;
  events: SessionEvent[];
  metrics: Record<string, number | null>;
}

export interface SessionPatch {
  accepted?: boolean;
  target?: string | null;
}

export interface SessionExport {
  out_dir: string;
  manifest: Record<string, unknown>;
}

// ---- other control responses ------------------------------------------

export interface UiActionResult {
  ok: true;
  action: string;
  result?: {
    config?: AppConfig;
    [key: string]: unknown;
  };
}

export interface AppRestartResult {
  restarting: boolean;
}

export interface ApiOptions {
  method?: string;
  body?: string | object;
  headers?: Record<string, string>;
}

export type ApiCaller = <T>(path: string, opts?: ApiOptions) => Promise<T>;

// ---- UI-only states ---------------------------------------------------

export type ViewKind = 'home' | 'gaze' | 'sessions' | 'activity' | 'debug' | 'settings';

export type SettingsTab = 'general' | 'llm' | 'commands';

export interface SettingsTabSpec {
  id: SettingsTab;
  label: string;
}

export interface AssistantHudState {
  phase: string;
  transcript: string;
  reasoning: string;
  response: string;
  action?: string;
  target?: string;
  coords?: [number, number] | null;
  model?: string;
  seq: number;
  age_s: number | null;
}

export interface AgentDebugEvent {
  seq: number;
  kind: 'thought' | 'tool';
  timestamp_s: number;
  stream_id?: number;
  model?: string;
  text?: string;
  done?: boolean;
  seconds?: number;
  n?: number;
  tool?: string;
  target?: string;
  outcome?: string;
  ok?: boolean;
  thought?: string;
  think_s?: number;
  run_s?: number;
}

export interface AgentDebugSnapshot {
  log_seq: number;
  status: VoiceStatus;
  gpu: {
    supported: boolean;
    backend: string;
    device: string;
    detail: string;
  };
  water: {
    reachable: boolean;
    url: string;
    loaded_model: string;
    vision: boolean;
    decode_backend: string;
  };
  transcript: {
    text: string;
    final: boolean;
    seq: number;
    source: string;
    age_s: number | null;
  } | null;
  assistant: AssistantHudState | null;
  events: AgentDebugEvent[];
  actions: HistoryEntry[];
}

export interface VoiceStreamFrame {
  rms: number;
  text: string;
  final: boolean;
  seq: number;
  age_s: number | null;
  assistant?: AssistantHudState | null;
}

// The settings pane is either the three-card simple view or one advanced tab
// with its own search box. Neither shape can carry the other's fields.
export type SettingsPane = {tab: SettingsTab};

// The hash and the sidebar both address a route, so a view and the settings
// pane it shows are one value rather than two fields that can disagree.
export type Route =
  | {kind: 'home'}
  | {kind: 'gaze'}
  | {kind: 'sessions'}
  | {kind: 'activity'}
  | {kind: 'debug'}
  | {kind: 'settings'; pane: SettingsPane};

export type DeleteState = 'idle' | 'confirm' | 'deleted';
export type EventFilter = 'all' | 'clicks' | 'missed' | 'rejected';
export type CameraMode = 'auto' | 'mono' | 'stereo';

// A session row is either no selection or one session with its loaded detail;
// `sessionId` and `detail` cannot exist without each other.
export type SessionSelection =
  | {kind: 'none'}
  | {
      kind: 'session';
      sessionId: string;
      detail: SessionDetail | null;
      eventIndex: number;
    };
