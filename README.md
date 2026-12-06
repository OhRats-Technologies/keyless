<p align="center">
  <a href="https://keyless.ohrats.party">
    <img src="site/og.png" alt="Keyless — local-first gaze and voice control" width="720" />
  </a>
</p>

<p align="center">
  <em>Local-first desktop control for Linux and macOS: low-latency voice &amp; AI control, cross-browser DOM automation, and target-level gaze intent.</em>
</p>

<p align="center">
  <a href="https://keyless.ohrats.party">Website</a> ·
  <a href="https://keyless.ohrats.party/docs.html">Docs</a>
</p>

Say what you mean, and Keyless acts on it. Speech recognition (Parakeet Unified English 0.6B int8), local TTS (Underdog Woof), command history, and camera capture all stay on your machine.

## Highlights

- **Cross-platform native backends (Linux &amp; macOS):** Linux Wayland/X11 (`uinput`, AT-SPI accessibility, PipeWire screen capture, V4L2 camera controls, Wayland overlay, XDG autostart) and native macOS (`AXUIElement` accessibility, fast Quartz screen capture, `CGEvent` input/hotkeys, frosted-glass floating HUD `NSPanel`, menubar tray, single-cursor arbitration).
- **Local voice &amp; wake word:** Always-on VAD + `"Hey Keyless"` wake word + push-to-talk, Hex-style filler stripping, screen vocabulary repair, spelled-letter collapsing, acoustic lip-pop click detection, and optional local Underdog-Woof TTS replies.
- **Multi-tier targeting &amp; AI:** Fast-path DOM → Accessibility → OCR/Screen → VLM targeting ladder, System-1 (`LiquidAI/d1-2B-MLX-8bit`) &amp; System-2 (`MlxVlmProvider` on Apple Silicon) plus BYO Ollama, OpenAI-compatible, and ACP agent providers.
- **Cross-browser WebExtension:** Strict TypeScript Chrome MV3 &amp; Firefox extension (`extension/`) providing zero-cursor DOM actions, Split View commands, dynamic browser detection, planner continuity, and runtime skills (`github-repo`, `youtube-play`).
- **Unified Web UI &amp; Loopback Control Plane:** Loopback HTTP/SSE server (`127.0.0.1:8766`) serving a strict TypeScript + Bun UI with guided onboarding, activity trace, and settings.
- **Gaze v2 data flywheel:** Target-level intent schema, session recorder, replay, metrics, layout solver, and shared-memory gaze channel — starts voice-only with no calibration gate.

## Install (Linux)

```sh
curl -fsSL https://keyless.ohrats.party/install.sh | sh
```

On Debian and Ubuntu, this verifies `SHA256SUMS` and installs the self-contained `.deb` via `apt` (including the `/dev/uinput` udev rule, desktop entry, and optional systemd user unit). On other Linux distributions, it installs the AppImage for your user.

Open **Keyless** from your application menu — first run walks you through permissions, devices, and the local speech model with no terminal or JSON editing required.

## CLI & Diagnostics

```sh
keyless ui              # start the local control plane and open the web UI
keyless serve           # run the loopback HTTP control plane (127.0.0.1:8766)
keyless doctor          # inspect permissions, cameras, audio, STT, and providers
keyless commands        # list all built-in voice commands
keyless models list     # manage pinned, SHA-256 verified local models
keyless providers list  # configure Ollama, OpenAI-compatible, or ACP agents
keyless run --dry-run   # run the daemon without emitting input events
```

## Development

Install locally in editable mode from a clone:

```sh
./scripts/install.sh --open
```

Uninstall (pass `--purge` to also delete settings and models):

```sh
./scripts/uninstall.sh
```

Build the TypeScript Web UI and cross-browser extension (requires [Bun](https://bun.sh)):

```sh
./scripts/build-web.sh
./scripts/build-extension.sh
```

Run tests (the default suite skips slow model/vision tests):

```sh
uv run pytest            # fast suite
uv run pytest -m ""      # everything
```

Build Linux `.deb` and AppImage packages:

```sh
uv run python packaging/linux/build_deb.py --appimage
```

## License

Copyright OhRats Technologies. See the repository for license terms.
