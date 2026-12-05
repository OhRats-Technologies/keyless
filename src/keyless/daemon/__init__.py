"""Daemon composition root.

Public surface used by the CLI and the control plane:

* :func:`run_combined_daemon` -- wire, start, run and stop one daemon session.
* :func:`create_control_server` -- engine-owned control plane with the UI contract.
* :func:`create_browser_runtime` -- browser runtime using resolved providers.

The parts live in :mod:`keyless.daemon.components` (builders),
:mod:`keyless.daemon.gaze_hub` (latest-frame state),
:mod:`keyless.daemon.voice` (voice stack) and :mod:`keyless.daemon.session`
(wiring).
"""

from __future__ import annotations

from keyless.daemon.components import create_browser_runtime, create_control_server
from keyless.daemon.session import DaemonFactories, DaemonSession, run_combined_daemon

__all__ = [
    "DaemonFactories",
    "DaemonSession",
    "create_browser_runtime",
    "create_control_server",
    "run_combined_daemon",
]
