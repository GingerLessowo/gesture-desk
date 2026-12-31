"""System tray daily driver for gesture-desk.

Starts gesture_mvp.py in low-CPU headless LIVE mode (--no-preview --control-stdin)
with a click-through corner status dot. Supports toggling the debug preview window,
pausing/resuming, hot-reloading config.json, and optional Windows autostart.

Usage:
  .venv\Scripts\pythonw.exe tray_app.py
  .venv\Scripts\python.exe tray_app.py --selftest
"""

from __future__ import annotations

import argparse
from collections import deque
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from PIL import Image, ImageDraw
import pystray

from status_dot import STATE_STYLE, StatusDotOverlay

FROZEN = bool(getattr(sys, "frozen", False))
SCRIPT_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", SCRIPT_DIR))
MVP_SCRIPT = SCRIPT_DIR / "gesture_mvp.py"
STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup"
AUTOSTART_CMD_PATH = STARTUP_DIR / "gesture-desk.cmd"
SINGLE_INSTANCE_MUTEX = r"Local\gesture-desk-tray-singleton"
ERROR_ALREADY_EXISTS = 183


class SingleInstanceMutex:
    """Prevents launching duplicate tray processes fighting over the same webcam."""

    def __init__(self, name: str = SINGLE_INSTANCE_MUTEX) -> None:
        self.name = name
        self._handle = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            return True
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is None or sys.platform != "win32":
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(ctypes.c_void_p(self._handle))
        self._handle = None


def _show_error_dialog(title: str, message: str) -> None:
    if sys.platform != "win32":
        print(f"[ERROR] {title}: {message}", file=sys.stderr)
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MessageBoxW(None, message, title, 0x10)
    except Exception:
        pass

STATE_LABELS: dict[str, str] = {
    "STARTING": "启动中…",
    "ACTIVE": "监听中",
    "STANDBY": "待机（未检测到手）",
    "TASK_VIEW": "任务视图光标",
    "SNAP_ASSIST": "分屏选窗光标",
    "PICKER": "选窗条",
    "PAUSED": "已暂停",
    "YIELD": "键鼠防误触中",
    "STOPPED": "已停止",
}


def make_icon(hex_color: str) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, size - 4, size - 4), fill="#1b1f27", outline="#3a404d", width=3)
    draw.ellipse((14, 14, size - 14, size - 14), fill=hex_color)
    return img


def is_autostart_enabled() -> bool:
    return AUTOSTART_CMD_PATH.exists()


def _ensure_config_file() -> None:
    dst = SCRIPT_DIR / "config.json"
    if dst.exists():
        return
    src = BUNDLE_DIR / "config.json"
    if src.exists() and src.resolve() != dst.resolve():
        try:
            dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass


def set_autostart(enabled: bool) -> None:
    if enabled:
        STARTUP_DIR.mkdir(parents=True, exist_ok=True)
        if FROZEN:
            exe = Path(sys.executable).resolve()
            content = f'@echo off\r\ncd /d "{SCRIPT_DIR}"\r\nstart "" "{exe}"\r\n'
        else:
            pythonw = SCRIPT_DIR / ".venv" / "Scripts" / "pythonw.exe"
            py_exec = pythonw if pythonw.exists() else Path(sys.executable)
            content = f'@echo off\r\ncd /d "{SCRIPT_DIR}"\r\nstart "" "{py_exec}" "{SCRIPT_DIR / "tray_app.py"}"\r\n'
        AUTOSTART_CMD_PATH.write_text(content, encoding="utf-8")
    else:
        if AUTOSTART_CMD_PATH.exists():
            AUTOSTART_CMD_PATH.unlink()


