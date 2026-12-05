"""The served web bundle is built from `src/keyless/web/ts`, never hand-edited.

The build output is committed so the Python package and the daemon need no bun
at runtime. That trade has one failure mode: someone edits the TypeScript or
adds a file, and the browser keeps loading yesterday's bundle. This guard fails
when a source is newer than `static/app.js`; `scripts/build-web.sh` is the fix.
"""

from __future__ import annotations

from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "src" / "keyless" / "web"
SOURCES = WEB / "ts"
BUNDLE = WEB / "static" / "app.js"

# A fresh checkout writes every file within the same second, in no fixed order,
# so only a difference larger than that means somebody edited a source.
CHECKOUT_SLACK_S = 2.0


def test_the_served_bundle_is_not_older_than_its_typescript_sources() -> None:
    sources = sorted(SOURCES.glob("*.ts"))
    assert sources, f"no TypeScript sources in {SOURCES}"
    assert BUNDLE.is_file(), "static/app.js is missing; run scripts/build-web.sh"

    built = BUNDLE.stat().st_mtime
    stale = [
        source.name for source in sources if source.stat().st_mtime > built + CHECKOUT_SLACK_S
    ]
    assert not stale, (
        "the committed web bundle is older than these sources. Run "
        "scripts/build-web.sh and commit static/app.js:\n"
        + "\n".join(f"  src/keyless/web/ts/{name}" for name in stale)
    )
