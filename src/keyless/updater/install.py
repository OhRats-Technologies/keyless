"""Install-mode detection, checksums, and applying a downloaded package."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

InstallMode = Literal["source_git", "appimage", "deb", "wheel"]


def detect_install_mode(repo_root: Path | None = None) -> tuple[InstallMode, Path | None]:
    """Identify how Keyless is installed so updates apply cleanly."""
    appimage = os.environ.get("APPIMAGE")
    if appimage and Path(appimage).exists():
        return "appimage", Path(appimage)

    root = repo_root or Path(__file__).resolve().parents[3]
    if (root / ".git").exists() and (root / "scripts" / "install.sh").exists():
        return "source_git", root

    if Path("/usr/lib/keyless").exists():
        return "deb", Path("/usr/lib/keyless")

    return "wheel", None


def parse_sha256sums(text: str) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            name = parts[-1].lstrip("*").split("/")[-1]
            sums[name] = parts[0].lower()
    return sums


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def apply_git_update(root: Path) -> tuple[bool, str]:
    dirty = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if dirty.returncode != 0:
        return False, f"Git check failed: {dirty.stderr.strip()}"
    if dirty.stdout.strip():
        return (
            False,
            f"Local repository at {root} has uncommitted changes; commit or stash before updating.",
        )
    pull = subprocess.run(
        ["git", "-C", str(root), "pull", "--ff-only", "origin", "main"],
        capture_output=True,
        text=True,
        check=False,
    )
    if pull.returncode != 0:
        return False, f"git pull failed: {(pull.stderr or pull.stdout).strip()}"
    install = subprocess.run(
        [str(root / "scripts" / "install.sh")],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if install.returncode != 0:
        return False, f"install.sh failed: {(install.stderr or install.stdout).strip()}"
    return True, "Updated source installation and rebuilt CLI/desktop launcher. Restart Keyless to apply."


def install_package(
    package: Path,
    *,
    mode: InstallMode,
    install_root: Path | None,
    version: str,
) -> tuple[bool, str]:
    """Install a verified download for the active install mode."""
    if mode == "appimage" and install_root is not None:
        tmp = install_root.with_name(install_root.name + ".new")
        shutil.copy2(package, tmp)
        tmp.chmod(0o755)
        os.replace(tmp, install_root)
        return True, f"Updated AppImage to Keyless {version}. Restart Keyless to run the new version."

    if package.suffix == ".deb":
        if os.geteuid() == 0:
            cmd = ["dpkg", "-i", str(package)]
        elif shutil.which("pkexec"):
            cmd = ["pkexec", "apt-get", "install", "-y", str(package)]
        else:
            return True, f"Downloaded {package}. Install with: sudo apt install {package}"
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return False, f"Package install failed: {err or proc.returncode}"
        return True, f"Installed Keyless {version}. Restart Keyless to apply."

    return True, f"Downloaded update to {package}."
