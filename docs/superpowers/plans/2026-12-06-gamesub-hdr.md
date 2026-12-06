# GameSub HDR Implementation Plan

> **For agentic workers:** Use an isolated source copy and verify before replacing any installation.

**Goal:** Allow selective HDR brightness for music, radio, NPC and police on the local GameSub preview.

**Architecture:** `Hud.qml` accepts a channel bitmask after the existing presentation priority. The HDR preview renders each selected HUD locally and hands its pixels to a Windows scRGB compositor that acknowledges successful presents. The normal QML HUD suppresses only acknowledged channels.

**Tech Stack:** Qt Quick 6.8, Windows DXGI, DirectComposition and Direct3D 11.

**Spec:** `docs/superpowers/specs/2026-12-06-gamesub-hdr.md`.

- [ ] Add a QML test that runs the real scene with full and individual channel masks. Cover song/radio/NPC priority, wrong-channel masks, police routed independently, and original behavior without a mask.
- [ ] Wire `paintMask` (music=1, radio=2, NPC=4, police=8) into `Hud.qml` and `VideoOverlayLayer.qml`. Keep layout/avoidance and priority calculations unchanged. Preserve the previously validated lyric geometry and offsets.
- [ ] Add `GameSubHdrPreview` and call it only from the live preview bridge. Render RGBA8 GameSub snapshots, linearize and alpha-composite them into a premultiplied FP16 scRGB swap chain. A white pixel at 300 nits produces 3.75 scRGB. Clear suppressed channels on hide, resize, output switch or failed presentation. Leave video analysis, recorder and OBS paths unchanged.
- [ ] Store the master and four channel switches (default off), and 100–600 nit controls (default 300), under the existing GameSub settings. Use the acknowledged native mask to select the SDR remainder.
- [ ] Validate fallback and simultaneous sources. Required hardware checks: current RTX HDR capture 60 fps, changes during live playback and pause, monitor HDR→SDR switch, resizing, minimize/restore and no HDR duplicate captions. Check preview and footage/OBS separation. Report any checks not completed.
