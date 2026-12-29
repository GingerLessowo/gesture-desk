"""Decoupled Windows window-control layer using Win32 SendInput & EnumWindows.

Can be run standalone before attaching any webcam:
  python window_actions.py --list
  python window_actions.py --list-windows
  python window_actions.py --dry-run snap_left
  python window_actions.py --exec maximize
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import sys
import time
from typing import Callable

# Win32 keyboard & mouse input constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_TAB = 0x09
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_LWIN = 0x5B

EXTENDED_VKS = {VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN, VK_LWIN}

# Win32 window enumeration / activation constants
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
DWMWA_CLOAKED = 14
SW_RESTORE = 9

DEFAULT_EXCLUDE_SUBSTRINGS = (
    "gesture-desk MVP",
    "gesture-desk Picker",
    "Program Manager",
    "Windows Input Experience",
    "Microsoft Text Input Application",
)

# ctypes structures compatible with 64-bit Windows
ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


# Mouse buttons + standard keyboard keys checked while cursor mode is active
_PHYSICAL_INPUT_VKS: tuple[int, ...] = (
    0x01, 0x02, 0x04, 0x05, 0x06,  # L/R/M/X1/X2 mouse buttons
    0x08, 0x09, 0x0D,              # Backspace, Tab, Enter
    0x10, 0x11, 0x12,              # Shift, Ctrl, Alt
    0x1B,                          # Esc
    *range(0x20, 0x30),            # Space, PgUp/Dn, End/Home, Arrows, Ins/Del
    *range(0x30, 0x5B),            # 0-9, A-Z
    0x5B, 0x5C,                    # LWin, RWin
    *range(0x60, 0x70),            # Numpad
    *range(0x70, 0x88),            # F1-F24
    *range(0xBA, 0xE0),            # OEM punctuation keys
)


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


ACTION_COMBOS: dict[str, tuple[str, tuple[int, ...]]] = {
    "maximize": ("Win+Up (maximize / restore)", (VK_LWIN, VK_UP)),
    "minimize": ("Win+Down (restore / minimize)", (VK_LWIN, VK_DOWN)),
    "snap_left": ("Win+Left (snap left)", (VK_LWIN, VK_LEFT)),
    "snap_right": ("Win+Right (snap right)", (VK_LWIN, VK_RIGHT)),
    "task_view": ("Win+Tab (Task View)", (VK_LWIN, VK_TAB)),
    "arrow_left": ("Left Arrow (previous window in Task View)", (VK_LEFT,)),
    "arrow_right": ("Right Arrow (next window in Task View)", (VK_RIGHT,)),
    "enter": ("Enter (confirm selection)", (VK_RETURN,)),
    "escape": ("Esc (cancel Task View)", (VK_ESCAPE,)),
}


def _make_key_input(vk: int, key_up: bool = False) -> INPUT:
    flags = 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    return INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)),
    )


def send_hotkey_combo(vks: tuple[int, ...]) -> None:
    if sys.platform != "win32":
        raise RuntimeError("SendInput is only supported on Windows.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    inputs = [_make_key_input(vk, key_up=False) for vk in vks]
    inputs += [_make_key_input(vk, key_up=True) for vk in reversed(vks)]

    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        err = ctypes.get_last_error()
        raise OSError(f"SendInput sent {sent}/{len(inputs)} events (WinError {err}).")


def get_screen_size() -> tuple[int, int]:
    if sys.platform != "win32":
        return 1440, 900
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def get_cursor_pos() -> tuple[int, int]:
    if sys.platform != "win32":
        return 0, 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return 0, 0
    return int(pt.x), int(pt.y)


def get_last_input_tick() -> int | None:
    """Return Win32 GetLastInputInfo dwTime (ms tick of last mouse/keyboard event)."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        return None
    return int(lii.dwTime)


def is_physical_input_pressed() -> bool:
    """Return True if any mouse button or standard keyboard key is currently held down."""
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    for vk in _PHYSICAL_INPUT_VKS:
        if user32.GetAsyncKeyState(vk) & 0x8000:
            return True
    return False


def move_cursor(x: int, y: int) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetCursorPos(int(x), int(y))


def send_left_click() -> None:
    if sys.platform != "win32":
        raise RuntimeError("SendInput is only supported on Windows.")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    down = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)))
    up = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)))
    arr = (INPUT * 2)(down, up)
    sent = user32.SendInput(2, arr, ctypes.sizeof(INPUT))
    if sent != 2:
        err = ctypes.get_last_error()
        raise OSError(f"SendInput left click sent {sent}/2 events (WinError {err}).")


def _is_window_cloaked(dwmapi, hwnd: int) -> bool:
    cloaked = ctypes.c_int(0)
    res = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(DWMWA_CLOAKED),
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return res == 0 and cloaked.value != 0


