"""Compatibility shim: the CLI lives in :mod:`keyless.cli`.

Packaging, ``scripts/install.sh`` and the app lifecycle still spawn
``python -m keyless.main``; this module keeps that entry point working.
"""

from keyless.cli.app import app

__all__ = ["app"]

if __name__ == "__main__":
    app()
