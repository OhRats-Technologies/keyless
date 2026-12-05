// The one place the UI turns a partial gaze tick into a full snapshot, so Home
// and Eyes read the same defaults.
import type {GazeDelta, GazeStatus} from './types.js';

export const EMPTY_GAZE: GazeStatus = {
  running: false,
  prediction: null,
  mode: 'monocular',
  display_mode: 'all',
  display_connector: '',
  available_cameras: [],
  recording: false,
  recording_session_id: null,
  recording_stats: null,
  display: {width: 1920, height: 1080, monitors: []},
  stats: null,
  rig: {displays: []},
  rig_version: 0,
  overlay_active: false,
  environment: {
    host: '',
    input_group_active: false,
    input_group_configured: false,
    pkexec_available: false,
    strata_cli_available: false,
    strata_serving: false,
    pi_cli_available: false,
  },
  manual_input_command: '',
  last_error: '',
};

export function mergeGaze(previous: GazeStatus | null, delta: GazeDelta): GazeStatus {
  const base = previous ?? EMPTY_GAZE;
  // The stream sends fields in the status shape, one key at a time, so the
  // merge is the one place the wire contract cannot be proven statically.
  const next = {...base, ...delta} as GazeStatus;
  if (delta.stats !== undefined) {
    const points = delta.sample_points ?? base.stats?.sample_points;
    next.stats = points === undefined ? delta.stats : {...delta.stats, sample_points: points};
  }
  return next.running ? next : {...next, prediction: null};
}
