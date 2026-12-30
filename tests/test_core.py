"""Offline unit tests for gesture-desk core logic (no camera, GUI, or network)."""

from __future__ import annotations

import copy
import ctypes
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gesture_mvp as gm
from status_dot import STATE_STYLE
import window_actions as wa

try:
    import tray_app
except ImportError:  # pragma: no cover - optional in minimal envs
    tray_app = None


def _make_hand(
    thumb: bool = False,
    index: bool = False,
    middle: bool = False,
    ring: bool = False,
    pinky: bool = False,
    scale: float = 1.0,
    ox: float = 0.65,
    oy: float = 0.65,
):
    """Build synthetic 21 MediaPipe-style landmarks for deterministic pose tests."""

    def pt(dx: float, dy: float):
        return SimpleNamespace(x=ox + dx * scale, y=oy + dy * scale, z=0.0)

    pts = [pt(0.0, 0.0)] * 21

    # Wrist (0) and MCP knuckles
    pts[0] = pt(0.0, 0.0)
    pts[5] = pt(-0.06, -0.10)
    pts[9] = pt(-0.02, -0.11)
    pts[13] = pt(0.02, -0.10)
    pts[17] = pt(0.06, -0.08)

    # Thumb: (1, 2, 3, 4) — distance from pinky MCP (17) determines extended vs curled
    pts[1] = pt(-0.04, -0.02)
    pts[2] = pt(-0.07, -0.05)
    if thumb:
        pts[3] = pt(-0.11, -0.07)
        pts[4] = pt(-0.16, -0.09)
    else:
        pts[3] = pt(-0.04, -0.07)
        pts[4] = pt(0.00, -0.08)

    def set_finger(mcp: int, pip: int, dip: int, tip: int, x: float, mcp_y: float, up: bool) -> None:
        if up:
            pts[pip] = pt(x, mcp_y - 0.05)
            pts[dip] = pt(x, mcp_y - 0.09)
            pts[tip] = pt(x, mcp_y - 0.13)
        else:
            pts[pip] = pt(x, mcp_y - 0.03)
            pts[dip] = pt(x, mcp_y - 0.01)
            pts[tip] = pt(x, mcp_y + 0.01)

    set_finger(5, 6, 7, 8, -0.06, -0.10, index)
    set_finger(9, 10, 11, 12, -0.02, -0.11, middle)
    set_finger(13, 14, 15, 16, 0.02, -0.10, ring)
    set_finger(17, 18, 19, 20, 0.06, -0.08, pinky)
    return pts


def _load_base_cfg() -> dict:
    return gm.load_config(ROOT / "config.json")


class TestInputGuard(unittest.TestCase):
    def test_trigger_extend_and_expire(self) -> None:
        tick = [100]
        pressed = [False]
        guard = gm.InputGuard(
            {"input_guard": {"enabled": True, "seconds": 10.0}},
            tick_fn=lambda: tick[0],
            pressed_fn=lambda: pressed[0],
        )

        # Idle
        on, reason, exited = guard.poll(1.0)
        self.assertEqual((on, reason, exited), (False, None, False))

        # First real input triggers 10s guard
        tick[0] = 200
        on, reason, exited = guard.poll(2.0)
        self.assertEqual((on, reason, exited), (True, "mouse_or_keyboard", False))
        self.assertAlmostEqual(guard.remaining(2.0), 10.0, places=3)

        # Continued input extends window without re-emitting entered_reason
        tick[0] = 300
        on, reason, exited = guard.poll(7.0)
        self.assertEqual((on, reason, exited), (True, None, False))
        self.assertAlmostEqual(guard.remaining(7.0), 10.0, places=3)

        # Expires cleanly at t=17.0
        on, reason, exited = guard.poll(17.1)
        self.assertEqual((on, reason, exited), (False, None, True))

    def test_self_input_grace_suppresses_tick_bump(self) -> None:
        tick = [100]
        guard = gm.InputGuard(
            {"input_guard": {"enabled": True, "seconds": 10.0}},
            tick_fn=lambda: tick[0],
            pressed_fn=lambda: False,
        )
        guard.mark_self_input(1.0, grace_s=0.5)
        tick[0] = 150
        on, reason, _ = guard.poll(1.2)
        self.assertEqual((on, reason), (False, None))

        # After grace period, real input triggers again
        tick[0] = 200
        on, reason, _ = guard.poll(1.6)
        self.assertEqual((on, reason), (True, "mouse_or_keyboard"))

    def test_cursor_mode_ignores_tick_but_catches_physical_key(self) -> None:
        tick = [100]
        pressed = [False]
        guard = gm.InputGuard(
            {"input_guard": {"enabled": True, "seconds": 10.0}},
            tick_fn=lambda: tick[0],
            pressed_fn=lambda: pressed[0],
        )

        # Our own SetCursorPos bumps GetLastInputInfo every frame -> ignored in cursor mode
        tick[0] = 999
        on, reason, _ = guard.poll(2.0, in_cursor=True)
        self.assertEqual((on, reason), (False, None))

        # Physical key/button triggers immediately
        pressed[0] = True
        on, reason, _ = guard.poll(2.1, in_cursor=True)
        self.assertEqual((on, reason), (True, "key_or_button"))

    def test_clear_and_disabled(self) -> None:
        tick = [10]
        guard = gm.InputGuard(
            {"input_guard": {"enabled": True, "seconds": 10.0}},
            tick_fn=lambda: tick[0],
            pressed_fn=lambda: False,
        )
        guard.trigger(5.0)
        self.assertTrue(guard.active(6.0))
        guard.clear(6.0, grace_s=0.5)
        self.assertFalse(guard.active(6.1))

        guard.apply_config({"input_guard": {"enabled": False, "seconds": 10.0}})
        tick[0] = 99
        self.assertEqual(guard.poll(7.0), (False, None, False))