class GestureTrayApp:
    def __init__(self, start_trace: bool = False) -> None:
        self.lock = threading.Lock()
        self.state = "STARTING"
        self.preview_enabled = False
        self.dot_enabled = True
        self.trace_enabled = bool(start_trace)
        self.proc: subprocess.Popen | None = None
        self.dot = StatusDotOverlay(visible=self.dot_enabled)
        self.stopping = False

        self.icon = pystray.Icon(
            "gesture-desk",
            make_icon("#8a92a0"),
            "gesture-desk",
            menu=self._build_menu(),
        )

    def _build_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(lambda _item: f"状态：{STATE_LABELS.get(self.state, self.state)}", None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                lambda _item: "恢复监听 (Ctrl+Alt+G)" if self.state == "PAUSED" else "暂停监听 (Ctrl+Alt+G)",
                self.toggle_pause,
            ),
            pystray.MenuItem(
                "调试预览窗",
                self.toggle_preview,
                checked=lambda _item: self.preview_enabled,
            ),
            pystray.MenuItem(
                "角落状态点",
                self.toggle_dot,
                checked=lambda _item: self.dot_enabled,
            ),
            pystray.MenuItem(
                "录制骨架轨迹",
                self.toggle_trace,
                checked=lambda _item: self.trace_enabled,
            ),
            pystray.MenuItem("重载 config.json", self.reload_config),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "开机自启",
                self.toggle_autostart,
                checked=lambda _item: is_autostart_enabled(),
            ),
            pystray.MenuItem("打开项目目录", self.open_folder),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 (Ctrl+Alt+K)", self.quit),
        )

    def _apply_state(self, new_state: str) -> None:
        self.state = new_state
        color, _ = STATE_STYLE.get(new_state, ("#8a92a0", new_state))
        self.icon.icon = make_icon(color)
        self.icon.title = f"gesture-desk · {STATE_LABELS.get(new_state, new_state)}"
        self.dot.set_state(new_state)
        self.icon.update_menu()

    def _send_cmd(self, cmd: str) -> None:
        with self.lock:
            proc = self.proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return
            try:
                proc.stdin.write(json.dumps({"cmd": cmd}) + "\n")
                proc.stdin.flush()
            except OSError:
                pass

    def _spawn_worker(self) -> None:
        _ensure_config_file()
        if FROZEN:
            cmd = [str(Path(sys.executable).resolve()), "--worker", "--control-stdin", "--download-model"]
        else:
            python_exe = SCRIPT_DIR / ".venv" / "Scripts" / "python.exe"
            py_cmd = str(python_exe if python_exe.exists() else Path(sys.executable))
            cmd = [py_cmd, str(MVP_SCRIPT), "--control-stdin"]
        if not self.preview_enabled:
            cmd.append("--no-preview")
        if self.trace_enabled:
            cmd.extend(["--trace", str(SCRIPT_DIR / "session_trace.jsonl")])

        flags = subprocess.CREATE_NO_WINDOW if (sys.platform == "win32" and not self.preview_enabled) else 0
        proc = subprocess.Popen(
            cmd,
            cwd=str(SCRIPT_DIR),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=flags,
        )
        stderr_tail: deque[str] = deque(maxlen=25)
        with self.lock:
            self.proc = proc
        self._apply_state("STANDBY")
        threading.Thread(
            target=self._drain_stderr,
            args=(proc, stderr_tail),
            name="worker-stderr",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._watch_worker,
            args=(proc, stderr_tail),
            name="worker-stdout",
            daemon=True,
        ).start()

    @staticmethod
    def _drain_stderr(proc: subprocess.Popen, tail: deque[str]) -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            text = line.rstrip()
            if text:
                tail.append(text)

    def _watch_worker(self, proc: subprocess.Popen, stderr_tail: deque[str]) -> None:
        if proc.stdout is not None:
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("STATE:"):
                    continue
                try:
                    data = json.loads(line[6:])
                    self._apply_state(str(data["state"]))
                except (json.JSONDecodeError, KeyError):
                    continue
        code = proc.wait()
        with self.lock:
            is_current = (self.proc is proc)
        if is_current and not self.stopping:
            if code != 0 and stderr_tail:
                msg = "\n".join(list(stderr_tail)[-12:])
                _show_error_dialog("gesture-desk 启动失败", f"后台识别进程异常退出（退出码 {code}）：\n\n{msg}")
            # Child exited (e.g. emergency hotkey Ctrl+Alt+K) -> exit tray cleanly too
            self._apply_state("STOPPED")
            self.dot.stop()
            self.icon.stop()

    def _stop_worker(self) -> None:
        with self.lock:
            proc = self.proc
            self.proc = None
        if proc is None:
            return
        if proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
            except OSError:
                pass
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def toggle_pause(self, _icon=None, _item=None) -> None:
        self._send_cmd("toggle_pause")

    def toggle_preview(self, _icon=None, _item=None) -> None:
        self.preview_enabled = not self.preview_enabled
        # Restart child cleanly with/without preview window
        old_proc = None
        with self.lock:
            old_proc = self.proc
            self.proc = None
        if old_proc is not None and old_proc.poll() is None:
            try:
                if old_proc.stdin is not None:
                    old_proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    old_proc.stdin.flush()
                old_proc.wait(timeout=3.0)
            except Exception:
                old_proc.terminate()
                old_proc.wait(timeout=1.5)
        self._spawn_worker()

    def toggle_dot(self, _icon=None, _item=None) -> None:
        self.dot_enabled = not self.dot_enabled
        self.dot.set_visible(self.dot_enabled)
        self.icon.update_menu()

    def toggle_trace(self, _icon=None, _item=None) -> None:
        self.trace_enabled = not self.trace_enabled
        self._send_cmd("start_trace" if self.trace_enabled else "stop_trace")
        self.icon.update_menu()

    def reload_config(self, _icon=None, _item=None) -> None:
        self._send_cmd("reload")

    def toggle_autostart(self, _icon=None, _item=None) -> None:
        set_autostart(not is_autostart_enabled())
        self.icon.update_menu()

    def open_folder(self, _icon=None, _item=None) -> None:
        if sys.platform == "win32":
            os.startfile(str(SCRIPT_DIR))

    def quit(self, _icon=None, _item=None) -> None:
        self.stopping = True
        self._stop_worker()
        self.dot.stop()
        self.icon.stop()

    def run(self) -> None:
        def setup(icon: pystray.Icon) -> None:
            icon.visible = True
            self._spawn_worker()

        self.icon.run(setup=setup)


