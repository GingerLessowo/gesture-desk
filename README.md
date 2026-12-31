# gesture-desk

[![CI](https://github.com/GingerLessowo/gesture-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/GingerLessowo/gesture-desk/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**English** | [中文](README_ZH.md)

Lightweight, offline Windows **webcam hand-gesture window switcher** built for low false positives and phone-typing / hands-free window switching.

Powered by Google **MediaPipe Tasks `HandLandmarker`** and pure `ctypes` Win32 APIs (`SendInput` / `GetLastInputInfo` / `EnumWindows`) — no global keyboard/mouse hooks, no video upload, no telemetry.

![gesture-desk synthetic demo preview (privacy-free)](assets/demo.gif)

## Features

- **Native Windows window control**: Maximize / restore (`Win+Up`), snap left / right (`Win+Left/Right`), native Task View (`Win+Tab`), and Snap Assist window selection.
- **Low-effort wrist cursor**: In Task View, move your relaxed/open hand smoothly inside a small comfortable zone via a 1-Euro filter mapped across the screen, and confirm with Peace (`V`) or pinch. In **Snap Assist**, the cursor automatically maps strictly to the **opposite half** (`snap_left` → right half, `snap_right` → left half) so you never accidentally click back onto the already-snapped window.
- **Layered false-positive protection**:
  - **10s mouse/keyboard guard**: Any real mouse or keyboard input automatically pauses gesture recognition for 10 seconds (sliding window) and skips MediaPipe inference while headless.
  - **Instant physical mouse yield**: Moving the real mouse `> 45px` or pressing any key/button exits cursor mode within 1 frame.
  - **Top / bottom ROI masking**: Masks the top 42% (head-scratching / face touches) and bottom 15% (phone typing) by default.
  - **Off-box pinch click guard**: Prevents accidental `(0, 0)` / edge clicks when your hand drifts far outside the cursor zone or immediately upon entering cursor mode.
  - **Pose confirmation + release latch + motion guard**: Eliminates transition misfires; `fist` stays unbound as a neutral rest pose.
- **Daily system tray app**: System tray icon + top-right click-through status pill (isolated `tkinter` process), single-instance mutex, live `config.json` reload, optional Windows autostart, and size-capped JSONL log rotation.

## Quick Start

### Requirements

- Windows 10 / 11 (64-bit)
- Python 3.11+ ([uv](https://github.com/astral-sh/uv) recommended)
- Any USB or built-in webcam

### Install

```powershell
git clone https://github.com/GingerLessowo/gesture-desk.git
cd gesture-desk

# Create virtualenv and install dependencies (recommended: uv)
uv venv --python 3.11 .venv
uv pip install -r requirements.txt

# Or with standard venv:
# python -m venv .venv
# .venv\Scripts\pip install -r requirements.txt

# Download MediaPipe HandLandmarker model (~7.8 MB, not bundled in repo)
.venv\Scripts\python.exe gesture_mvp.py --download-model --max-frames 1
```

### Run

- **Daily tray mode**: Double-click [run_tray.bat](run_tray.bat) (no console window, system tray + corner status dot, low CPU headless mode).
- **Interactive debug mode**: Double-click [run_debug.bat](run_debug.bat) (starts in safe `DRY-RUN` mode; press `d` for `LIVE`, `+/-` to resize cursor zone, `r` to reload `config.json`, `m` to drop a feedback marker into `debug_events.jsonl`).

## Gestures

| Mode | Gesture | Action | Notes |
| --- | --- | --- | --- |
| **Normal** | Open palm (hold) | `Win+Tab` | Opens native Task View and enters cursor mode |
| **Normal** | Palm swipe left / right | `Win+Left` / `Win+Right` | Snaps window and enters **Snap Assist cursor mode** |
| **Normal** | Peace (`V`, hold) | `Win+Up` | Maximize / restore active window |
| **Task View / Snap Assist** | Move relaxed / open hand | Move cursor | Small wrist box with 1-Euro smoothing (opposite half-screen in Snap Assist) |
| **Task View / Snap Assist** | Peace (`V`) or pinch | Left click | Auto-freezes cursor before clicking, returns to normal |
| **Snap Assist** | Fast swipe left / right | Re-snap | Switches snap side without pressing `Esc` first |
| **Task View / Snap Assist** | Open palm (after release) | `Esc` | Cancels and exits cursor mode |
| **Any mode** | Shaka (🤙 thumb + pinky) | Pause / resume | `fist` is reserved as neutral rest pose |

## Controls & Safety

- **10s input guard**: Real mouse (move / click / wheel) or keyboard activity pauses recognition for **10 seconds** and auto-resumes once idle.
- **Cursor yield**: Moving the physical mouse **> 45px** or pressing any key immediately exits cursor mode and starts the 10s guard.
- **Auto-exit**: Leaves cursor mode after **2.5s** with no hand or **8s** timeout fallback.
- **`Ctrl+Alt+G`**: Global pause / resume hotkey.
- **`Ctrl+Alt+K`**: Global emergency exit hotkey.
- **Tray menu**: Pause/resume, toggle debug preview, toggle corner dot, reload `config.json`, toggle autostart, open folder, quit.

## Configuration (`config.json`)

Edit and reload via tray menu **重载 config.json** or press `r` in the debug preview:

- `camera.index` / `camera.mirror`: Camera device index and horizontal mirror flip.
- `roi.y_min` / `roi.y_max`: Active vertical zone (default `0.42`–`0.85`).
- `cursor.x_min`–`x_max` / `cursor.y_min`–`y_max`: Comfortable wrist-cursor mapping box (default `x: 0.54–0.78`, `y: 0.57–0.70`).
- `cursor.snap_assist_half_screen` / `cursor.snap_assist_half_pad`: Restrict Snap Assist cursor to the opposite half-screen with inward margin (default `true` / `0.02`).
- `cursor.pinch_box_margin`: Margin around cursor box allowed for pinch clicks (default `0.08`; set `-1` to disable).
- `input_guard.enabled` / `input_guard.seconds`: Mouse/keyboard anti-misoperation guard (default `true` / `10.0`).
- `logging.diag` / `logging.max_bytes`: Optional 1Hz diagnostics and JSONL rotation threshold (default `false` / `5 MB`).
- `thresholds.*` / `mappings.*`: Confirmation frames, cooldowns, swipe thresholds, and gesture bindings.

## Testing

Offline unit tests require no camera, GUI, or network:

```powershell
python -m unittest discover -s tests -v
python window_actions.py --selftest
python tray_app.py --selftest
```

## Project Layout

- [tray_app.py](tray_app.py): Daily system tray launcher (with single-instance mutex & optional autostart)
- [status_dot.py](status_dot.py): Top-right click-through status pill (isolated `tkinter` subprocess)
- [gesture_mvp.py](gesture_mvp.py): Core MediaPipe detection, anti-false-positive state machine, input guard & debug UI
- [window_actions.py](window_actions.py): Pure `ctypes` Win32 `SendInput` / `GetLastInputInfo` / `EnumWindows` layer
- [config.json](config.json): Thresholds, ROI, cursor zone, input guard, logging & gesture mappings
- [tests/test_core.py](tests/test_core.py): Offline unit tests
- [window_picker.py](window_picker.py): Optional Win32 numbered picker overlay prototype (archived)

## License

- Source code is licensed under the [MIT License](LICENSE).
- `models/hand_landmarker.task` is provided by Google MediaPipe and is **not bundled** in this repository. Download it via `--download-model` and follow its original license terms.
