"""GitHub release discovery, channel filtering, and asset selection."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from keyless.updater.install import InstallMode, parse_sha256sums
from keyless.updater.version import (
    GITHUB_REPO,
    MIRROR_BASE_URL,
    MIRROR_VERSION_URL,
    RELEASES_API_URL,
    UpdateChannel,
    _parse_semver,
    compare_semver,
    is_prerelease_version,
)


class ReleaseFeed:
    """Read the newest eligible GitHub release for a channel."""

    def __init__(
        self,
        client_factory: Callable[[], httpx.Client],
        mode: InstallMode,
    ) -> None:
        self._client_factory = client_factory
        self.mode = mode

    def latest(self, channel: UpdateChannel) -> dict[str, Any] | None:
        with self._client_factory() as client:
            return self._fetch_latest_release(client, channel)

    def select_release(
        self,
        releases: list[dict[str, Any]],
        channel: UpdateChannel,
    ) -> dict[str, Any] | None:
        candidates: list[tuple[str, dict[str, Any]]] = []
        for rel in releases:
            if rel.get("draft"):
                continue
            tag = str(rel.get("tag_name") or "").strip()
            ver = tag.lstrip("v")
            if not _parse_semver(ver):
                continue
            is_pre = bool(rel.get("prerelease")) or is_prerelease_version(ver)
            if channel == "stable" and is_pre:
                continue
            candidates.append((ver, rel))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (_parse_semver(item[0]) or (0, 0, 0, ())), reverse=True)
        best_ver, best_rel = candidates[0]
        for ver, rel in candidates[1:]:
            if compare_semver(ver, best_ver) > 0:
                best_ver, best_rel = ver, rel
        return best_rel

    def preferred_asset_name(self) -> str:
        return "keyless-x86_64.AppImage" if self.mode == "appimage" else "keyless_amd64.deb"

    def pick_asset(self, release: dict[str, Any]) -> tuple[str, str, str]:
        preferred = self.preferred_asset_name()
        assets = release.get("assets") or []
        by_name: dict[str, str] = {}
        for asset in assets:
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            if name and url:
                by_name[name] = url
        sums_url = by_name.get("SHA256SUMS", "")
        if preferred in by_name:
            return preferred, by_name[preferred], sums_url
        for fallback in ("keyless-x86_64.AppImage", "keyless_amd64.deb"):
            if fallback in by_name:
                return fallback, by_name[fallback], sums_url
        return "", "", sums_url

    def fetch_asset_sha256(self, sums_url: str, asset_name: str) -> str:
        if not sums_url or not asset_name:
            return ""
        try:
            with self._client_factory() as client:
                resp = client.get(sums_url)
                if resp.status_code == 200:
                    return parse_sha256sums(resp.text).get(asset_name, "")
        except Exception:
            pass
        return ""

    def _fetch_latest_release(
        self,
        client: httpx.Client,
        channel: UpdateChannel,
    ) -> dict[str, Any] | None:
        resp = client.get(RELEASES_API_URL, params={"per_page": "12"})
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list):
                return self.select_release(data, channel)
        if channel == "stable":
            mirror = client.get(MIRROR_VERSION_URL)
            if mirror.status_code == 200:
                payload = mirror.json()
                tag = str(payload.get("version") or "").strip()
                if tag:
                    return {
                        "tag_name": tag,
                        "prerelease": False,
                        "draft": False,
                        "html_url": f"https://github.com/{GITHUB_REPO}/releases/tag/{tag}",
                        "body": "",
                        "assets": [
                            {
                                "name": "keyless_amd64.deb",
                                "browser_download_url": f"{MIRROR_BASE_URL}/keyless_amd64.deb",
                            },
                            {
                                "name": "keyless-x86_64.AppImage",
                                "browser_download_url": f"{MIRROR_BASE_URL}/keyless-x86_64.AppImage",
                            },
                            {
                                "name": "SHA256SUMS",
                                "browser_download_url": f"{MIRROR_BASE_URL}/SHA256SUMS",
                            },
                        ],
                    }
        resp.raise_for_status()
        return None
