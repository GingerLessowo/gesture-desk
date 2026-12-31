"""Tiny always-on-top, click-through corner status indicator (isolated tkinter process).

Shows a minimal translucent dot + short label in the top-right corner so you
always know whether gesture-desk is ACTIVE, STANDBY, TASK_VIEW, SNAP_ASSIST,
PAUSED, or YIELD without keeping the heavy OpenCV preview window open.
"""

from __future__ import annotations

import ctypes
import json
import queue
import subprocess
import sys
import threading

WINDOW_TITLE = "gesture-desk Status"

STATE_STYLE: dict[str, tuple[str, str]] = {
    "ACTIVE": ("#46dc6e", "监听"),
    "STANDBY": ("#8a92a0", "待机"),
    "TASK_VIEW": ("#28c8ff", "任务视图"),
    "SNAP_ASSIST": ("#28c8ff", "分屏选窗"),
    "PICKER": ("#28c8ff", "选窗"),
    "PAUSED": ("#eb503c", "已暂停"),
    "YIELD": ("#f5a623", "键鼠防误触"),
}

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


class StatusDotOverlay:
    """Process-isolated click-through corner status indicator."""

    def __init__(self, visible: bool = True) -> None:
        self._lock = threading.Lock()
        cmd = (
            [sys.executable, "--status-dot-serve"]
            if getattr(sys, "frozen", False)
            else [sys.executable, __file__, "--serve"]
        )
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        self.set_visible(visible)

    def _send(self, payload: dict) -> None:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._lock:
            if self._proc.poll() is not None or self._proc.stdin is None:
                return
            try:
                self._proc.stdin.write(line)
                self._proc.stdin.flush()
            except OSError:
                pass

    def set_state(self, state: str) -> None:
        self._send({"cmd": "state", "state": state})

    def set_visible(self, visible: bool) -> None:
        self._send({"cmd": "visible", "visible": bool(visible)})

    def stop(self) -> None:
        self._send({"cmd": "stop"})
        try:
            self._proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()


def _make_click_through(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(
        hwnd,
        GWL_EXSTYLE,
        style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
    )


def _serve() -> int:
    import tkinter as tk

    cmd_q: queue.Queue[dict] = queue.Queue()

    def stdin_reader() -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                cmd_q.put(json.loads(line))
            except json.JSONDecodeError:
                continue
        cmd_q.put({"cmd": "stop"})

    threading.Thread(target=stdin_reader, name="status-dot-stdin", daemon=True).start()

    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    try:
        root.attributes("-alpha", 0.86)
    except tk.TclError:
        pass

    bg = "#14161b"
    root.configure(bg=bg)

    frame = tk.Frame(root, bg=bg, padx=9, pady=4, highlightthickness=1, highlightbackground="#2c313c")
    frame.pack()

    dot = tk.Canvas(frame, width=10, height=10, bg=bg, highlightthickness=0)
    dot.pack(side="left", padx=(0, 6))
    oval = dot.create_oval(1, 1, 9, 9, fill="#8a92a0", outline="")

    lbl = tk.Label(frame, text="待机", bg=bg, fg="#e5e9f0", font=("Microsoft YaHei UI", 9))
    lbl.pack(side="left")

    def position_top_right() -> None:
        root.update_idletasks()
        w = root.winfo_reqwidth()
        h = root.winfo_reqheight()
        sw = root.winfo_screenwidth()
        root.geometry(f"{w}x{h}+{max(0, sw - w - 18)}+14")

    position_top_right()
    root.update_idletasks()
    hwnd = root.winfo_id()
    # Apply extended styles to the actual top-level frame parent
    if sys.platform == "win32":
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        parent = user32.GetParent(hwnd)
        _make_click_through(parent or hwnd)

    visible = True
    cur_state = "STANDBY"

    def apply_state(state: str) -> None:
        nonlocal cur_state
        cur_state = state
        color, text = STATE_STYLE.get(state, ("#8a92a0", state))
        dot.itemconfig(oval, fill=color)
        lbl.configure(text=text)
        position_top_right()

    def poll() -> None:
        nonlocal visible
        should_stop = False
        new_state = None
        new_visible = None
        while True:
            try:
                msg = cmd_q.get_nowait()
            except queue.Empty:
                break
            cmd = msg.get("cmd")
            if cmd == "stop":
                should_stop = True
            elif cmd == "state":
                new_state = msg.get("state")
            elif cmd == "visible":
                new_visible = bool(msg.get("visible"))

        if should_stop:
            root.destroy()
            return
        if new_state is not None:
            apply_state(new_state)
        if new_visible is not None and new_visible != visible:
            visible = new_visible
            if visible:
                root.deiconify()
                position_top_right()
            else:
                root.withdraw()

        root.after(40, poll)

    root.after(40, poll)
    root.mainloop()
    return 0


if __name__ == "__main__":
    if "--serve" in sys.argv:
        raise SystemExit(_serve())
