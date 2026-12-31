"""Minimal discrete hand-gesture window switcher MVP for Windows.

Interactive debug features:
  - MediaPipe Tasks HandLandmarker (compatible with mediapipe >= 0.10.31)
  - Discrete window-switching gestures only (no cursor / pinch-click bloat)
  - Anti-false-positive state machine:
      * Active ROI filter (ignores bottom area where phone typing happens)
      * Minimum hand-size filter
      * Consecutive-frame confirmation + cooldown (no queued re-triggers)
      * Auto-standby when hand leaves frame
      * Task View context mode (Win+Tab -> swipe Left/Right -> Peace Enter / Open Palm Esc)
      * Independent Win32 global hotkeys (Ctrl+Alt+G pause/resume, Ctrl+Alt+K emergency exit)
  - Live interactive debugging & feedback logging:
      * Preview keys: d=dry-run/live | r=reload config.json | m=mark feedback | p=pause | q=quit
      * Logs triggered/state/marker events to debug_events.jsonl for rapid tuning

Usage:
  python gesture_mvp.py --dry-run      # safe calibration: logs gestures, sends NO keys
  python gesture_mvp.py                # live mode with interactive debug preview
  python gesture_mvp.py --no-preview   # headless low-CPU mode (use global hotkeys)
"""

from __future__ import annotations

import argparse
from collections import deque
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import math
from pathlib import Path
import sys
import threading
import time
import urllib.request

from window_actions import (
    WindowController,
    get_cursor_pos,
    get_last_input_tick,
    get_screen_size,
    is_physical_input_pressed,
    list_switchable_windows,
)
from window_picker import CARDS_PER_PAGE, WindowPickerOverlay

FROZEN = bool(getattr(sys, "frozen", False))
SCRIPT_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", SCRIPT_DIR))
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "config.json"
DEFAULT_LOG_PATH = SCRIPT_DIR / "debug_events.jsonl"
DEFAULT_TRACE_PATH = SCRIPT_DIR / "session_trace.jsonl"
MODEL_DOWNLOAD_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)

# Win32 hotkey constants
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_ID_PAUSE = 1
HOTKEY_ID_EXIT = 2

# Hand skeleton edges for HUD preview
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


class EventLogger:
    """Appends structured JSONL events with optional size-based log rotation."""

    def __init__(self, path: Path, max_bytes: int = 5 * 1024 * 1024, check_every: int = 200) -> None:
        self.path = path
        self.max_bytes = max(0, int(max_bytes))
        self._check_every = max(1, int(check_every))
        self._writes = 0
        self._lock = threading.Lock()

    def _maybe_rotate(self) -> None:
        if self.max_bytes <= 0:
            return
        try:
            if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                backup = self.path.with_name(self.path.name + ".1")
                self.path.replace(backup)
        except OSError:
            pass

    def write(self, event_type: str, **fields) -> None:
        record = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "event": event_type,
            **fields,
        }
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            if self._writes == 0 or (self._writes % self._check_every) == 0:
                self._maybe_rotate()
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            self._writes += 1


