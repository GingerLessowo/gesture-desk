# Changelog

## v0.1.1 - 2026-12-31

### Packaging & Docs
- Switched the default GitHub homepage documentation to English (`README.md` = English, `README_ZH.md` = Chinese).
- Added PyInstaller-safe sub-mode dispatch (`--worker`, `--debug`, `--status-dot-serve`, `--picker-serve`), first-run default `config.json` bootstrap, frozen autostart path handling, and `gesture-desk.spec` / `assets/app.ico`.
- Published the first prebuilt Windows x64 executable bundle (`gesture-desk-v0.1.1-win64.zip`). Note: `models/hand_landmarker.task` is still not bundled and auto-downloads on first launch.

## v0.1.0 - 2026-12-30

First public release of **gesture-desk**.

### Features
- Offline Windows webcam hand-gesture window switcher powered by MediaPipe Tasks `HandLandmarker` and pure `ctypes` Win32 APIs (`SendInput`, `GetLastInputInfo`, `EnumWindows`).
- Native window control: maximize/restore (`Win+Up`), snap left/right (`Win+Left/Right`), Task View (`Win+Tab`), and Snap Assist window selection.
- Low-effort wrist cursor with 1-Euro smoothing, pinch/peace freeze-click, and instant physical mouse yield (`> 45px` or key press).
- 10-second mouse/keyboard anti-misoperation guard (`InputGuard`) with headless inference skipping to reduce CPU usage.
- Default ROI masking top 42% (head-scratching/face) and bottom 15% (phone typing); `fist` kept unbound as a neutral rest pose.
- System tray launcher with isolated click-through status dot, global hotkeys (`Ctrl+Alt+G` / `Ctrl+Alt+K`), live `config.json` reload, and optional Windows autostart.

### Fixes & Hardening
- Guarded pinch clicks in `TaskViewCursor` to require at least one mapped unfrozen cursor frame and keep the index fingertip within `cursor.pinch_box_margin` (default `0.08`), eliminating off-box `(0, 0)` / screen-edge misfires observed in real logs.
- Added size-based log rotation (`logging.max_bytes`, default 5 MB, keeps `.1` backup) to `EventLogger`.
- Synced `logging.diag`, `logging.max_bytes`, and `power.standby_sleep_seconds` when reloading config via preview key `r`.
- Added a Win32 named mutex (`SingleInstanceMutex`) in `tray_app.py` to prevent duplicate tray processes fighting over the webcam.
- Added worker `stderr` capture and error dialog on unexpected non-zero exit in `tray_app.py`.
- Added offline `unittest` suite (`tests/test_core.py`), GitHub Actions CI (`.github/workflows/ci.yml`), `.gitattributes`, and English README (`README_EN.md`).
