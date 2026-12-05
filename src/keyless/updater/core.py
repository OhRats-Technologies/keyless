"""Update checks, verified downloads, and apply dispatch."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from keyless.config.paths import AppPaths, current_paths
from keyless.config.schema import AppConfig
from keyless.updater.install import (
    InstallMode,
    apply_git_update,
    detect_install_mode,
    install_package,
    sha256_file,
)
from keyless.updater.release import ReleaseFeed
from keyless.updater.state import UpdatePhase, UpdateState
from keyless.updater.version import (
    AUTO_UPDATE_POLL_INTERVAL,
    UpdateChannel,
    clean_release_notes,
    compare_semver,
    current_version,
    normalize_channel,
)


class Updater:
    """State-tracked desktop & CLI updater modeled after pingdotgg/t3code."""

    def __init__(
        self,
        *,
        paths: AppPaths | None = None,
        channel: UpdateChannel = "stable",
        repo_root: Path | None = None,
        client_factory: Callable[[], httpx.Client] | None = None,
    ) -> None:
        self.paths = paths or current_paths()
        self.mode, self.install_root = detect_install_mode(repo_root)
        factory = client_factory or self._default_client_factory
        self.feed = ReleaseFeed(factory, self.mode)
        self._client_factory = factory
        self.state = self._load_state(channel)

    @staticmethod
    def _default_client_factory() -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(12.0, connect=8.0),
            follow_redirects=True,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"Keyless/{current_version()}",
            },
        )

    @property
    def state_path(self) -> Path:
        return self.paths.data_dir / "update-state.json"

    def _load_state(self, channel: UpdateChannel) -> UpdateState:
        version = current_version()
        if self.state_path.exists():
            try:
                loaded = UpdateState.from_dict(json.loads(self.state_path.read_text()))
                loaded.current_version = version
                loaded.channel = normalize_channel(channel)
                loaded.install_mode = self.mode
                if loaded.available_version and compare_semver(loaded.available_version, version) <= 0:
                    loaded.phase = UpdatePhase.IDLE
                    loaded.available_version = None
                    loaded.downloaded_version = None
                    loaded.downloaded_path = None
                return loaded
            except Exception:
                pass
        return UpdateState(
            phase=UpdatePhase.IDLE,
            channel=normalize_channel(channel),
            current_version=version,
            install_mode=self.mode,
        )

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state.to_dict(), indent=2) + "\n")
        tmp.replace(self.state_path)

    def _enter(self, phase: UpdatePhase) -> None:
        if self.state.phase is phase:
            self.state.validate()
            return
        self.state.transition(phase)

    def should_auto_check(self, config: AppConfig, now: datetime | None = None) -> bool:
        if not getattr(config, "auto_update_checks", True):
            return False
        if not self.state.checked_at:
            return True
        try:
            last = datetime.fromisoformat(self.state.checked_at)
        except ValueError:
            return True
        ref = now or datetime.now(timezone.utc)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return (ref - last) >= AUTO_UPDATE_POLL_INTERVAL

    def skip_version(self, version: str, config: AppConfig) -> None:
        config.skipped_update_version = version.strip().lstrip("v")
        config.save(self.paths.settings_path)

    def check_for_updates(self, *, channel: UpdateChannel | None = None) -> UpdateState:
        chosen_channel = normalize_channel(channel or self.state.channel)
        checked_at = datetime.now(timezone.utc).isoformat()
        self._enter(UpdatePhase.CHECKING)
        self.state.channel = chosen_channel
        self.state.current_version = current_version()
        self.state.install_mode = self.mode
        self.state.message = "Checking for updates..."

        try:
            release = self.feed.latest(chosen_channel)
            if release is None:
                return self._up_to_date(checked_at)

            latest = str(release.get("tag_name") or "").strip().lstrip("v")
            if compare_semver(latest, self.state.current_version) <= 0:
                self.state.release_notes = []
                return self._up_to_date(checked_at)

            asset_name, asset_url, sums_url = self.feed.pick_asset(release)
            sha = self.feed.fetch_asset_sha256(sums_url, asset_name)
            notes = clean_release_notes(str(release.get("body") or ""))

            self.state.available_version = latest
            self.state.release_url = str(release.get("html_url") or "")
            self.state.released_at = str(release.get("published_at") or "")
            self.state.asset_name = asset_name
            self.state.asset_url = asset_url
            self.state.asset_sha256 = sha
            self.state.release_notes = notes
            self.state.checked_at = checked_at
            self.state.message = f"Keyless {latest} is available."
            self.state.can_retry = False
            self._enter(UpdatePhase.AVAILABLE)
            self._save_state()
            return self.state
        except Exception as exc:
            self.state.checked_at = checked_at
            self.state.message = f"Update check failed: {exc}"
            self.state.can_retry = True
            self._enter(UpdatePhase.FAILED)
            self._save_state()
            return self.state

    def _up_to_date(self, checked_at: str) -> UpdateState:
        self.state.available_version = None
        self.state.checked_at = checked_at
        self.state.message = f"Keyless {self.state.current_version} is up to date."
        self.state.can_retry = False
        self._enter(UpdatePhase.IDLE)
        self._save_state()
        return self.state

    def download_update(self, progress: Callable[[float], None] | None = None) -> Path:
        """Download the update package into cache and verify SHA-256."""
        if not self.state.asset_url or not self.state.available_version:
            raise RuntimeError("No downloadable update is currently available.")
        version = self.state.available_version
        dest_dir = self.paths.downloads_dir / "updates" / version
        dest_dir.mkdir(parents=True, exist_ok=True)
        filename = self.state.asset_name or "keyless-update"
        target = dest_dir / filename
        partial = dest_dir / f"{filename}.partial"

        if target.exists() and (
            not self.state.asset_sha256 or sha256_file(target) == self.state.asset_sha256
        ):
            return self._verified(target, version)

        self._enter(UpdatePhase.DOWNLOADING)
        self.state.download_percent = 0.0
        self.state.message = f"Downloading Keyless {version}..."
        self._save_state()

        try:
            with self._client_factory() as client:
                with client.stream("GET", self.state.asset_url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    with partial.open("wb") as handle:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 64):
                            handle.write(chunk)
                            done += len(chunk)
                            if total > 0:
                                pct = min(100.0, 100.0 * done / total)
                                self.state.download_percent = pct
                                if progress is not None:
                                    progress(pct)
            if self.state.asset_sha256:
                actual = sha256_file(partial)
                if actual != self.state.asset_sha256:
                    partial.unlink(missing_ok=True)
                    raise RuntimeError(
                        f"Checksum mismatch for {filename}: "
                        f"expected {self.state.asset_sha256[:12]}, got {actual[:12]}"
                    )
            partial.replace(target)
            if filename.endswith(".AppImage"):
                target.chmod(0o755)
            return self._verified(target, version)
        except Exception as exc:
            self.state.message = f"Download failed: {exc}"
            self.state.can_retry = True
            self._enter(
                UpdatePhase.AVAILABLE if self.state.available_version else UpdatePhase.FAILED
            )
            self._save_state()
            raise

    def _verified(self, target: Path, version: str) -> Path:
        self.state.downloaded_version = version
        self.state.downloaded_path = str(target)
        self.state.download_percent = 100.0
        self.state.message = f"Update {version} ready to install."
        self._enter(UpdatePhase.VERIFIED)
        self._save_state()
        return target

    def apply_update(
        self,
        *,
        progress: Callable[[float], None] | None = None,
    ) -> tuple[bool, str]:
        """Apply an available update according to the active installation mode."""
        if self.mode == "source_git" and self.install_root is not None:
            self._enter(UpdatePhase.APPLYING)
            return self._finish(apply_git_update(self.install_root))

        if not self.state.available_version:
            return False, "No update is currently available."

        try:
            package = self.download_update(progress=progress)
        except Exception as exc:
            return False, f"Download failed: {exc}"

        self._enter(UpdatePhase.APPLYING)
        try:
            ok, message = install_package(
                package,
                mode=self.mode,
                install_root=self.install_root,
                version=self.state.available_version,
            )
        except Exception as exc:
            return self._finish((False, str(exc)))
        return self._finish((ok, message))

    def _finish(self, outcome: tuple[bool, str]) -> tuple[bool, str]:
        ok, message = outcome
        self.state.message = message
        self.state.can_retry = not ok
        self._enter(UpdatePhase.IDLE if ok else UpdatePhase.FAILED)
        self._save_state()
        return outcome