class TestOneEuroFilter(unittest.TestCase):
    def test_passthrough_smooth_and_reset(self) -> None:
        flt = gm.OneEuroFilter(min_cutoff=0.9, beta=0.05, d_cutoff=1.0)
        self.assertAlmostEqual(flt.filter(0.0, 100.0), 100.0)
        # Small jitter should be attenuated
        y = flt.filter(0.033, 110.0)
        self.assertGreater(y, 100.0)
        self.assertLess(y, 110.0)
        # Repeated constant converges toward target
        for i in range(2, 60):
            y = flt.filter(i * 0.033, 200.0)
        self.assertGreater(y, 195.0)
        # Reset forgets prior state
        flt.reset()
        self.assertAlmostEqual(flt.filter(10.0, 50.0), 50.0)


class TestTaskViewCursor(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = _load_base_cfg()
        self.cursor = gm.TaskViewCursor(self.cfg, (1440, 900))

    def test_mapping_and_clamping(self) -> None:
        pos, frozen, clicked = self.cursor.update(1.0, 0.54, 0.52, p_ratio=0.9, allow_click=True)
        self.assertEqual(pos, (0, 0))
        self.assertFalse(frozen)
        self.assertFalse(clicked)
        self.assertTrue(self.cursor.has_mapped_pos)

        self.cursor.reset()
        pos, _, _ = self.cursor.update(2.0, 0.78, 0.74, p_ratio=0.9, allow_click=True)
        self.assertEqual(pos, (1439, 899))

        self.cursor.reset()
        pos, _, _ = self.cursor.update(3.0, 0.10, 0.99, p_ratio=0.9, allow_click=True)
        self.assertEqual(pos, (0, 899))

    def test_pinch_blocked_before_first_mapped_pos(self) -> None:
        # Pinch held immediately upon entering cursor mode must not click default center
        for i in range(5):
            _, frozen, clicked = self.cursor.update(1.0 + i * 0.03, 0.65, 0.63, p_ratio=0.25, allow_click=True)
            self.assertTrue(frozen)
            self.assertFalse(clicked)

    def test_pinch_blocked_far_outside_cursor_box(self) -> None:
        # Regression test for real-log (0, 0) / (0, 897) misfires at px=0.394
        self.cursor.update(1.0, 0.65, 0.63, p_ratio=0.9, allow_click=True)
        for i in range(5):
            _, _, clicked = self.cursor.update(1.1 + i * 0.03, 0.39, 0.62, p_ratio=0.25, allow_click=True)
            self.assertFalse(clicked)

        # Negative margin disables box guard explicitly
        cfg = copy.deepcopy(self.cfg)
        cfg["cursor"]["pinch_box_margin"] = -1.0
        self.cursor.apply_config(cfg)
        clicks = [
            self.cursor.update(2.0 + i * 0.03, 0.39, 0.62, p_ratio=0.25, allow_click=True)[2]
            for i in range(3)
        ]
        self.assertTrue(any(clicks))

    def test_snap_assist_opposite_half_mapping(self) -> None:
        # snap_left -> cursor maps strictly to RIGHT half [0.52, 0.98]
        r_right = self.cursor.x_range_for_snap("left")
        self.assertEqual(r_right, (0.52, 0.98))
        pos_l, _, _ = self.cursor.update(1.0, self.cursor.x_min, self.cursor.y_min, 0.9, True, x_range=r_right)
        self.cursor.reset()
        pos_r, _, _ = self.cursor.update(2.0, self.cursor.x_max, self.cursor.y_max, 0.9, True, x_range=r_right)
        self.assertGreaterEqual(pos_l[0], 720)
        self.assertLessEqual(pos_r[0], 1439)
        self.assertGreater(pos_r[0], pos_l[0])

        # snap_right -> cursor maps strictly to LEFT half [0.02, 0.48]
        r_left = self.cursor.x_range_for_snap("right")
        self.assertEqual(r_left, (0.02, 0.48))
        self.cursor.reset()
        pos_l2, _, _ = self.cursor.update(3.0, self.cursor.x_min, self.cursor.y_min, 0.9, True, x_range=r_left)
        self.cursor.reset()
        pos_r2, _, _ = self.cursor.update(4.0, self.cursor.x_max, self.cursor.y_max, 0.9, True, x_range=r_left)
        self.assertGreaterEqual(pos_l2[0], 0)
        self.assertLess(pos_r2[0], 720)

        # Disabled flag falls back to full screen (None)
        cfg = copy.deepcopy(self.cfg)
        cfg["cursor"]["snap_assist_half_screen"] = False
        self.cursor.apply_config(cfg)
        self.assertIsNone(self.cursor.x_range_for_snap("left"))

    def test_pinch_freeze_confirm_and_latch(self) -> None:
        pos0, _, _ = self.cursor.update(1.0, 0.66, 0.63, p_ratio=0.9, allow_click=True)
        # In freeze zone (between click 0.36 and freeze 0.44): freezes pos, no click
        pos1, frozen, clicked = self.cursor.update(1.03, 0.77, 0.73, p_ratio=0.40, allow_click=True)
        self.assertEqual(pos1, pos0)
        self.assertTrue(frozen)
        self.assertFalse(clicked)

        # Confirm frames trigger exactly once
        results = [
            self.cursor.update(1.06 + i * 0.03, 0.66, 0.63, p_ratio=0.25, allow_click=True)[2]
            for i in range(5)
        ]
        self.assertEqual(results, [False, False, True, False, False])

        # Release above freeze threshold unlatches
        self.cursor.update(1.3, 0.66, 0.63, p_ratio=0.80, allow_click=True)
        results2 = [
            self.cursor.update(1.35 + i * 0.03, 0.66, 0.63, p_ratio=0.25, allow_click=True)[2]
            for i in range(3)
        ]
        self.assertEqual(results2, [False, False, True])


class TestPosesAndStateMachine(unittest.TestCase):
    def test_classify_static_poses_and_scale_invariance(self) -> None:
        for scale in (0.6, 1.0, 1.5):
            self.assertEqual(gm.classify_static_pose(_make_hand(True, True, True, True, True, scale=scale)), "open_palm")
            self.assertEqual(gm.classify_static_pose(_make_hand(False, True, True, False, False, scale=scale)), "peace")
            self.assertEqual(gm.classify_static_pose(_make_hand(False, False, False, False, False, scale=scale)), "fist")
            self.assertEqual(gm.classify_static_pose(_make_hand(True, False, False, False, True, scale=scale)), "shaka")

        # Picker mode counts 1..4
        self.assertEqual(gm.classify_static_pose(_make_hand(False, True, False, False, False), mode="picker"), "one")
        self.assertEqual(gm.classify_static_pose(_make_hand(False, True, True, False, False), mode="picker"), "two")
        self.assertEqual(gm.classify_static_pose(_make_hand(False, True, True, True, False), mode="picker"), "three")
        self.assertEqual(gm.classify_static_pose(_make_hand(False, True, True, True, True), mode="picker"), "four")

    def test_open_palm_task_view_release_latch_and_escape(self) -> None:
        sm = gm.GestureStateMachine(_load_base_cfg())
        t = 10.0
        # Open palm requires 8 confirm frames
        fired = None
        for _ in range(8):
            fired = sm.update_hand(t, "open_palm", 0.65, 0.65)
            t += 0.03
        self.assertEqual(fired, ("open_palm", "task_view"))
        self.assertTrue(sm.task_view_mode)

        # Keeping open_palm held past cooldown must NOT immediately fire escape
        t += 1.5
        for _ in range(12):
            self.assertIsNone(sm.update_hand(t, "open_palm", 0.65, 0.65))
            t += 0.03

        # Release for >= 3 frames, then open_palm again -> escape
        for _ in range(3):
            sm.update_hand(t, None, 0.65, 0.65)
            t += 0.03
        for _ in range(8):
            fired = sm.update_hand(t, "open_palm", 0.65, 0.65)
            t += 0.03
        self.assertEqual(fired, ("open_palm", "escape"))
        self.assertFalse(sm.task_view_mode)

    def test_hold_miss_tolerance_and_fist_neutral(self) -> None:
        sm = gm.GestureStateMachine(_load_base_cfg())
        t = 10.0
        # Fist stays neutral (never fires, progress stays 0)
        for _ in range(15):
            self.assertIsNone(sm.update_hand(t, "fist", 0.65, 0.65))
            self.assertEqual(sm.hold_progress(), 0.0)
            t += 0.03

        # Peace (6 frames) survives 2 brief None frames
        for _ in range(3):
            sm.update_hand(t, "peace", 0.65, 0.65)
            t += 0.03
        for _ in range(2):
            sm.update_hand(t, None, 0.65, 0.65)
            t += 0.03
        fired = None
        for _ in range(3):
            fired = sm.update_hand(t, "peace", 0.65, 0.65)
            t += 0.03
        self.assertEqual(fired, ("peace", "maximize"))

    def test_swipe_enters_snap_assist_and_shaka_pauses(self) -> None:
        sm = gm.GestureStateMachine(_load_base_cfg())
        t = 10.0
        fired = None
        for i in range(6):
            res = sm.update_hand(t, "open_palm", 0.70 - i * 0.025, 0.65)
            if res is not None:
                fired = res
                break
            t += 0.04
        self.assertEqual(fired, ("swipe_left", "snap_left"))
        self.assertTrue(sm.snap_assist_mode)
        self.assertEqual(sm.snap_side, "left")

        # In snap_assist, a smaller swipe (dx=-0.09 < 0.11) should NOT re-snap
        t += 1.2
        for i in range(6):
            self.assertIsNone(sm.update_hand(t, None, 0.70 - i * 0.018, 0.65))
            t += 0.04

        # Strong swipe right DOES re-snap
        t += 0.5
        fired = None
        for i in range(6):
            res = sm.update_hand(t, None, 0.55 + i * 0.03, 0.65)
            if res is not None:
                fired = res
                break
            t += 0.04
        self.assertEqual(fired, ("swipe_right", "snap_right"))
        self.assertTrue(sm.snap_assist_mode)
        self.assertEqual(sm.snap_side, "right")

        # Shaka pauses, then resumes while paused
        t += 1.2
        for _ in range(10):
            fired = sm.update_hand(t, "shaka", 0.65, 0.65)
            t += 0.03
        self.assertEqual(fired, ("shaka", "toggle_pause"))
        self.assertTrue(sm.paused)
        self.assertIsNone(sm.snap_side)

        for _ in range(3):
            sm.update_hand(t, None, 0.65, 0.65)
            t += 0.03
        t += 1.2
        for _ in range(10):
            fired = sm.update_hand(t, "shaka", 0.65, 0.65)
            t += 0.03
        self.assertEqual(fired, ("shaka", "toggle_pause"))
        self.assertFalse(sm.paused)

    def test_motion_guard_blocks_static_hold_while_swiping(self) -> None:
        cfg = _load_base_cfg()
        cfg["thresholds"]["hold_max_dx"] = 0.04
        sm = gm.GestureStateMachine(cfg)
        t = 10.0
        # Moving faster than hold_max_dx but too slow/vertical for swipe
        for i in range(10):
            res = sm.update_hand(t, "peace", 0.50 + i * 0.01, 0.50 + i * 0.02)
            self.assertIsNone(res)
            t += 0.04

    def test_mode_timeout_and_reset(self) -> None:
        sm = gm.GestureStateMachine(_load_base_cfg())
        sm.task_view_mode = True
        sm.task_view_entered_at = 1.0
        sm.update_no_hand(1.0 + sm.task_view_timeout_s + 0.1)
        self.assertFalse(sm.task_view_mode)

        sm.snap_assist_mode = True
        sm.picker_mode = True
        sm.reset_transient()
        self.assertFalse(sm.snap_assist_mode)
        self.assertFalse(sm.picker_mode)


class TestUtilitiesAndConfig(unittest.TestCase):
    def test_parse_hotkey(self) -> None:
        mods, vk = gm.parse_hotkey("Ctrl+Alt+G")
        self.assertEqual(vk, ord("G"))
        self.assertTrue(mods & gm.MOD_CONTROL)
        self.assertTrue(mods & gm.MOD_ALT)
        self.assertTrue(mods & gm.MOD_NOREPEAT)

        _, fvk = gm.parse_hotkey("Shift+F12")
        self.assertEqual(fvk, 0x7B)

        with self.assertRaises(ValueError):
            gm.parse_hotkey("Ctrl+Alt")
        with self.assertRaises(ValueError):
            gm.parse_hotkey("Ctrl+SpaceBar")

    def test_event_logger_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.jsonl"
            logger = gm.EventLogger(log_path, max_bytes=120, check_every=1)
            for i in range(6):
                logger.write("test", idx=i, msg="中文事件测试")
            backup = Path(tmp) / "events.jsonl.1"
            self.assertTrue(backup.exists())
            self.assertTrue(log_path.exists())
            rec = json.loads(log_path.read_text(encoding="utf-8").strip().splitlines()[-1])
            self.assertEqual(rec["event"], "test")
            self.assertEqual(rec["msg"], "中文事件测试")

    def test_trace_recorder_throttling_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trace_path = Path(tmp) / "trace.jsonl"
            tracer = gm.TraceRecorder(trace_path, min_interval_s=0.1)
            tracer.start(10.0, reset_file=True)
            lms = _make_hand(True, True, True, True, True)
            tracer.record(10.00, "normal", "OK", "open_palm", "UUUUU", False, 0.5, 720, 450, lms)
            # Throttled (dt=0.04 < 0.1) without event
            tracer.record(10.04, "normal", "OK", "open_palm", "UUUUU", False, 0.6, 720, 450, lms)
            # Event forces write even within interval
            tracer.record(10.05, "normal", "OK", "open_palm", "UUUUU", False, 0.0, 720, 450, lms, event={"gesture": "open_palm", "action": "task_view", "mode": "normal"})
            tracer.stop()
            tracer.record(12.00, "normal", "OK", None, "-----", False, 0.0, 720, 450, None)
            lines = [json.loads(l) for l in trace_path.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(len(lines[0]["lm"]), 21)
            self.assertEqual(lines[1]["ev"]["action"], "task_view")

    def test_config_json_sanity(self) -> None:
        cfg = _load_base_cfg()
        for key in ("camera", "model", "roi", "cursor", "thresholds", "input_guard", "hotkeys", "mappings"):
            self.assertIn(key, cfg)
        self.assertLess(cfg["roi"]["x_min"], cfg["roi"]["x_max"])
        self.assertLess(cfg["roi"]["y_min"], cfg["roi"]["y_max"])
        self.assertLess(cfg["cursor"]["x_min"], cfg["cursor"]["x_max"])
        self.assertLess(cfg["cursor"]["y_min"], cfg["cursor"]["y_max"])
        self.assertGreaterEqual(cfg["input_guard"]["seconds"], 0.0)
        gm.parse_hotkey(cfg["hotkeys"]["toggle_pause"])
        gm.parse_hotkey(cfg["hotkeys"]["emergency_exit"])

        valid_actions = set(wa.ACTION_COMBOS.keys()) | {
            "toggle_pause",
            "left_click",
            "open_picker",
            "close_picker",
            "picker_next_page",
            "picker_prev_page",
            *(f"pick_{i}" for i in range(1, 5)),
        }
        for mode_name, mapping in cfg["mappings"].items():
            for gesture, action in mapping.items():
                self.assertIn(action, valid_actions, f"{mode_name}.{gesture} -> {action}")

    def test_window_actions_dry_run_and_struct_size(self) -> None:
        ctrl = wa.WindowController(dry_run=True, logger=lambda _msg: None)
        for name in ctrl.available_actions():
            self.assertTrue(ctrl.trigger(name))
        self.assertTrue(ctrl.left_click(10, 20))
        if sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(wa.INPUT), 40)

    @unittest.skipIf(tray_app is None, "pystray/pillow not installed")
    def test_tray_icons_and_single_instance_mutex(self) -> None:
        for state_key, (color, label) in STATE_STYLE.items():
            self.assertIn(state_key, tray_app.STATE_LABELS)
            img = tray_app.make_icon(color)
            self.assertEqual(img.size, (64, 64))
            self.assertTrue(label)

        # Use an isolated random mutex name so we never touch any running tray instance
        name = rf"Local\gesture-desk-unittest-{uuid.uuid4().hex}"
        m1 = tray_app.SingleInstanceMutex(name=name)
        m2 = tray_app.SingleInstanceMutex(name=name)
        try:
            self.assertTrue(m1.acquire())
            if sys.platform == "win32":
                self.assertFalse(m2.acquire())
        finally:
            m2.release()
            m1.release()


if __name__ == "__main__":
    unittest.main()