def list_switchable_windows(
    max_items: int = 12,
    exclude_substrings: tuple[str, ...] = DEFAULT_EXCLUDE_SUBSTRINGS,
) -> list[dict]:
    """Return visible, non-cloaked top-level app windows in Z-order (Alt+Tab order)."""
    if sys.platform != "win32":
        return []

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    results: list[dict] = []

    def callback(hwnd, _lparam) -> bool:
        if len(results) >= max_items:
            return False
        if not user32.IsWindowVisible(hwnd):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True

        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if (ex_style & WS_EX_TOOLWINDOW) and not (ex_style & WS_EX_APPWINDOW):
            return True

        owner = user32.GetWindow(hwnd, GW_OWNER)
        if owner and not (ex_style & WS_EX_APPWINDOW):
            return True

        if _is_window_cloaked(dwmapi, hwnd):
            return True

        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True

        if any(sub.lower() in title.lower() for sub in exclude_substrings):
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        results.append({
            "hwnd": int(hwnd),
            "title": title,
            "pid": int(pid.value),
            "minimized": bool(user32.IsIconic(hwnd)),
        })
        return True

    user32.EnumWindows(enum_proc_type(callback), 0)
    return results


def focus_window(hwnd: int) -> bool:
    """Restore (if minimized) and reliably bring a top-level window to the foreground on Win11."""
    if sys.platform != "win32":
        return False

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    target = wintypes.HWND(hwnd)
    if not user32.IsWindow(target):
        return False

    if user32.IsIconic(target):
        user32.ShowWindow(target, SW_RESTORE)

    fg_hwnd = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))

    try:
        user32.BringWindowToTop(target)
        ok = bool(user32.SetForegroundWindow(target))
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)

    return ok


class WindowController:
    """Executes discrete desktop window actions and direct Win32 window switching."""

    def __init__(self, dry_run: bool = False, logger: Callable[[str], None] = print) -> None:
        self.dry_run = dry_run
        self.logger = logger

    def available_actions(self) -> list[str]:
        return sorted(ACTION_COMBOS.keys())

    def trigger(self, action: str) -> bool:
        if action not in ACTION_COMBOS:
            self.logger(f"[WARN] Unknown action: {action}")
            return False

        label, vks = ACTION_COMBOS[action]
        if self.dry_run:
            self.logger(f"[DRY-RUN] {action} -> {label}")
            return True

        send_hotkey_combo(vks)
        self.logger(f"[ACTION] {action} -> {label}")
        return True

    def focus_hwnd(self, hwnd: int, title: str = "") -> bool:
        short = title[:42] if title else str(hwnd)
        if self.dry_run:
            self.logger(f"[DRY-RUN] focus_window -> [{hwnd}] {short}")
            return True
        ok = focus_window(hwnd)
        status = "OK" if ok else "FAILED"
        self.logger(f"[ACTION] focus_window ({status}) -> [{hwnd}] {short}")
        return ok

    def set_cursor(self, x: int, y: int) -> None:
        if self.dry_run:
            return
        move_cursor(x, y)

    def left_click(self, x: int, y: int) -> bool:
        if self.dry_run:
            self.logger(f"[DRY-RUN] left_click -> ({x}, {y})")
            return True
        move_cursor(x, y)
        send_left_click()
        self.logger(f"[ACTION] left_click -> ({x}, {y})")
        return True


def _main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Windows window-control layer test.")
    parser.add_argument("--list", action="store_true", help="List available hotkey actions.")
    parser.add_argument("--list-windows", action="store_true", help="List live switchable Win32 windows in Z-order.")
    parser.add_argument("--dry-run", metavar="ACTION", help="Print the action without sending keys.")
    parser.add_argument("--exec", dest="exec_action", metavar="ACTION", help="Send the real hotkey combo.")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds to wait before --exec (default 1.5s).")
    parser.add_argument("--selftest", action="store_true", help="Verify ctypes layout and all actions in dry-run.")
    args = parser.parse_args()

    if args.list:
        for name, (label, _) in sorted(ACTION_COMBOS.items()):
            print(f"  {name:12s} {label}")
        return 0

    if args.list_windows:
        wins = list_switchable_windows()
        print(f"Found {len(wins)} switchable window(s):")
        for idx, win in enumerate(wins, start=1):
            flag = " (minimized)" if win["minimized"] else ""
            print(f"  [{idx}] hwnd={win['hwnd']} pid={win['pid']}{flag}  {win['title']}")
        return 0

    if args.selftest:
        ctrl = WindowController(dry_run=True)
        for name in ctrl.available_actions():
            assert ctrl.trigger(name), f"Failed dry-run for {name}"
        print(f"[OK] INPUT struct size={ctypes.sizeof(INPUT)} bytes (expected 40 on 64-bit Windows)")
        return 0

    if args.dry_run:
        ctrl = WindowController(dry_run=True)
        return 0 if ctrl.trigger(args.dry_run) else 1

    if args.exec_action:
        if args.exec_action not in ACTION_COMBOS:
            print(f"Unknown action: {args.exec_action}", file=sys.stderr)
            return 1
        print(f"Executing '{args.exec_action}' in {args.delay:.1f}s — focus the target window now...")
        time.sleep(max(0.0, args.delay))
        ctrl = WindowController(dry_run=False)
        return 0 if ctrl.trigger(args.exec_action) else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
