"""Floating numbered Win32 window picker overlay (isolated tkinter subprocess).

Runs tkinter on its own main thread (avoiding Tcl_AsyncDelete on Windows) while
displaying up to 4 big numbered cards per page with crisp Chinese font rendering.
Communicates with gesture_mvp.py via newline-delimited JSON over stdin/stdout.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
from typing import Callable

WINDOW_TITLE = "gesture-desk Picker"
CARDS_PER_PAGE = 4


class WindowPickerOverlay:
    """Process-isolated topmost dark picker bar driven by JSON commands."""

    def __init__(self, on_click_window: Callable[[dict], None] | None = None) -> None:
        self.on_click_window = on_click_window
        self._lock = threading.Lock()
        cmd = (
            [sys.executable, "--picker-serve"]
            if getattr(sys, "frozen", False)
            else [sys.executable, __file__, "--serve"]
        )
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        self._reader = threading.Thread(target=self._read_events, name="window-picker-events", daemon=True)
        self._reader.start()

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

    def _read_events(self) -> None:
        if self._proc.stdout is None:
            return
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("event") == "click" and self.on_click_window is not None:
                self.on_click_window(msg["window"])

    def show(
        self,
        page_windows: list[dict],
        page_idx: int,
        total_pages: int,
        dry_run: bool,
        candidate_slot: int | None = None,
        candidate_progress: float = 0.0,
    ) -> None:
        self._send({
            "cmd": "show",
            "page_windows": page_windows,
            "page_idx": page_idx,
            "total_pages": total_pages,
            "dry_run": dry_run,
            "candidate_slot": candidate_slot,
            "candidate_progress": candidate_progress,
        })

    def hide(self) -> None:
        self._send({"cmd": "hide"})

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
        self._reader.join(timeout=1.0)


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

    threading.Thread(target=stdin_reader, name="picker-stdin", daemon=True).start()

    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg="#15171c")
    try:
        root.attributes("-alpha", 0.94)
    except tk.TclError:
        pass

    outer = tk.Frame(root, bg="#15171c", padx=18, pady=14, highlightthickness=1, highlightbackground="#3a404d")
    outer.pack(fill="both", expand=True)

    header = tk.Label(
        outer,
        text="",
        bg="#15171c",
        fg="#e5e9f0",
        font=("Microsoft YaHei UI", 12, "bold"),
        anchor="w",
    )
    header.pack(fill="x", pady=(0, 10))

    cards_frame = tk.Frame(outer, bg="#15171c")
    cards_frame.pack(fill="x")

    card_widgets: list[dict] = []
    current_windows: list[dict] = []

    def emit_click(win: dict) -> None:
        sys.stdout.write(json.dumps({"event": "click", "window": win}, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def make_click_handler(slot_idx: int):
        def _handler(_event=None):
            if slot_idx < len(current_windows):
                emit_click(current_windows[slot_idx])
        return _handler

    for i in range(CARDS_PER_PAGE):
        card = tk.Frame(
            cards_frame,
            bg="#20242c",
            padx=14,
            pady=12,
            width=210,
            height=104,
            highlightthickness=2,
            highlightbackground="#333945",
            cursor="hand2",
        )
        card.pack(side="left", padx=(0 if i == 0 else 10, 0))
        card.pack_propagate(False)

        num_lbl = tk.Label(
            card,
            text=str(i + 1),
            bg="#2c3240",
            fg="#7ee787",
            font=("Microsoft YaHei UI", 16, "bold"),
            width=2,
        )
        num_lbl.pack(anchor="w")

        title_lbl = tk.Label(
            card,
            text="",
            bg="#20242c",
            fg="#f0f3f7",
            font=("Microsoft YaHei UI", 10),
            anchor="nw",
            justify="left",
            wraplength=180,
        )
        title_lbl.pack(fill="both", expand=True, pady=(6, 4))

        bar_bg = tk.Frame(card, bg="#2c3240", height=5)
        bar_bg.pack(fill="x", side="bottom")
        bar_fill = tk.Frame(bar_bg, bg="#46dc6e", height=5, width=0)
        bar_fill.place(x=0, y=0, relheight=1.0, relwidth=0.0)

        handler = make_click_handler(i)
        for widget in (card, num_lbl, title_lbl, bar_bg, bar_fill):
            widget.bind("<Button-1>", handler)

        card_widgets.append({
            "frame": card,
            "num": num_lbl,
            "title": title_lbl,
            "bar_fill": bar_fill,
        })

    footer = tk.Label(
        outer,
        text="伸 1 / 2 / 3 / 4 根手指直接切换（也可鼠标直点）  |  挥左/右翻页  |  五指张开取消",
        bg="#15171c",
        fg="#9aa3b2",
        font=("Microsoft YaHei UI", 9),
        anchor="center",
    )
    footer.pack(fill="x", pady=(10, 0))

    root.withdraw()

    def center_window() -> None:
        root.update_idletasks()
        w = root.winfo_reqwidth()
        h = root.winfo_reqheight()
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        root.geometry(f"{w}x{h}+{x}+{y}")

    def apply_show(msg: dict) -> None:
        nonlocal current_windows
        page_windows = msg["page_windows"]
        page_idx = msg["page_idx"]
        total_pages = msg["total_pages"]
        dry_run = msg["dry_run"]
        candidate_slot = msg["candidate_slot"]
        candidate_progress = msg["candidate_progress"]

        current_windows = list(page_windows)
        mode_tag = " [DRY-RUN]" if dry_run else ""
        page_str = f"   第 {page_idx + 1}/{total_pages} 页" if total_pages > 1 else ""
        header.configure(text=f"选择窗口{page_str}{mode_tag}")

        for i, cw in enumerate(card_widgets):
            if i < len(page_windows):
                win = page_windows[i]
                raw_title = win["title"]
                if len(raw_title) > 34:
                    raw_title = raw_title[:33] + "…"
                if win.get("minimized"):
                    raw_title = "[最小化] " + raw_title

                is_cand = (candidate_slot == i)
                border_col = "#46dc6e" if is_cand else "#333945"
                bg_col = "#27303a" if is_cand else "#20242c"
                cw["frame"].configure(highlightbackground=border_col, bg=bg_col)
                cw["title"].configure(text=raw_title, bg=bg_col, fg="#ffffff" if is_cand else "#d8dee9")
                cw["num"].configure(
                    text=str(i + 1),
                    fg="#15171c" if is_cand else "#7ee787",
                    bg="#46dc6e" if is_cand else "#2c3240",
                )
                prog = max(0.0, min(1.0, float(candidate_progress))) if is_cand else 0.0
                cw["bar_fill"].place(x=0, y=0, relheight=1.0, relwidth=prog)
            else:
                cw["frame"].configure(highlightbackground="#242830", bg="#191b21")
                cw["title"].configure(text="（空）", bg="#191b21", fg="#525a68")
                cw["num"].configure(text=str(i + 1), fg="#525a68", bg="#22262e")
                cw["bar_fill"].place(x=0, y=0, relheight=1.0, relwidth=0.0)

        if root.state() == "withdrawn":
            center_window()
            root.deiconify()
            root.lift()

    def poll() -> None:
        latest_show = None
        should_hide = False
        should_stop = False
        while True:
            try:
                msg = cmd_q.get_nowait()
            except queue.Empty:
                break
            kind = msg.get("cmd")
            if kind == "show":
                latest_show = msg
                should_hide = False
            elif kind == "hide":
                latest_show = None
                should_hide = True
            elif kind == "stop":
                should_stop = True

        if should_stop:
            root.destroy()
            return
        if should_hide:
            root.withdraw()
        elif latest_show is not None:
            apply_show(latest_show)

        root.after(25, poll)

    root.after(25, poll)
    root.mainloop()
    return 0


if __name__ == "__main__":
    if "--serve" in sys.argv:
        raise SystemExit(_serve())