class TraceRecorder:
    """Privacy-safe ~12Hz skeleton/cursor/action recorder for replay & UX analysis.

    Records ONLY normalized 21-point hand coordinates, gesture/mode state,
    screen cursor (x, y), and fired actions — NO camera pixels, NO screenshots,
    and NO window titles.
    """

    def __init__(self, path: Path, min_interval_s: float = 0.08) -> None:
        self.path = path
        self.min_interval_s = max(0.02, float(min_interval_s))
        self.enabled = False
        self._lock = threading.Lock()
        self._t0 = 0.0
        self._last_write = -1e9

    def start(self, now: float, reset_file: bool = True) -> None:
        with self._lock:
            self.enabled = True
            self._t0 = now
            self._last_write = -1e9
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if reset_file:
                self.path.write_text("", encoding="utf-8")

    def stop(self) -> None:
        with self._lock:
            self.enabled = False

    def record(
        self,
        now: float,
        mode: str,
        gate: str,
        raw_pose: str | None,
        fingers: str,
        frozen: bool,
        hold_prog: float,
        cx: int,
        cy: int,
        landmarks,
        event: dict | None = None,
    ) -> None:
        with self._lock:
            if not self.enabled:
                return
            if event is None and (now - self._last_write) < self.min_interval_s:
                return
            self._last_write = now
            rec: dict = {
                "t": round(max(0.0, now - self._t0), 3),
                "mode": mode,
                "gate": gate,
                "pose": raw_pose,
                "fingers": fingers,
                "frozen": bool(frozen),
                "hold": round(hold_prog, 2),
                "cx": int(cx),
                "cy": int(cy),
            }
            if landmarks is not None:
                rec["lm"] = [[round(float(lm.x), 3), round(float(lm.y), 3)] for lm in landmarks]
            if event is not None:
                rec["ev"] = event
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse strings like 'Ctrl+Alt+G' into (modifiers, virtual_key)."""
    mods = MOD_NOREPEAT
    key_part = None
    for raw in spec.split("+"):
        token = raw.strip().upper()
        if token in {"CTRL", "CONTROL"}:
            mods |= MOD_CONTROL
        elif token == "ALT":
            mods |= MOD_ALT
        elif token == "SHIFT":
            mods |= MOD_SHIFT
        elif token in {"WIN", "SUPER"}:
            mods |= MOD_WIN
        else:
            key_part = token

    if not key_part:
        raise ValueError(f"Invalid hotkey spec (no main key): {spec}")

    if len(key_part) == 1 and ("A" <= key_part <= "Z" or "0" <= key_part <= "9"):
        vk = ord(key_part)
    elif key_part.startswith("F") and key_part[1:].isdigit():
        f_num = int(key_part[1:])
        if not 1 <= f_num <= 12:
            raise ValueError(f"Unsupported function key: {key_part}")
        vk = 0x70 + (f_num - 1)
    else:
        raise ValueError(f"Unsupported hotkey key: {key_part} in {spec}")

    return mods, vk


class GlobalHotkeyListener:
    """Runs Win32 RegisterHotKey loop on a daemon thread, independent of camera/OpenCV."""

    def __init__(
        self,
        pause_spec: str,
        exit_spec: str,
        on_pause: callable,
        on_exit: callable,
    ) -> None:
        self.pause_spec = pause_spec
        self.exit_spec = exit_spec
        self.on_pause = on_pause
        self.on_exit = on_exit
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self.error: str | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            self.error = "Global hotkeys are only supported on Windows."
            return
        self._thread = threading.Thread(target=self._run, name="hotkey-listener", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        if self._thread_id is not None and sys.platform == "win32":
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.5)

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = kernel32.GetCurrentThreadId()

        try:
            pause_mods, pause_vk = parse_hotkey(self.pause_spec)
            exit_mods, exit_vk = parse_hotkey(self.exit_spec)
        except ValueError as exc:
            self.error = str(exc)
            self._ready.set()
            return

        ok_pause = bool(user32.RegisterHotKey(None, HOTKEY_ID_PAUSE, pause_mods, pause_vk))
        ok_exit = bool(user32.RegisterHotKey(None, HOTKEY_ID_EXIT, exit_mods, exit_vk))
        if not ok_pause or not ok_exit:
            self.error = (
                f"RegisterHotKey failed (pause={ok_pause} [{self.pause_spec}], "
                f"exit={ok_exit} [{self.exit_spec}]). Another app may hold one of them."
            )
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    if msg.wParam == HOTKEY_ID_PAUSE:
                        self.on_pause()
                    elif msg.wParam == HOTKEY_ID_EXIT:
                        self.on_exit()
        finally:
            if ok_pause:
                user32.UnregisterHotKey(None, HOTKEY_ID_PAUSE)
            if ok_exit:
                user32.UnregisterHotKey(None, HOTKEY_ID_EXIT)


def ensure_model(model_path: Path, download: bool) -> Path:
    if model_path.exists():
        return model_path
    if not download:
        raise FileNotFoundError(
            f"Model file not found: {model_path}\n"
            f"Run with --download-model or download manually from:\n  {MODEL_DOWNLOAD_URL}"
        )
    model_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[INFO] Downloading hand_landmarker.task to {model_path} ...")
    urllib.request.urlretrieve(MODEL_DOWNLOAD_URL, model_path)
    print(f"[INFO] Model downloaded ({model_path.stat().st_size / (1024 * 1024):.1f} MB).")
    return model_path


def _dist2d(a, b) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def palm_center(landmarks) -> tuple[float, float]:
    ids = (0, 5, 9, 13, 17)
    x = sum(landmarks[i].x for i in ids) / len(ids)
    y = sum(landmarks[i].y for i in ids) / len(ids)
    return x, y


def hand_scale(landmarks) -> float:
    """Scale metric based on wrist-to-middle-MCP and palm width."""
    return max(_dist2d(landmarks[0], landmarks[9]), _dist2d(landmarks[5], landmarks[17]))


def pinch_ratio(landmarks) -> float:
    """Thumb-tip (4) to index-tip (8) distance normalized by hand scale."""
    scale = hand_scale(landmarks)
    if scale < 1e-4:
        return 9.9
    return _dist2d(landmarks[4], landmarks[8]) / scale


class InputGuard:
    """Pauses gesture recognition after real mouse or keyboard activity.

    Uses Win32 GetLastInputInfo outside cursor mode (catches mouse movement, clicks,
    wheel, and keystrokes) and GetAsyncKeyState during cursor mode (where our own
    SetCursorPos updates GetLastInputInfo every frame; physical mouse movement is
    already caught by mouse_override_px).
    """

    def __init__(
        self,
        cfg: dict,
        tick_fn=get_last_input_tick,
        pressed_fn=is_physical_input_pressed,
    ) -> None:
        self._tick_fn = tick_fn
        self._pressed_fn = pressed_fn
        self.enabled = True
        self.seconds = 10.0
        self.guard_until = 0.0
        self.self_ignore_until = 0.0
        self.last_seen_tick: int | None = None
        self._was_active = False
        self.apply_config(cfg)
        self.sync_tick()

    def apply_config(self, cfg: dict) -> None:
        ig = cfg.get("input_guard", {})
        self.enabled = bool(ig.get("enabled", True))
        self.seconds = max(0.0, float(ig.get("seconds", 10.0)))
        if not self.enabled or self.seconds <= 0.0:
            self.guard_until = 0.0
            self._was_active = False

    def sync_tick(self) -> None:
        self.last_seen_tick = self._tick_fn()

    def active(self, now: float) -> bool:
        return self.enabled and self.seconds > 0.0 and now < self.guard_until

    def remaining(self, now: float) -> float:
        if not self.enabled:
            return 0.0
        return max(0.0, self.guard_until - now)

    def mark_self_input(self, now: float, grace_s: float = 0.25) -> None:
        """Ignore async tick updates caused by our own SendInput / SetCursorPos."""
        self.self_ignore_until = max(self.self_ignore_until, now + grace_s)
        self.sync_tick()

    def trigger(self, now: float, seconds: float | None = None) -> None:
        if not self.enabled:
            return
        dur = self.seconds if seconds is None else max(0.0, float(seconds))
        if dur <= 0.0:
            return
        self.guard_until = max(self.guard_until, now + dur)
        self.sync_tick()

    def clear(self, now: float, grace_s: float = 0.25) -> None:
        self.guard_until = 0.0
        self._was_active = False
        self.mark_self_input(now, grace_s=grace_s)

    def poll(self, now: float, in_cursor: bool = False) -> tuple[bool, str | None, bool]:
        """Poll for physical mouse/keyboard activity.

        Returns (is_guarded, entered_reason, exited).
        """
        if not self.enabled or self.seconds <= 0.0:
            exited = self._was_active
            self._was_active = False
            return False, None, exited

        entered_reason: str | None = None
        if now < self.self_ignore_until:
            self.sync_tick()
        elif in_cursor:
            if self._pressed_fn():
                was_on = now < self.guard_until
                self.guard_until = now + self.seconds
                self.sync_tick()
                if not was_on:
                    entered_reason = "key_or_button"
            else:
                self.sync_tick()
        else:
            cur_tick = self._tick_fn()
            if cur_tick is not None:
                if self.last_seen_tick is not None and cur_tick != self.last_seen_tick:
                    was_on = now < self.guard_until
                    self.guard_until = now + self.seconds
                    if not was_on:
                        entered_reason = "mouse_or_keyboard"
                self.last_seen_tick = cur_tick

        is_on = now < self.guard_until
        exited = self._was_active and not is_on
        self._was_active = is_on
        return is_on, entered_reason, exited


class OneEuroFilter:
    """Low-latency adaptive smoothing filter (eliminates cursor jitter while staying responsive)."""

    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.03, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._x_prev: float | None = None
        self._dx_prev = 0.0
        self._t_prev: float | None = None

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = 0.0
        self._t_prev = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(1e-4, cutoff))
        return 1.0 / (1.0 + tau / max(1e-4, dt))

    def filter(self, t: float, x: float) -> float:
        if self._t_prev is None or self._x_prev is None:
            self._t_prev = t
            self._x_prev = x
            self._dx_prev = 0.0
            return x
        dt = max(1e-4, t - self._t_prev)
        self._t_prev = t

        dx = (x - self._x_prev) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        edx = a_d * dx + (1.0 - a_d) * self._dx_prev
        self._dx_prev = edx

        cutoff = self.min_cutoff + self.beta * abs(edx)
        a = self._alpha(cutoff, dt)
        out = a * x + (1.0 - a) * self._x_prev
        self._x_prev = out
        return out


class TaskViewCursor:
    """Maps index fingertip to screen coordinates with 1-Euro smoothing and pinch-freeze."""

    def __init__(self, cfg: dict, screen_size: tuple[int, int]) -> None:
        self.screen_w, self.screen_h = screen_size
        self.fx = OneEuroFilter()
        self.fy = OneEuroFilter()
        self.last_pos: tuple[int, int] = (self.screen_w // 2, self.screen_h // 2)
        self.has_mapped_pos = False
        self.pinch_frames = 0
        self.pinch_latched = False
        self.apply_config(cfg)

    def apply_config(self, cfg: dict) -> None:
        c = cfg.get("cursor", {})
        self.enabled = bool(c.get("enabled_in_task_view", True))
        self.x_min = float(c.get("x_min", 0.46))
        self.x_max = float(c.get("x_max", 0.86))
        self.y_min = float(c.get("y_min", 0.36))
        self.y_max = float(c.get("y_max", 0.72))
        self.min_hand_size = float(c.get("min_hand_size", 0.085))
        self.freeze_on_peace = bool(c.get("freeze_on_peace", True))
        self.pinch_click_ratio = float(c.get("pinch_click_ratio", 0.36))
        self.pinch_freeze_ratio = float(c.get("pinch_freeze_ratio", 0.44))
        self.pinch_confirm_frames = int(c.get("pinch_confirm_frames", 3))
        self.pinch_box_margin = float(c.get("pinch_box_margin", 0.08))
        self.snap_assist_half_screen = bool(c.get("snap_assist_half_screen", True))
        self.snap_assist_half_pad = max(0.0, min(0.15, float(c.get("snap_assist_half_pad", 0.02))))
        self.mouse_override_px = float(c.get("mouse_override_px", 45.0))
        self.mouse_yield_s = float(c.get("mouse_yield_seconds", 3.0))
        self.no_hand_exit_s = float(c.get("no_hand_exit_seconds", 2.5))
        min_c = float(c.get("one_euro_min_cutoff", 0.9))
        beta = float(c.get("one_euro_beta", 0.05))
        d_c = float(c.get("one_euro_d_cutoff", 1.0))
        self.fx.min_cutoff = self.fy.min_cutoff = min_c
        self.fx.beta = self.fy.beta = beta
        self.fx.d_cutoff = self.fy.d_cutoff = d_c

    def reset(self) -> None:
        self.fx.reset()
        self.fy.reset()
        self.has_mapped_pos = False
        self.pinch_frames = 0
        self.pinch_latched = False

    def in_pinch_zone(self, ix: float, iy: float) -> bool:
        """Return True when the index fingertip is inside the cursor box (+margin)."""
        if self.pinch_box_margin < 0.0:
            return True
        m = self.pinch_box_margin
        return (
            (self.x_min - m) <= ix <= (self.x_max + m)
            and (self.y_min - m) <= iy <= (self.y_max + m)
        )

    def x_range_for_snap(self, snap_side: str | None) -> tuple[float, float] | None:
        """Return normalized screen X range for Snap Assist opposite-half mapping."""
        if not self.snap_assist_half_screen or snap_side not in {"left", "right"}:
            return None
        pad = self.snap_assist_half_pad
        if snap_side == "left":
            return (0.5 + pad, 1.0 - pad)
        return (pad, 0.5 - pad)

    def update(
        self,
        now: float,
        ix: float,
        iy: float,
        p_ratio: float,
        allow_click: bool,
        external_freeze: bool = False,
        x_range: tuple[float, float] | None = None,
    ) -> tuple[tuple[int, int], bool, bool]:
        """Update cursor state.

        Returns ((sx, sy), frozen, pinch_clicked).
        """
        frozen = external_freeze or (p_ratio < self.pinch_freeze_ratio)
        if not frozen:
            nx = (ix - self.x_min) / max(1e-4, self.x_max - self.x_min)
            ny = (iy - self.y_min) / max(1e-4, self.y_max - self.y_min)
            nx = max(0.0, min(1.0, nx))
            ny = max(0.0, min(1.0, ny))
            if x_range is not None:
                lo, hi = x_range
                target_x = (lo + nx * (hi - lo)) * (self.screen_w - 1)
            else:
                target_x = nx * (self.screen_w - 1)
            sx = self.fx.filter(now, target_x)
            sy = self.fy.filter(now, ny * (self.screen_h - 1))
            self.last_pos = (int(round(sx)), int(round(sy)))
            self.has_mapped_pos = True

        clicked = False
        can_click = allow_click and self.has_mapped_pos and self.in_pinch_zone(ix, iy)
        if not can_click:
            self.pinch_frames = 0
            if p_ratio > self.pinch_freeze_ratio:
                self.pinch_latched = False
            return self.last_pos, frozen, False

        if p_ratio <= self.pinch_click_ratio:
            if not self.pinch_latched:
                self.pinch_frames += 1
                if self.pinch_frames >= self.pinch_confirm_frames:
                    self.pinch_latched = True
                    self.pinch_frames = 0
                    clicked = True
        elif p_ratio > self.pinch_freeze_ratio:
            self.pinch_frames = 0
            self.pinch_latched = False
        else:
            self.pinch_frames = 0

        return self.last_pos, frozen, clicked


def get_finger_states(landmarks) -> dict[str, str]:
    """Return per-finger state ('U'=extended, 'C'=curled, '-'=mid) using angle-tolerant ratios."""
    wrist = landmarks[0]
    scale = hand_scale(landmarks)
    if scale < 1e-4:
        return {"T": "-", "I": "-", "M": "-", "R": "-", "P": "-"}

    def finger_state(tip_idx: int, pip_idx: int, mcp_idx: int) -> str:
        tip_d = _dist2d(landmarks[tip_idx], wrist)
        pip_d = _dist2d(landmarks[pip_idx], wrist)
        mcp_d = _dist2d(landmarks[mcp_idx], wrist)
        if tip_d > pip_d * 1.10 and tip_d > mcp_d * 1.25:
            return "U"
        if tip_d < pip_d * 1.06 or tip_d < mcp_d * 1.22:
            return "C"
        return "-"

    thumb_tip_d = _dist2d(landmarks[4], landmarks[17])
    thumb_ip_d = _dist2d(landmarks[3], landmarks[17])
    if thumb_tip_d > thumb_ip_d * 1.08 and thumb_tip_d > scale * 0.78:
        thumb = "U"
    elif thumb_tip_d < thumb_ip_d * 1.05 or thumb_tip_d < scale * 0.68:
        thumb = "C"
    else:
        thumb = "-"

    return {
        "T": thumb,
        "I": finger_state(8, 6, 5),
        "M": finger_state(12, 10, 9),
        "R": finger_state(16, 14, 13),
        "P": finger_state(20, 18, 17),
    }


def classify_static_pose(
    landmarks,
    states: dict[str, str] | None = None,
    mode: str = "normal",
) -> str | None:
    """Balanced scale-invariant static pose classifier.

    In 'normal' mode: 'open_palm', 'peace', 'fist', 'shaka', or None.
    In 'picker' mode: 'open_palm', 'one', 'two', 'three', 'four', 'fist', 'shaka', or None.
    """
    s = states if states is not None else get_finger_states(landmarks)
    t, i, m, r, p = s["T"], s["I"], s["M"], s["R"], s["P"]

    if mode == "picker":
        if i == "U" and m == "U" and r == "U" and p == "U" and t == "U":
            return "open_palm"
        if i == "U" and m == "U" and r == "U" and p == "U" and t != "U":
            return "four"
        if i == "U" and m == "U" and r == "U" and p != "U":
            return "three"
        if i == "U" and m == "U" and r != "U" and p != "U":
            return "two"
        if i == "U" and m != "U" and r != "U" and p != "U":
            return "one"
        if t == "U" and p == "U" and i != "U" and m != "U" and r != "U":
            return "shaka"
        if i == "C" and m == "C" and r == "C" and p == "C" and t != "U":
            return "fist"
        return None

    if i == "U" and m == "U" and r == "U" and p == "U" and t != "C":
        return "open_palm"
    if i == "U" and m == "U" and r != "U" and p != "U":
        return "peace"
    if t == "U" and p == "U" and i != "U" and m != "U" and r != "U":
        return "shaka"
    if i == "C" and m == "C" and r == "C" and p == "C" and t != "U":
        return "fist"
    return None


class GestureStateMachine:
    """Anti-false-positive state machine for discrete desktop window gestures."""

    def __init__(self, cfg: dict) -> None:
        self.paused = False
        self.standby = True
        self.picker_mode = False
        self.task_view_mode = False
        self.snap_assist_mode = False
        self.snap_side: str | None = None
        self.last_hand_time = -1e9
        self.last_action_time = -1e9
        self.last_swipe_time = -1e9
        self.picker_entered_at = -1e9
        self.task_view_entered_at = -1e9
        self.snap_assist_entered_at = -1e9

        self.current_pose: str | None = None
        self.hold_count = 0
        self.hold_miss_count = 0
        self.latched_pose: str | None = None
        self.release_count = 0
        self.palm_history: deque[tuple[float, float, float]] = deque()
        self.last_event_text = "none"
        self.last_action_mode = "normal"
        self.last_dx = 0.0
        self.apply_config(cfg)

    def apply_config(self, cfg: dict) -> None:
        th = cfg["thresholds"]
        self.confirm_frames = int(th["confirm_frames"])
        self.open_palm_confirm_frames = int(th.get("open_palm_confirm_frames", self.confirm_frames))
        self.hold_miss_tolerance = int(th.get("hold_miss_tolerance", 2))
        self.hold_max_dx = float(th.get("hold_max_dx", 0.04))
        self.pause_confirm_frames = int(th["pause_confirm_frames"])
        self.require_pose_release = bool(th.get("require_pose_release", True))
        self.release_frames = int(th.get("release_frames", 3))
        self.cooldown_s = float(th["cooldown_seconds"])
        self.swipe_cooldown_s = float(th["swipe_cooldown_seconds"])
        self.swipe_window_s = float(th["swipe_window_seconds"])
        self.swipe_min_dx = float(th["swipe_min_dx"])
        self.swipe_min_speed = float(th.get("swipe_min_speed", 0.28))
        self.snap_assist_swipe_min_dx = float(th.get("snap_assist_swipe_min_dx", 0.11))
        self.snap_assist_swipe_min_speed = float(th.get("snap_assist_swipe_min_speed", 0.42))
        self.swipe_max_dy_ratio = float(th["swipe_max_dy_ratio"])
        self.auto_standby_s = float(th["auto_standby_seconds"])
        self.picker_timeout_s = float(th.get("picker_timeout_seconds", 12.0))
        self.task_view_timeout_s = float(th["task_view_timeout_seconds"])
        self.snap_assist_timeout_s = float(th.get("snap_assist_timeout_seconds", 12.0))
        self.mappings = cfg["mappings"]

    def toggle_pause(self, source: str = "hotkey") -> bool:
        self.paused = not self.paused
        self.hold_count = 0
        self.hold_miss_count = 0
        self.current_pose = None
        self.palm_history.clear()
        if self.paused:
            self.picker_mode = False
            self.task_view_mode = False
            self.snap_assist_mode = False
            self.snap_side = None
        state = "PAUSED" if self.paused else "ACTIVE"
        self.last_event_text = f"{state} ({source})"
        return self.paused

    def cooldown_remaining(self, now: float) -> float:
        return max(0.0, self.cooldown_s - (now - self.last_action_time))

    def _pause_gestures(self) -> set[str]:
        return {
            g for mode_map in self.mappings.values()
            for g, a in mode_map.items()
            if a == "toggle_pause"
        }

    def _required_frames(self, pose: str) -> int:
        if pose in self._pause_gestures():
            return self.pause_confirm_frames
        if pose == "open_palm":
            return self.open_palm_confirm_frames
        return self.confirm_frames

    def hold_progress(self) -> float:
        if not self.current_pose:
            return 0.0
        req = self._required_frames(self.current_pose)
        return min(1.0, self.hold_count / max(1, req))

    def reset_transient(self) -> None:
        """Clear transient state (used when switching DRY-RUN <> LIVE or after mouse pick)."""
        self.picker_mode = False
        self.task_view_mode = False
        self.snap_assist_mode = False
        self.snap_side = None
        self.hold_count = 0
        self.hold_miss_count = 0
        self.current_pose = None
        self.latched_pose = None
        self.release_count = 0
        self.palm_history.clear()
        self.last_dx = 0.0

    def is_cursor_mode(self) -> bool:
        return self.task_view_mode or self.snap_assist_mode

    def mode_name(self) -> str:
        if self.picker_mode and "picker" in self.mappings:
            return "picker"
        if self.snap_assist_mode and "snap_assist" in self.mappings:
            return "snap_assist"
        if self.task_view_mode and "task_view" in self.mappings:
            return "task_view"
        return "normal"

    def _check_mode_timeouts(self, now: float) -> None:
        if self.picker_mode and (now - self.picker_entered_at >= self.picker_timeout_s):
            self.picker_mode = False
        if self.task_view_mode and (now - self.task_view_entered_at >= self.task_view_timeout_s):
            self.task_view_mode = False
        if self.snap_assist_mode and (now - self.snap_assist_entered_at >= self.snap_assist_timeout_s):
            self.snap_assist_mode = False
            self.snap_side = None

    def update_no_hand(self, now: float) -> None:
        self.current_pose = None
        self.hold_count = 0
        self.hold_miss_count = 0
        self.latched_pose = None
        self.release_count = 0
        self.last_dx = 0.0
        self.palm_history.clear()
        if now - self.last_hand_time >= self.auto_standby_s:
            self.standby = True
        self._check_mode_timeouts(now)

    def update_hand(self, now: float, pose: str | None, px: float, py: float) -> tuple[str, str] | None:
        """Process one valid hand observation.

        Returns (gesture_name, action_name) when an action should fire, else None.
        """
        self.last_hand_time = now
        self.standby = False
        self._check_mode_timeouts(now)

        # Release latch: require consecutive frames away from the last triggered static pose
        if self.latched_pose is not None:
            if pose == self.latched_pose:
                self.release_count = 0
            else:
                self.release_count += 1
                if self.release_count >= self.release_frames:
                    self.latched_pose = None
                    self.release_count = 0

        if not self.paused:
            self.palm_history.append((now, px, py))
            cutoff = now - self.swipe_window_s
            while self.palm_history and self.palm_history[0][0] < cutoff:
                self.palm_history.popleft()
            if len(self.palm_history) >= 2:
                self.last_dx = self.palm_history[-1][1] - self.palm_history[0][1]
            else:
                self.last_dx = 0.0

            swipe = self._detect_swipe(now)
            if swipe is not None:
                self.palm_history.clear()
                self.current_pose = None
                self.hold_count = 0
                mode_before = self.mode_name()
                action = self.mappings[mode_before].get(swipe)
                if action:
                    self.last_swipe_time = now
                    self.last_action_time = now
                    self.last_action_mode = mode_before
                    if self.picker_mode:
                        self.picker_entered_at = now
                    if self.task_view_mode:
                        self.task_view_entered_at = now
                    if action in {"snap_left", "snap_right"} and "snap_assist" in self.mappings:
                        self.snap_assist_mode = True
                        self.snap_assist_entered_at = now
                        self.snap_side = "left" if action == "snap_left" else "right"
                    self.last_event_text = f"{swipe} -> {action}"
                    return swipe, action
        else:
            self.last_dx = 0.0

        # Static hold confirmation (do not accumulate during cooldown or while hand is swiping/moving)
        if now - self.last_action_time < self.cooldown_s:
            self.current_pose = None
            self.hold_count = 0
            self.hold_miss_count = 0
            return None

        if not self.paused and abs(self.last_dx) > self.hold_max_dx:
            self.current_pose = None
            self.hold_count = 0
            self.hold_miss_count = 0
            return None

        # Ignore unmapped static poses (e.g. neutral 'fist') so the progress bar never misleads
        active_map = self.mappings[self.mode_name()]
        if pose is None or pose not in active_map or (self.paused and pose not in self._pause_gestures()):
            # Grace tolerance: allow a few brief blurry/ambiguous frames without wiping hold progress
            if pose is None and self.current_pose is not None and self.hold_miss_count < self.hold_miss_tolerance:
                self.hold_miss_count += 1
                return None
            self.current_pose = None
            self.hold_count = 0
            self.hold_miss_count = 0
            return None

        if self.require_pose_release and pose == self.latched_pose:
            self.current_pose = None
            self.hold_count = 0
            self.hold_miss_count = 0
            return None

        if pose == self.current_pose:
            self.hold_count += 1
            self.hold_miss_count = 0
        else:
            self.current_pose = pose
            self.hold_count = 1
            self.hold_miss_count = 0

        req = self._required_frames(pose)
        if self.hold_count < req:
            return None

        mode_before = self.mode_name()
        action = self.mappings[mode_before].get(pose)
        if not action:
            return None

        self.hold_count = 0
        self.hold_miss_count = 0
        self.current_pose = None
        self.palm_history.clear()
        self.last_action_time = now
        self.last_action_mode = mode_before
        if self.require_pose_release:
            self.latched_pose = pose
            self.release_count = 0

        if action == "toggle_pause":
            self.toggle_pause(source=f"gesture:{pose}")
            return pose, action

        if action == "open_picker":
            self.picker_mode = True
            self.picker_entered_at = now
        elif action == "close_picker" or action.startswith("pick_"):
            self.picker_mode = False
        elif action == "task_view":
            self.task_view_mode = True
            self.task_view_entered_at = now
            self.snap_assist_mode = False
            self.snap_side = None
        elif action in {"enter", "escape", "left_click"}:
            self.task_view_mode = False
            self.snap_assist_mode = False
            self.snap_side = None

        self.last_event_text = f"{pose} -> {action}"
        return pose, action

    def _detect_swipe(self, now: float) -> str | None:
        if now - self.last_swipe_time < self.swipe_cooldown_s:
            return None
        if now - self.last_action_time < self.swipe_cooldown_s:
            return None
        if len(self.palm_history) < 4:
            return None

        t0, x0, y0 = self.palm_history[0]
        _, x1, y1 = self.palm_history[-1]
        dt = now - t0
        if dt < 0.12:
            return None

        dx = x1 - x0
        dy = abs(y1 - y0)
        speed = abs(dx) / dt
        min_dx = self.snap_assist_swipe_min_dx if self.snap_assist_mode else self.swipe_min_dx
        min_speed = self.snap_assist_swipe_min_speed if self.snap_assist_mode else self.swipe_min_speed
        if abs(dx) >= min_dx and speed >= min_speed and dy <= abs(dx) * self.swipe_max_dy_ratio:
            return "swipe_right" if dx > 0 else "swipe_left"
        return None


def _in_roi(px: float, py: float, roi_cfg: dict) -> bool:
    if not roi_cfg.get("enabled", False):
        return True
    return (
        float(roi_cfg["x_min"]) <= px <= float(roi_cfg["x_max"])
        and float(roi_cfg["y_min"]) <= py <= float(roi_cfg["y_max"])
    )


def _draw_overlay(
    cv2,
    frame,
    sm: GestureStateMachine,
    roi_cfg: dict,
    landmarks,
    fps: float,
    dry_run: bool,
    telemetry: dict,
    now: float,
    toast_text: str,
) -> None:
    h, w = frame.shape[:2]

    # Active ROI box
    if roi_cfg.get("enabled", False):
        x1 = int(float(roi_cfg["x_min"]) * w)
        y1 = int(float(roi_cfg["y_min"]) * h)
        x2 = int(float(roi_cfg["x_max"]) * w)
        y2 = int(float(roi_cfg["y_max"]) * h)
        roi_color = (80, 210, 120) if telemetry["gate"] == "OK" else (90, 90, 95)
        cv2.rectangle(frame, (x1, y1), (x2, y2), roi_color, 1)
        cv2.putText(frame, "ACTIVE ZONE (top masked: head-scratch | bottom: phone)", (x1 + 6, y1 + 17),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (165, 165, 170), 1)

    # Task View / Snap Assist cursor mapping box
    if sm.is_cursor_mode() and telemetry.get("cursor_box"):
        cx1, cy1, cx2, cy2 = telemetry["cursor_box"]
        cv2.rectangle(
            frame,
            (int(cx1 * w), int(cy1 * h)),
            (int(cx2 * w), int(cy2 * h)),
            (40, 200, 255),
            2,
        )
        zone_lbl = (
            f"SNAP CURSOR ({'R' if sm.snap_side == 'left' else 'L'} HALF)"
            if sm.snap_assist_mode and sm.snap_side in {"left", "right"}
            else ("SNAP ASSIST CURSOR" if sm.snap_assist_mode else "TASK VIEW CURSOR")
        )
        cv2.putText(
            frame,
            zone_lbl,
            (int(cx1 * w) + 6, int(cy1 * h) + 17),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (40, 200, 255),
            1,
        )

    # Skeleton
    if landmarks is not None:
        pts = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
        edge_color = (0, 220, 160) if telemetry["gate"] == "OK" else (0, 120, 220)
        for a, b in HAND_CONNECTIONS:
            cv2.line(frame, pts[a], pts[b], edge_color, 2)
        for p in pts:
            cv2.circle(frame, p, 3, (255, 255, 255), -1)

    if sm.is_cursor_mode() and landmarks is not None:
        idx_px = (int(landmarks[8].x * w), int(landmarks[8].y * h))
        th_px = (int(landmarks[4].x * w), int(landmarks[4].y * h))
        ring_col = (0, 165, 255) if telemetry.get("frozen") else (70, 220, 110)
        cv2.line(frame, th_px, idx_px, ring_col, 2)
        cv2.circle(frame, idx_px, 10, ring_col, 2)

    # Top status bar
    guard_s = float(telemetry.get("guard_s", 0.0))
    if sm.paused:
        status_label, status_color = "PAUSED", (60, 80, 235)
    elif guard_s > 0.0:
        status_label, status_color = f"GUARD {guard_s:.1f}s", (35, 166, 245)
    elif sm.picker_mode:
        status_label, status_color = "PICKER", (40, 200, 255)
    elif sm.snap_assist_mode:
        status_label, status_color = "SNAP ASSIST", (60, 210, 255)
    elif sm.task_view_mode:
        status_label, status_color = "TASK VIEW", (40, 180, 255)
    elif sm.standby:
        status_label, status_color = "STANDBY", (180, 180, 180)
    else:
        status_label, status_color = "ACTIVE", (70, 220, 110)

    mode_tag = "DRY-RUN" if dry_run else "LIVE"
    mode_color = (80, 200, 255) if dry_run else (60, 90, 255)
    cv2.rectangle(frame, (0, 0), (w, 80), (18, 18, 22), -1)
    cv2.putText(frame, f"{status_label}", (12, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.65, status_color, 2)
    cv2.putText(frame, f"[{mode_tag}]", (150, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.58, mode_color, 2)
    cv2.putText(frame, f"FPS:{fps:.0f}", (w - 92, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (210, 210, 210), 1)

    pose_text = telemetry["raw_pose"] or "-"
    cd = sm.cooldown_remaining(now)
    cd_str = f"  cd:{cd:.1f}s" if cd > 0 else ""
    if telemetry["raw_pose"] and telemetry["raw_pose"] not in sm.mappings[sm.mode_name()]:
        pose_tag = f"{pose_text}(neutral)"
    elif sm.require_pose_release and sm.latched_pose == telemetry["raw_pose"] and sm.latched_pose is not None:
        pose_tag = f"{pose_text}[RELEASE]"
    else:
        pose_tag = pose_text
    cv2.putText(
        frame,
        f"pose:{pose_tag}  last:{sm.last_event_text}{cd_str}",
        (12, 48),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (235, 235, 235),
        1,
    )
    extra = (
        f"pinch:{telemetry['pinch']:.2f} ({telemetry.get('cx', 0)},{telemetry.get('cy', 0)})"
        f"{' [' + telemetry['freeze_reason'] + ']' if telemetry.get('freeze_reason') else ''}"
        if sm.is_cursor_mode()
        else f"dx:{sm.last_dx:+.2f}"
    )
    cv2.putText(
        frame,
        f"gate:{telemetry['gate']}  fingers:{telemetry['fingers']}  palm:({telemetry['px']:.2f},{telemetry['py']:.2f})  "
        f"size:{telemetry['size']:.2f}  {extra}",
        (12, 70),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.40,
        (185, 190, 200),
        1,
    )

    # Bottom key-hint bar + hold progress
    cv2.rectangle(frame, (0, h - 38), (w, h), (18, 18, 22), -1)
    hint = toast_text or "d:dry/live  +/-:sens  p:pause  r:reload  m:mark  q:quit | Ctrl+Alt+G/K"
    cv2.putText(frame, hint, (12, h - 22), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (210, 215, 225), 1)

    prog = sm.hold_progress()
    if prog > 0:
        bar_w = int((w - 24) * prog)
        cv2.rectangle(frame, (12, h - 12), (w - 12, h - 5), (50, 50, 55), -1)
        cv2.rectangle(frame, (12, h - 12), (12 + bar_w, h - 5), status_color, -1)


def ensure_default_config(config_path: Path) -> Path:
    """Copy bundled default config.json next to a frozen executable if missing."""
    if config_path.exists():
        return config_path
    bundled = BUNDLE_DIR / "config.json"
    if bundled.exists() and bundled.resolve() != config_path.resolve():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(bundled.read_text(encoding="utf-8"), encoding="utf-8")
    return config_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Minimal discrete hand-gesture window switcher MVP.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to config.json.")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG_PATH, help="Path to debug JSONL event log.")
    parser.add_argument("--camera", type=int, default=None, help="Override camera index from config.")
    parser.add_argument("--dry-run", action="store_true", help="Start in dry-run (press 'd' to toggle live).")
    parser.add_argument("--no-preview", action="store_true", help="Run headless without OpenCV preview window.")
    parser.add_argument("--diag", action="store_true", help="Enable 1Hz diag telemetry logging to debug_events.jsonl.")
    parser.add_argument("--trace", type=Path, default=None, help="Record privacy-free ~12Hz skeleton/action trace JSONL.")
    parser.add_argument("--control-stdin", action="store_true", help="Read JSON control commands from stdin and emit STATE lines.")
    parser.add_argument("--download-model", action="store_true", help="Auto-download hand_landmarker.task if missing.")
    parser.add_argument("--max-frames", type=int, default=0, help="Stop automatically after N frames (0=infinite).")
    args = parser.parse_args(argv)

    ensure_default_config(args.config)
    cfg = load_config(args.config)
    cam_cfg = cfg["camera"]
    model_cfg = cfg["model"]
    roi_cfg = cfg["roi"]
    hotkey_cfg = cfg["hotkeys"]
    diag_enabled = bool(args.diag or cfg.get("logging", {}).get("diag", False))
    log_max_bytes = int(cfg.get("logging", {}).get("max_bytes", 5 * 1024 * 1024))
    standby_sleep_s = float(cfg.get("power", {}).get("standby_sleep_seconds", 0.04))
    cam_index = cam_cfg["index"] if args.camera is None else args.camera

    model_path = ensure_model(SCRIPT_DIR / model_cfg["path"], download=args.download_model)
    logger = EventLogger(args.log, max_bytes=log_max_bytes)
    trace_path = args.trace if args.trace is not None else (SCRIPT_DIR / str(cfg.get("logging", {}).get("trace_path", "session_trace.jsonl")))
    tracer = TraceRecorder(trace_path)
    if args.trace is not None or bool(cfg.get("logging", {}).get("trace", False)):
        tracer.start(time.perf_counter(), reset_file=True)
        print(f"[INFO] Skeleton trace recording ON -> {trace_path}")

    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    sm = GestureStateMachine(cfg)
    controller = WindowController(dry_run=args.dry_run)
    cursor = TaskViewCursor(cfg, get_screen_size())
    input_guard = InputGuard(cfg)
    stop_event = threading.Event()
    state_lock = threading.Lock()
    toast_text = ""
    toast_until = 0.0
    picker: WindowPickerOverlay | None = None
    picker_windows: list[dict] = []
    picker_page = 0
    picker_visible = False
    was_task_view = False
    was_snap_side: str | None = None
    last_written_cursor: tuple[int, int] | None = None
    cursor_yield_until = 0.0
    cursor_no_hand_since: float | None = None
    last_emitted_state: str | None = None
    reload_requested = threading.Event()

    def current_state_key(now_ts: float) -> str:
        if sm.paused:
            return "PAUSED"
        if input_guard.active(now_ts) or now_ts < cursor_yield_until:
            return "YIELD"
        if sm.snap_assist_mode:
            return "SNAP_ASSIST"
        if sm.task_view_mode:
            return "TASK_VIEW"
        if sm.picker_mode:
            return "PICKER"
        if sm.standby:
            return "STANDBY"
        return "ACTIVE"

    def emit_state(now_ts: float, force: bool = False) -> None:
        nonlocal last_emitted_state
        if not args.control_stdin:
            return
        state_key = current_state_key(now_ts)
        if not force and state_key == last_emitted_state:
            return
        last_emitted_state = state_key
        print(f"STATE:{json.dumps({'state': state_key, 'dry_run': controller.dry_run})}", flush=True)

    def _control_reader() -> None:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            cmd = msg.get("cmd")
            if cmd == "quit":
                logger.write("exit", source="tray")
                stop_event.set()
                return
            elif cmd == "reload":
                reload_requested.set()
            elif cmd == "pause":
                with state_lock:
                    if not sm.paused:
                        sm.toggle_pause(source="tray")
                logger.write("pause_toggle", source="tray", paused=True)
            elif cmd == "resume":
                with state_lock:
                    if sm.paused:
                        sm.toggle_pause(source="tray")
                    input_guard.clear(time.perf_counter(), grace_s=0.6)
                logger.write("pause_toggle", source="tray", paused=False)
            elif cmd == "toggle_pause":
                with state_lock:
                    paused = sm.toggle_pause(source="tray")
                    if not paused:
                        input_guard.clear(time.perf_counter(), grace_s=0.6)
                logger.write("pause_toggle", source="tray", paused=paused)
            elif cmd == "start_trace":
                tracer.start(time.perf_counter(), reset_file=True)
                logger.write("trace_toggle", enabled=True, path=str(trace_path.name))
            elif cmd == "stop_trace":
                tracer.stop()
                logger.write("trace_toggle", enabled=False)

    if args.control_stdin:
        threading.Thread(target=_control_reader, name="stdin-control", daemon=True).start()

    def set_toast(msg: str, duration: float = 2.0) -> None:
        nonlocal toast_text, toast_until
        toast_text = msg
        toast_until = time.perf_counter() + duration

    def handle_picker_click(win: dict) -> None:
        nonlocal picker_visible
        controller.focus_hwnd(win["hwnd"], win["title"])
        logger.write("window_picked", source="mouse", hwnd=win["hwnd"], title=win["title"], dry_run=controller.dry_run)
        with state_lock:
            sm.reset_transient()
        picker_visible = False
        if picker is not None:
            picker.hide()
        set_toast(f"PICKED: {win['title'][:18]}", 1.5)

    def ensure_picker() -> WindowPickerOverlay:
        nonlocal picker
        if picker is None:
            picker = WindowPickerOverlay(on_click_window=handle_picker_click)
        return picker

    def resize_cursor_box(scale_delta: float) -> tuple[float, float]:
        """Shrink (-) or expand (+) cursor box around its center for live wrist-effort tuning."""
        cx = (cursor.x_min + cursor.x_max) * 0.5
        cy = (cursor.y_min + cursor.y_max) * 0.5
        hw = max(0.06, min(0.32, (cursor.x_max - cursor.x_min) * 0.5 + scale_delta))
        hh = max(0.06, min(0.28, (cursor.y_max - cursor.y_min) * 0.5 + scale_delta))
        cursor.x_min = max(0.0, cx - hw)
        cursor.x_max = min(1.0, cx + hw)
        cursor.y_min = max(0.0, cy - hh)
        cursor.y_max = min(1.0, cy + hh)
        return cursor.x_max - cursor.x_min, cursor.y_max - cursor.y_min

    def _picker_page_slice() -> tuple[list[dict], int, int]:
        total_pages = max(1, (len(picker_windows) + CARDS_PER_PAGE - 1) // CARDS_PER_PAGE)
        idx = picker_page % total_pages
        start = idx * CARDS_PER_PAGE
        return picker_windows[start:start + CARDS_PER_PAGE], idx, total_pages

    def handle_pause() -> None:
        with state_lock:
            paused = sm.toggle_pause(source="hotkey")
            if not paused:
                input_guard.clear(time.perf_counter(), grace_s=0.35)
        logger.write("pause_toggle", source="hotkey", paused=paused)
        print(f"[HOTKEY] {'PAUSED' if paused else 'ACTIVE'}")

    def handle_exit() -> None:
        logger.write("exit", source="hotkey")
        print("[HOTKEY] Emergency exit triggered.")
        stop_event.set()

    hotkeys = GlobalHotkeyListener(
        pause_spec=hotkey_cfg["toggle_pause"],
        exit_spec=hotkey_cfg["emergency_exit"],
        on_pause=handle_pause,
        on_exit=handle_exit,
    )
    hotkeys.start()
    if hotkeys.error:
        print(f"[WARN] {hotkeys.error}")
    else:
        print(f"[INFO] Global hotkeys active: pause={hotkey_cfg['toggle_pause']}  exit={hotkey_cfg['emergency_exit']}")

    options = vision.HandLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=int(model_cfg["num_hands"]),
        min_hand_detection_confidence=float(model_cfg["min_hand_detection_confidence"]),
        min_hand_presence_confidence=float(model_cfg["min_hand_presence_confidence"]),
        min_tracking_confidence=float(model_cfg["min_tracking_confidence"]),
    )

    cap = cv2.VideoCapture(cam_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        hotkeys.stop()
        raise RuntimeError(f"Failed to open camera index {cam_index}.")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(cam_cfg["width"]))
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(cam_cfg["height"]))
    cap.set(cv2.CAP_PROP_FPS, int(cam_cfg["fps"]))

    logger.write("session_start", camera=cam_index, dry_run=args.dry_run, preview=not args.no_preview)
    print(f"[INFO] Started camera {cam_index} (dry_run={args.dry_run}, preview={not args.no_preview}).")
    print(f"[INFO] Debug event log: {args.log}")
    print("[INFO] Gestures (normal): open_palm=Win+Tab | swipe L/R=Snap L/R (+Snap Assist cursor) | peace=Win+Up | shaka=pause")
    print("[INFO] Gestures (task_view/snap_assist): index finger=cursor | pinch or peace=left click | open_palm=Esc")
    print("[INFO] Preview keys: d=dry-run/live | p=pause | r=reload config | m=mark feedback | q=quit")

    window_name = "gesture-desk MVP (Interactive Debug)"
    last_frame_ts = time.perf_counter()
    start_ts = last_frame_ts
    fps = 0.0
    last_ts_ms = -1
    frame_count = 0
    last_diag_ts = 0.0

    try:
        with vision.HandLandmarker.create_from_options(options) as landmarker:
            while not stop_event.is_set():
                ok, frame = cap.read()
                if not ok:
                    continue
                frame_count += 1
                if cam_cfg.get("mirror", True):
                    frame = cv2.flip(frame, 1)

                now = time.perf_counter()
                dt = max(1e-4, now - last_frame_ts)
                last_frame_ts = now
                fps = fps * 0.85 + (1.0 / dt) * 0.15

                is_guarded = False
                guard_entered: str | None = None
                guard_exited = False
                with state_lock:
                    cursor_live = sm.is_cursor_mode() and cursor.enabled and not sm.paused and not controller.dry_run
                    if cursor_live and last_written_cursor is not None:
                        real_x, real_y = get_cursor_pos()
                        if math.hypot(real_x - last_written_cursor[0], real_y - last_written_cursor[1]) > cursor.mouse_override_px:
                            sm.reset_transient()
                            cursor.reset()
                            last_written_cursor = None
                            cursor_no_hand_since = None
                            yield_s = input_guard.seconds if input_guard.enabled else cursor.mouse_yield_s
                            cursor_yield_until = now + yield_s
                            input_guard.trigger(now, seconds=yield_s)
                            logger.write("mouse_yield", real_x=real_x, real_y=real_y, seconds=yield_s)
                            set_toast(f"INPUT GUARD {yield_s:.0f}s (mouse moved)", 2.0)
                            cursor_live = False

                    is_guarded, guard_entered, guard_exited = input_guard.poll(now, in_cursor=cursor_live)
                    if guard_entered is not None:
                        if sm.is_cursor_mode():
                            sm.reset_transient()
                            cursor.reset()
                            last_written_cursor = None
                            cursor_no_hand_since = None
                        else:
                            sm.update_no_hand(now)
                        logger.write("input_guard", reason=guard_entered, seconds=input_guard.seconds)
                        set_toast(f"INPUT GUARD {input_guard.seconds:.0f}s ({guard_entered})", 2.0)
                    elif is_guarded:
                        sm.update_no_hand(now)
                    elif guard_exited:
                        logger.write("input_guard_end")

                skip_inference = args.no_preview and (sm.paused or is_guarded)
                result = None
                if not skip_inference:
                    ts_ms = int((now - start_ts) * 1000)
                    if ts_ms <= last_ts_ms:
                        ts_ms = last_ts_ms + 1
                    last_ts_ms = ts_ms

                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                    result = landmarker.detect_for_video(mp_image, ts_ms)

                landmarks = None
                fired = None
                pinch_clicked = False
                telemetry = {
                    "gate": "GUARD" if is_guarded else "NO_HAND",
                    "px": 0.0,
                    "py": 0.0,
                    "size": 0.0,
                    "raw_pose": None,
                    "fingers": "-----",
                    "pinch": 9.9,
                    "frozen": False,
                    "freeze_reason": "",
                    "guard_s": input_guard.remaining(now),
                    "cx": cursor.last_pos[0],
                    "cy": cursor.last_pos[1],
                    "cursor_box": (cursor.x_min, cursor.y_min, cursor.x_max, cursor.y_max),
                }
                with state_lock:
                    if is_guarded:
                        if result is not None and result.hand_landmarks:
                            landmarks = result.hand_landmarks[0]
                    elif result is not None and result.hand_landmarks:
                        candidate = result.hand_landmarks[0]
                        landmarks = candidate
                        px, py = palm_center(candidate)
                        size = hand_scale(candidate)
                        p_ratio = pinch_ratio(candidate)
                        f_states = get_finger_states(candidate)
                        raw_pose = classify_static_pose(candidate, f_states, mode=sm.mode_name())
                        f_str = "".join(f_states[k] for k in ("T", "I", "M", "R", "P"))
                        telemetry.update({
                            "px": px,
                            "py": py,
                            "size": size,
                            "raw_pose": raw_pose,
                            "fingers": f_str,
                            "pinch": p_ratio,
                        })

                        # Once inside Task View / Snap Assist, allow downward/rightward drift for right hand
                        # while still rejecting left-side static background objects (px < 0.35).
                        in_cursor = sm.is_cursor_mode() and cursor.enabled and not sm.paused
                        min_size = cursor.min_hand_size if in_cursor else float(cfg["thresholds"]["min_hand_size"])
                        in_cursor_zone = (px >= 0.35 and py >= float(roi_cfg["y_min"])) if in_cursor else _in_roi(px, py, roi_cfg)
                        if size < min_size:
                            telemetry["gate"] = "TOO_SMALL"
                            sm.update_no_hand(now)
                        elif not in_cursor_zone:
                            telemetry["gate"] = "OUT_ROI"
                            sm.update_no_hand(now)
                        else:
                            telemetry["gate"] = "OK"
                            cursor_no_hand_since = None
                            if in_cursor and now >= cursor_yield_until:
                                idx_tip = candidate[8]
                                peace_freeze = cursor.freeze_on_peace and (
                                    raw_pose == "peace" or sm.current_pose == "peace"
                                )
                                allow_pinch = (
                                    (now - sm.last_action_time >= sm.cooldown_s)
                                    and (raw_pose != "open_palm")
                                    and not peace_freeze
                                )
                                x_range = cursor.x_range_for_snap(sm.snap_side) if sm.snap_assist_mode else None
                                pos, frozen, pinch_clicked = cursor.update(
                                    now,
                                    idx_tip.x,
                                    idx_tip.y,
                                    p_ratio,
                                    allow_pinch,
                                    external_freeze=peace_freeze,
                                    x_range=x_range,
                                )
                                telemetry["frozen"] = frozen
                                telemetry["cx"], telemetry["cy"] = pos
                                if peace_freeze:
                                    telemetry["freeze_reason"] = "FREEZE:V"
                                elif frozen:
                                    telemetry["freeze_reason"] = "FREEZE:PINCH"
                                controller.set_cursor(pos[0], pos[1])
                                if not controller.dry_run:
                                    last_written_cursor = pos
                                    input_guard.mark_self_input(now, grace_s=0.18)
                                if pinch_clicked:
                                    prev_mode = sm.mode_name()
                                    sm.last_action_time = now
                                    sm.last_action_mode = prev_mode
                                    sm.task_view_mode = False
                                    sm.snap_assist_mode = False
                                    sm.snap_side = None
                                    last_written_cursor = None
                                    sm.last_event_text = f"pinch -> click ({pos[0]},{pos[1]})"
                                    fired = ("pinch", "left_click")
                                else:
                                    fired = sm.update_hand(now, raw_pose, px, py)
                            else:
                                fired = sm.update_hand(now, raw_pose, px, py)
                    else:
                        sm.update_no_hand(now)
                        if sm.is_cursor_mode():
                            if cursor_no_hand_since is None:
                                cursor_no_hand_since = now
                            elif now - cursor_no_hand_since >= cursor.no_hand_exit_s:
                                sm.reset_transient()
                                cursor.reset()
                                last_written_cursor = None
                                cursor_no_hand_since = None
                                logger.write("cursor_auto_exit", reason="no_hand")
                        else:
                            cursor_no_hand_since = None
                        if diag_enabled and sm.is_cursor_mode() and (now - last_diag_ts >= 1.0):
                            last_diag_ts = now
                            logger.write("diag", gate="NO_HAND", mode=sm.mode_name(), raw_pose=None, fingers="-----", hold=0, latched=sm.latched_pose, px=0.0, py=0.0, size=0.0, dx=0.0)

                    if (sm.is_cursor_mode() and not was_task_view) or (sm.snap_assist_mode and sm.snap_side != was_snap_side):
                        cursor.reset()
                        last_written_cursor = None
                        cursor_no_hand_since = None
                    elif not sm.is_cursor_mode() and was_task_view:
                        last_written_cursor = None
                        cursor_no_hand_since = None
                    was_task_view = sm.is_cursor_mode()
                    was_snap_side = sm.snap_side if sm.snap_assist_mode else None

                # Also show when pinch_ratio is close to freeze threshold during active cursor debugging
                if sm.is_cursor_mode():
                    extra_diag = {"pinch": round(telemetry["pinch"], 3), "frozen": telemetry["frozen"], "mode": sm.mode_name()}
                else:
                    extra_diag = {}
                # Handle async reload requests from tray_app
                if reload_requested.is_set():
                    reload_requested.clear()
                    try:
                        cfg = load_config(args.config)
                        roi_cfg = cfg["roi"]
                        diag_enabled = bool(args.diag or cfg.get("logging", {}).get("diag", False))
                        standby_sleep_s = float(cfg.get("power", {}).get("standby_sleep_seconds", 0.04))
                        with state_lock:
                            sm.apply_config(cfg)
                            cursor.apply_config(cfg)
                            input_guard.apply_config(cfg)
                        logger.write("config_reload", ok=True, source="tray")
                        set_toast("CONFIG RELOADED", 1.5)
                    except Exception as exc:
                        logger.write("config_reload", ok=False, source="tray", error=str(exc))
                        set_toast("RELOAD FAILED", 2.0)

                # Rate-limited diagnostics (only when --diag or config.logging.diag=true)
                if diag_enabled and fired is None and landmarks is not None and (now - last_diag_ts >= 1.0):
                    last_diag_ts = now
                    logger.write(
                        "diag",
                        gate=telemetry["gate"],
                        raw_pose=telemetry["raw_pose"],
                        fingers=telemetry["fingers"],
                        hold=sm.hold_count,
                        latched=sm.latched_pose,
                        px=round(telemetry["px"], 3),
                        py=round(telemetry["py"], 3),
                        size=round(telemetry["size"], 3),
                        dx=round(sm.last_dx, 3),
                        **extra_diag,
                    )

                trace_event: dict | None = None
                if fired is not None:
                    gesture_name, action_name = fired
                    extra_fields = {}
                    if action_name == "left_click":
                        extra_fields["click_x"] = cursor.last_pos[0]
                        extra_fields["click_y"] = cursor.last_pos[1]
                    trace_event = {
                        "gesture": gesture_name,
                        "action": action_name,
                        "mode": sm.last_action_mode,
                        **extra_fields,
                    }
                    logger.write(
                        "gesture_fired",
                        gesture=gesture_name,
                        action=action_name,
                        mode=sm.last_action_mode,
                        dry_run=controller.dry_run,
                        fingers=telemetry["fingers"],
                        px=round(telemetry["px"], 3),
                        py=round(telemetry["py"], 3),
                        size=round(telemetry["size"], 3),
                        dx=round(sm.last_dx, 3),
                        **extra_fields,
                    )
                    if action_name == "open_picker":
                        picker_windows = list_switchable_windows(max_items=12)
                        picker_page = 0
                        picker_visible = True
                        if not picker_windows:
                            with state_lock:
                                sm.picker_mode = False
                            picker_visible = False
                            set_toast("NO SWITCHABLE WINDOWS", 1.5)
                        else:
                            set_toast(f"PICKER ({len(picker_windows)} windows)", 1.5)
                    elif action_name == "close_picker":
                        picker_visible = False
                        if picker is not None:
                            picker.hide()
                        set_toast("PICKER CLOSED", 1.2)
                    elif action_name == "picker_next_page":
                        total_pages = max(1, (len(picker_windows) + CARDS_PER_PAGE - 1) // CARDS_PER_PAGE)
                        picker_page = (picker_page + 1) % total_pages
                        set_toast(f"PAGE {picker_page + 1}/{total_pages}", 1.0)
                    elif action_name == "picker_prev_page":
                        total_pages = max(1, (len(picker_windows) + CARDS_PER_PAGE - 1) // CARDS_PER_PAGE)
                        picker_page = (picker_page - 1) % total_pages
                        set_toast(f"PAGE {picker_page + 1}/{total_pages}", 1.0)
                    elif action_name.startswith("pick_"):
                        slot = int(action_name.split("_", 1)[1]) - 1
                        page_wins, page_idx, _ = _picker_page_slice()
                        picker_visible = False
                        if picker is not None:
                            picker.hide()
                        if 0 <= slot < len(page_wins):
                            target = page_wins[slot]
                            controller.focus_hwnd(target["hwnd"], target["title"])
                            logger.write(
                                "window_picked",
                                source="gesture",
                                slot=slot + 1,
                                page=page_idx + 1,
                                hwnd=target["hwnd"],
                                title=target["title"],
                                dry_run=controller.dry_run,
                            )
                            set_toast(f"PICK [{slot + 1}]: {target['title'][:16]}", 1.5)
                        else:
                            set_toast(f"SLOT [{slot + 1}] EMPTY", 1.2)
                    elif action_name == "left_click":
                        cx, cy = cursor.last_pos
                        controller.left_click(cx, cy)
                        if not controller.dry_run:
                            input_guard.mark_self_input(now, grace_s=0.25)
                        set_toast(f"CLICK ({cx}, {cy})", 1.4)
                    elif action_name != "toggle_pause":
                        controller.trigger(action_name)
                        if not controller.dry_run:
                            input_guard.mark_self_input(now, grace_s=0.25)
                        set_toast(f"FIRED: {gesture_name} -> {action_name}", 1.5)
                    else:
                        if sm.paused and picker_visible:
                            picker_visible = False
                            if picker is not None:
                                picker.hide()
                        print(f"[STATE] {gesture_name} -> {sm.last_event_text}")
                        set_toast(f"STATE: {sm.last_event_text}", 1.5)

                # Keep floating picker overlay perfectly synced with state machine (only when used)
                with state_lock:
                    want_picker = sm.picker_mode
                    cand_pose = sm.current_pose
                    cand_prog = sm.hold_progress()
                if want_picker and picker_windows:
                    slot_map = {"one": 0, "two": 1, "three": 2, "four": 3}
                    cand_slot = slot_map.get(cand_pose) if cand_pose in slot_map else None
                    page_wins, page_idx, total_pages = _picker_page_slice()
                    ensure_picker().show(page_wins, page_idx, total_pages, controller.dry_run, cand_slot, cand_prog)
                    picker_visible = True
                elif picker_visible:
                    picker_visible = False
                    if picker is not None:
                        picker.hide()

                emit_state(now)

                if tracer.enabled:
                    trace_mode = (
                        "paused"
                        if sm.paused
                        else ("guard" if is_guarded else sm.mode_name())
                    )
                    tracer.record(
                        now=now,
                        mode=trace_mode,
                        gate=telemetry["gate"],
                        raw_pose=telemetry["raw_pose"],
                        fingers=telemetry["fingers"],
                        frozen=telemetry["frozen"],
                        hold_prog=sm.hold_progress(),
                        cx=telemetry["cx"],
                        cy=telemetry["cy"],
                        landmarks=landmarks,
                        event=trace_event,
                    )

                if not args.no_preview:
                    active_toast = toast_text if now < toast_until else ""
                    _draw_overlay(cv2, frame, sm, roi_cfg, landmarks, fps, controller.dry_run, telemetry, now, active_toast)
                    cv2.imshow(window_name, frame)
                    key = cv2.waitKey(1) & 0xFF
                    if key == ord("q"):
                        logger.write("exit", source="key:q")
                        break
                    elif key == ord("p"):
                        with state_lock:
                            paused = sm.toggle_pause(source="key:p")
                            if not paused:
                                input_guard.clear(now, grace_s=0.35)
                        logger.write("pause_toggle", source="key:p", paused=paused)
                        set_toast(f"STATE: {'PAUSED' if paused else 'ACTIVE'}", 1.5)
                    elif key == ord("d"):
                        controller.dry_run = not controller.dry_run
                        with state_lock:
                            sm.reset_transient()
                            input_guard.clear(now, grace_s=0.35)
                        mode_name = "DRY-RUN" if controller.dry_run else "LIVE"
                        logger.write("mode_toggle", dry_run=controller.dry_run)
                        print(f"[MODE] Switched to {mode_name} (state reset)")
                        set_toast(f"MODE: {mode_name} (reset)", 1.8)
                    elif key in (ord("+"), ord("=")):
                        # Smaller box = higher sensitivity (less arm movement)
                        with state_lock:
                            bw, bh = resize_cursor_box(-0.02)
                            input_guard.clear(now, grace_s=0.35)
                        logger.write("cursor_box", x_min=round(cursor.x_min, 3), x_max=round(cursor.x_max, 3), y_min=round(cursor.y_min, 3), y_max=round(cursor.y_max, 3))
                        set_toast(f"SMALLER BOX (more sensitive): {bw:.2f}x{bh:.2f}", 1.5)
                    elif key in (ord("-"), ord("_")):
                        # Larger box = lower sensitivity (more precision)
                        with state_lock:
                            bw, bh = resize_cursor_box(+0.02)
                            input_guard.clear(now, grace_s=0.35)
                        logger.write("cursor_box", x_min=round(cursor.x_min, 3), x_max=round(cursor.x_max, 3), y_min=round(cursor.y_min, 3), y_max=round(cursor.y_max, 3))
                        set_toast(f"LARGER BOX (steadier): {bw:.2f}x{bh:.2f}", 1.5)
                    elif key == ord("r"):
                        try:
                            cfg = load_config(args.config)
                            roi_cfg = cfg["roi"]
                            diag_enabled = bool(args.diag or cfg.get("logging", {}).get("diag", False))
                            standby_sleep_s = float(cfg.get("power", {}).get("standby_sleep_seconds", 0.04))
                            logger.max_bytes = max(0, int(cfg.get("logging", {}).get("max_bytes", 5 * 1024 * 1024)))
                            with state_lock:
                                sm.apply_config(cfg)
                                cursor.apply_config(cfg)
                                input_guard.apply_config(cfg)
                                input_guard.clear(now, grace_s=0.35)
                            logger.write("config_reload", ok=True)
                            print("[CONFIG] Reloaded config.json")
                            set_toast("CONFIG RELOADED", 1.5)
                        except Exception as exc:
                            logger.write("config_reload", ok=False, error=str(exc))
                            print(f"[ERROR] Reload failed: {exc}")
                            set_toast("RELOAD FAILED (check console)", 2.0)
                    elif key == ord("m"):
                        with state_lock:
                            input_guard.clear(now, grace_s=0.35)
                        logger.write(
                            "feedback_mark",
                            gate=telemetry["gate"],
                            raw_pose=telemetry["raw_pose"],
                            fingers=telemetry["fingers"],
                            px=round(telemetry["px"], 3),
                            py=round(telemetry["py"], 3),
                            size=round(telemetry["size"], 3),
                            dx=round(sm.last_dx, 3),
                            mode=sm.mode_name(),
                            paused=sm.paused,
                            dry_run=controller.dry_run,
                        )
                        print(f"[MARK] Logged feedback marker (pose={telemetry['raw_pose']}, gate={telemetry['gate']})")
                        set_toast("FEEDBACK MARKER SAVED", 1.5)
                else:
                    if (sm.paused or sm.standby or is_guarded) and standby_sleep_s > 0:
                        time.sleep(standby_sleep_s)
                    else:
                        time.sleep(0.005)

                if args.max_frames > 0 and frame_count >= args.max_frames:
                    print(f"[INFO] Reached --max-frames={args.max_frames} (fps={fps:.1f}).")
                    break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        if not args.no_preview:
            cv2.destroyAllWindows()
        hotkeys.stop()
        if picker is not None:
            picker.stop()
        logger.write("session_end", frames=frame_count, avg_fps=round(fps, 1))

    print("[INFO] Exited cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