def _selftest() -> int:
    for key, (color, label) in STATE_STYLE.items():
        img = make_icon(color)
        assert img.size == (64, 64), (key, img.size)
        assert label
    print(f"[OK] Icons generated for {len(STATE_STYLE)} states; autostart path: {AUTOSTART_CMD_PATH}")
    return 0


def main() -> int:
    # Sub-mode dispatch for frozen PyInstaller builds (avoids spawning nested tray mutexes)
    if "--worker" in sys.argv[1:]:
        import gesture_mvp

        worker_argv = [a for a in sys.argv[1:] if a != "--worker"]
        return gesture_mvp.main(worker_argv)
    if "--debug" in sys.argv[1:]:
        import gesture_mvp

        debug_argv = [a for a in sys.argv[1:] if a != "--debug"]
        if "--dry-run" not in debug_argv:
            debug_argv.append("--dry-run")
        return gesture_mvp.main(debug_argv)
    if "--status-dot-serve" in sys.argv[1:]:
        import status_dot

        return status_dot._serve()
    if "--picker-serve" in sys.argv[1:]:
        import window_picker

        return window_picker._serve()

    parser = argparse.ArgumentParser(description="System tray launcher for gesture-desk.")
    parser.add_argument("--selftest", action="store_true", help="Validate icons and paths without running tray.")
    parser.add_argument("--start-trace", action="store_true", help="Start recording privacy-free skeleton trace on launch.")
    args = parser.parse_args()
    if args.selftest:
        return _selftest()
    _ensure_config_file()
    mutex = SingleInstanceMutex()
    if not mutex.acquire():
        print("[INFO] gesture-desk tray is already running.")
        return 0
    try:
        GestureTrayApp(start_trace=args.start_trace).run()
    finally:
        mutex.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
