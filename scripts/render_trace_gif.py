"""Render a privacy-free demo GIF directly from recorded 21-point skeleton trace.

Reads numeric hand-landmark coordinates from a local session_trace.jsonl
(NO webcam video, NO screenshots, NO window titles) and renders crisp
vector animations over generic placeholder windows (Browser/Editor/Notes/Terminal).
"""

from __future__ import annotations

import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
TRACE_PATH = ROOT / "session_trace.jsonl"
OUT_GIF = ROOT / "assets" / "demo.gif"

SCALE = 2
W, H = 800 * SCALE, 440 * SCALE
FINAL_W, FINAL_H = 800, 440

BG = (13, 16, 22)
PANEL_BG = (20, 24, 33)
PANEL_BORDER = (46, 54, 68)
CARD_BG = (30, 36, 48)
CARD_BORDER = (62, 72, 92)
TEXT_PRI = (232, 238, 247)
TEXT_SEC = (146, 158, 178)
TEXT_DIM = (96, 108, 128)
GREEN = (70, 220, 110)
BLUE = (40, 200, 255)
AMBER = (245, 166, 35)
GRAY = (138, 146, 160)

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]

# Active config bounds (matches config.json)
ROI_X1, ROI_X2 = 0.08, 0.95
ROI_Y1, ROI_Y2 = 0.42, 0.85
CUR_X1, CUR_X2 = 0.54, 0.78
CUR_Y1, CUR_Y2 = 0.57, 0.70


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\segoeuib.ttf"]
        if bold
        else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeui.ttf"]
    )
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size * SCALE)
    return ImageFont.load_default()


F_TITLE = load_font(13, bold=True)
F_HEAD = load_font(10, bold=True)
F_BODY = load_font(10, bold=False)
F_SMALL = load_font(9, bold=False)
F_BADGE = load_font(10, bold=True)


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def draw_rounded(draw: ImageDraw.ImageDraw, box, r, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, radius=r * SCALE, fill=fill, outline=outline, width=max(1, width * SCALE))


def draw_status_pill(draw: ImageDraw.ImageDraw, rx: float, ry: float, color, text: str):
    bbox = draw.textbbox((0, 0), text, font=F_BADGE)
    tw = bbox[2] - bbox[0]
    pw = tw + 28 * SCALE
    ph = 24 * SCALE
    x1 = rx - pw
    draw_rounded(draw, (x1, ry, rx, ry + ph), 12, fill=(18, 22, 30), outline=(52, 60, 76), width=1)
    r = 4.2 * SCALE
    draw.ellipse((x1 + 12 * SCALE - r, ry + ph * 0.5 - r, x1 + 12 * SCALE + r, ry + ph * 0.5 + r), fill=color)
    draw.text((x1 + 21 * SCALE, ry + 4 * SCALE), text, font=F_BADGE, fill=TEXT_PRI)


def draw_window_card(draw: ImageDraw.ImageDraw, box, title: str, accent, highlighted: bool = False, kind: str = "editor"):
    x1, y1, x2, y2 = box
    w_box, h_box = x2 - x1, y2 - y1
    draw_rounded(draw, (x1, y1, x2, y2), 7, fill=CARD_BG, outline=(accent if highlighted else CARD_BORDER), width=(2 if highlighted else 1))
    bar_h = min(22 * SCALE, max(12 * SCALE, h_box * 0.22))
    draw.rounded_rectangle((x1 + 1, y1 + 1, x2 - 1, y1 + bar_h), radius=6 * SCALE, fill=(38, 45, 60))
    draw.rectangle((x1 + 1, y1 + bar_h * 0.55, x2 - 1, y1 + bar_h), fill=(38, 45, 60))
    for i, c in enumerate(((96, 108, 128), (110, 122, 142), accent)):
        dx, dy, r = x1 + (9 + i * 9) * SCALE, y1 + bar_h * 0.5, 2.4 * SCALE
        draw.ellipse((dx - r, dy - r, dx + r, dy + r), fill=c)
    if w_box > 90 * SCALE:
        draw.text((x1 + 36 * SCALE, y1 + 3 * SCALE), title, font=F_SMALL, fill=(TEXT_PRI if highlighted else TEXT_SEC))

    cy = y1 + bar_h + 10 * SCALE
    pad = 12 * SCALE
    inner_w = max(10 * SCALE, w_box - pad * 2)
    line_h = max(3 * SCALE, min(6 * SCALE, h_box * 0.055))
    gap = line_h + 6 * SCALE
    rows = int((y2 - cy - 10 * SCALE) // gap)
    if kind == "browser":
        if y2 - cy > 20 * SCALE:
            draw.rounded_rectangle((x1 + pad, cy, x2 - pad, cy + line_h + 3 * SCALE), radius=3 * SCALE, fill=(50, 58, 76))
        gy = cy + gap + 4 * SCALE
        gh = max(10 * SCALE, (y2 - gy - 12 * SCALE) * 0.58)
        if y2 - gy > 24 * SCALE:
            draw.rounded_rectangle((x1 + pad, gy, x1 + pad + inner_w * 0.46, gy + gh), radius=4 * SCALE, fill=(44, 54, 72))
            draw.rounded_rectangle((x1 + pad + inner_w * 0.52, gy, x2 - pad, gy + gh), radius=4 * SCALE, fill=(44, 54, 72))
    else:
        widths = [0.62, 0.84, 0.48, 0.78, 0.88, 0.42, 0.68]
        for i in range(max(0, min(rows, len(widths)))):
            col = accent if (i in (0, 3) and kind == "editor") else ((70, 170, 110) if (kind == "terminal" and i % 2 == 0) else (62, 73, 94))
            draw.rounded_rectangle((x1 + pad, cy + i * gap, x1 + pad + inner_w * widths[i], cy + i * gap + line_h), radius=2 * SCALE, fill=col)


def draw_cursor_arrow(draw: ImageDraw.ImageDraw, x: float, y: float, ring_t: float = 0.0, accent=BLUE):
    if ring_t > 0.0:
        rr = int((6 + 22 * ring_t) * SCALE)
        col = tuple(int(lerp(accent[i], PANEL_BG[i], ring_t * 0.72)) for i in range(3))
        draw.ellipse((x - rr, y - rr, x + rr, y + rr), outline=col, width=max(1, int(2.2 * SCALE)))
    s = SCALE
    poly = [
        (x, y),
        (x, y + 15 * s),
        (x + 4 * s, y + 11.5 * s),
        (x + 7.5 * s, y + 17.5 * s),
        (x + 10.5 * s, y + 16 * s),
        (x + 7 * s, y + 10 * s),
        (x + 12 * s, y + 10 * s),
    ]
    draw.polygon(poly, fill=(248, 250, 255), outline=(22, 26, 36))


def map_lm_to_cursor(lm: list[list[float]], x_range: tuple[float, float] | None = None) -> tuple[float, float]:
    ix, iy = lm[8][0], lm[8][1]
    nx = clamp((ix - CUR_X1) / (CUR_X2 - CUR_X1))
    ny = clamp((iy - CUR_Y1) / (CUR_Y2 - CUR_Y1))
    if x_range is not None:
        lo, hi = x_range
        nx = lo + nx * (hi - lo)
    return nx, ny


def draw_real_hand(draw: ImageDraw.ImageDraw, cam_box, lm: list[list[float]], color, dim: bool = False, trail=None):
    cx1, cy1, cx2, cy2 = cam_box
    cw, ch = cx2 - cx1, cy2 - cy1
    if trail:
        for i, (tx, ty) in enumerate(trail):
            frac = (i + 1) / max(1, len(trail))
            rad = int((2 + 3.5 * frac) * SCALE)
            col = tuple(int(c * (0.25 + 0.55 * frac)) for c in color)
            draw.ellipse((cx1 + tx * cw - rad, cy1 + ty * ch - rad, cx1 + tx * cw + rad, cy1 + ty * ch + rad), fill=col)

    pts = [(cx1 + x * cw, cy1 + y * ch) for (x, y) in lm]
    line_col = tuple(int(c * 0.55) for c in color) if dim else color
    dot_col = (145, 155, 170) if dim else (246, 250, 255)
    for a, b in HAND_CONNECTIONS:
        draw.line((pts[a], pts[b]), fill=line_col, width=max(2, int(2.6 * SCALE)))
    for i, (px, py) in enumerate(pts):
        r = int((3.1 if i in (0, 4, 8, 12, 16, 20) else 2.2) * SCALE)
        draw.ellipse((px - r, py - r, px + r, py + r), fill=dot_col)


def load_clip(rows: list[dict], t0: float, t1: float) -> list[dict]:
    return [r for r in rows if t0 <= r["t"] <= t1 and r.get("lm")]


def render_frame(
    scene_idx: int,
    row: dict,
    trail: list[tuple[float, float]],
    hud_label: str,
    hud_color,
    pill_text: str,
    caption: str,
    show_cursor_box: bool,
    cursor_box_label: str,
    desktop_fn,
    toast_text: str = "",
) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    # Header
    draw.text((22 * SCALE, 12 * SCALE), "gesture-desk", font=F_TITLE, fill=TEXT_PRI)
    draw.text((126 * SCALE, 14 * SCALE), "真实骨架回放 · 零画面 / 零隐私泄露", font=F_BODY, fill=TEXT_SEC)
    draw_status_pill(draw, W - 22 * SCALE, 10 * SCALE, GREEN, "100% 离线实录骨架")

    # Left simulated camera panel
    cam_box = (20 * SCALE, 44 * SCALE, 326 * SCALE, 372 * SCALE)
    cx1, cy1, cx2, cy2 = cam_box
    cw, ch = cx2 - cx1, cy2 - cy1
    draw_rounded(draw, cam_box, 10, fill=PANEL_BG, outline=PANEL_BORDER, width=1)

    grid_step = 32 * SCALE
    for gx in range(int(cx1 + grid_step), int(cx2), grid_step):
        draw.line(((gx, cy1 + 2), (gx, cy2 - 2)), fill=(28, 33, 45), width=1)
    for gy in range(int(cy1 + grid_step), int(cy2), grid_step):
        draw.line(((cx1 + 2, gy), (cx2 - 2, gy)), fill=(28, 33, 45), width=1)

    # ROI masks
    y_top_end = cy1 + ch * ROI_Y1
    y_bot_start = cy1 + ch * ROI_Y2
    draw.rounded_rectangle((cx1 + 2, cy1 + 2, cx2 - 2, y_top_end), radius=9 * SCALE, fill=(28, 22, 26))
    draw.rectangle((cx1 + 2, y_top_end - 12 * SCALE, cx2 - 2, y_top_end), fill=(28, 22, 26))
    draw.rounded_rectangle((cx1 + 2, y_bot_start, cx2 - 2, cy2 - 2), radius=9 * SCALE, fill=(24, 24, 30))
    draw.rectangle((cx1 + 2, y_bot_start, cx2 - 2, y_bot_start + 12 * SCALE), fill=(24, 24, 30))

    roi_col = AMBER if hud_color == AMBER else (65, 165, 105)
    draw.rectangle((cx1 + cw * ROI_X1, y_top_end, cx1 + cw * ROI_X2, y_bot_start), outline=roi_col, width=max(1, int(1.2 * SCALE)))
    draw.text((cx1 + 14 * SCALE, cy1 + 11 * SCALE), "TOP MASKED (0–42%) · 挠头屏蔽", font=F_SMALL, fill=(148, 112, 118))
    draw.text((cx1 + cw * ROI_X1 + 6 * SCALE, y_top_end + 5 * SCALE), "ACTIVE ZONE", font=F_SMALL, fill=(AMBER if hud_color == AMBER else (85, 185, 120)))
    draw.text((cx1 + 14 * SCALE, y_bot_start + 13 * SCALE), "BOTTOM MASKED (85–100%) · 手机区", font=F_SMALL, fill=TEXT_DIM)

    # Optional cursor box (real config bounds: x=[0.54,0.78], y=[0.57,0.70])
    if show_cursor_box:
        cb = (cx1 + cw * CUR_X1, cy1 + ch * CUR_Y1, cx1 + cw * CUR_X2, cy1 + ch * CUR_Y2)
        draw.rectangle(cb, outline=BLUE, width=2 * SCALE)
        draw.text((cb[0], cb[1] - 15 * SCALE), cursor_box_label, font=F_SMALL, fill=BLUE)

    # Draw real recorded 21-point hand skeleton
    pose_dim = row.get("pose") == "fist"
    draw_real_hand(draw, cam_box, row["lm"], hud_color if not pose_dim else GRAY, dim=pose_dim, trail=trail)

    # Top-left HUD badge inside camera
    draw_rounded(draw, (cx1 + 10 * SCALE, cy1 + 32 * SCALE, cx1 + 142 * SCALE, cy1 + 54 * SCALE), 6, fill=(14, 17, 24), outline=hud_color, width=1)
    draw.text((cx1 + 18 * SCALE, cy1 + 35 * SCALE), hud_label, font=F_BADGE, fill=hud_color)

    # Pose readout bottom-right of active zone
    pose_lbl = row.get("pose") or "relaxed"
    draw.text((cx1 + 16 * SCALE, cy2 - 22 * SCALE), f"pose: {pose_lbl}", font=F_SMALL, fill=TEXT_SEC)
    if row.get("hold", 0) > 0:
        bx1, bx2 = cx1 + 120 * SCALE, cx2 - 18 * SCALE
        by = cy2 - 17 * SCALE
        draw.rounded_rectangle((bx1, by, bx2, by + 5 * SCALE), radius=2 * SCALE, fill=(44, 52, 66))
        draw.rounded_rectangle((bx1, by, bx1 + (bx2 - bx1) * clamp(row["hold"]), by + 5 * SCALE), radius=2 * SCALE, fill=hud_color)

    # Right simulated desktop panel
    desk_box = (340 * SCALE, 44 * SCALE, 780 * SCALE, 372 * SCALE)
    dx1, dy1, dx2, dy2 = desk_box
    dw, dh = dx2 - dx1, dy2 - dy1
    draw_rounded(draw, desk_box, 10, fill=(17, 21, 29), outline=PANEL_BORDER, width=1)
    tb_h = 26 * SCALE
    draw.rounded_rectangle((dx1 + 2, dy2 - tb_h, dx2 - 2, dy2 - 2), radius=8 * SCALE, fill=(24, 29, 40))
    draw.rectangle((dx1 + 2, dy2 - tb_h, dx2 - 2, dy2 - tb_h * 0.5), fill=(24, 29, 40))
    for i, c in enumerate((BLUE, GREEN, GRAY, AMBER)):
        bx = dx1 + dw * 0.5 + (i - 1.5) * 26 * SCALE
        by = dy2 - tb_h * 0.5
        draw_rounded(draw, (bx - 8 * SCALE, by - 7 * SCALE, bx + 8 * SCALE, by + 7 * SCALE), 3, fill=c if i < 2 else (58, 66, 82))

    desktop_fn(draw, (dx1 + 16 * SCALE, dy1 + 42 * SCALE, dx2 - 16 * SCALE, dy2 - tb_h - 14 * SCALE))

    if toast_text:
        bbox = draw.textbbox((0, 0), toast_text, font=F_BADGE)
        tw = bbox[2] - bbox[0]
        tx1 = dx1 + 14 * SCALE
        draw_rounded(draw, (tx1, dy1 + 10 * SCALE, tx1 + tw + 18 * SCALE, dy1 + 33 * SCALE), 6, fill=(24, 30, 42), outline=hud_color, width=1)
        draw.text((tx1 + 9 * SCALE, dy1 + 14 * SCALE), toast_text, font=F_BADGE, fill=hud_color)

    draw_status_pill(draw, dx2 - 12 * SCALE, dy1 + 10 * SCALE, hud_color, pill_text)

    # Bottom caption strip
    draw_rounded(draw, (20 * SCALE, 384 * SCALE, 780 * SCALE, 424 * SCALE), 8, fill=PANEL_BG, outline=PANEL_BORDER, width=1)
    draw.text((34 * SCALE, 395 * SCALE), caption, font=F_HEAD, fill=TEXT_PRI)
    for i in range(4):
        sx = 708 * SCALE + i * 16 * SCALE
        sy = 404 * SCALE
        if i == scene_idx:
            draw_rounded(draw, (sx - 6 * SCALE, sy - 4 * SCALE, sx + 6 * SCALE, sy + 4 * SCALE), 4, fill=AMBER if i == 3 else BLUE)
        else:
            r = 3.5 * SCALE
            draw.ellipse((sx - r, sy - r, sx + r, sy + r), fill=(68, 78, 96))

    return img.resize((FINAL_W, FINAL_H), Image.Resampling.LANCZOS)


def main() -> None:
    rows = [json.loads(l) for l in TRACE_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    raw_frames: list[Image.Image] = []

    # Scene 1: REAL open_palm -> task_view -> relaxed move -> peace click hovered card (92.8..95.1)
    clip1 = load_clip(rows, 92.8, 95.1)
    t_tv = next(r["t"] for r in clip1 if r.get("ev", {}).get("action") == "task_view")
    t_c1 = next(r["t"] for r in clip1 if r.get("ev", {}).get("action") == "left_click")
    card_meta = [("Browser", BLUE, "browser"), ("Editor", GREEN, "editor"), ("Notes", AMBER, "notes"), ("Terminal", GRAY, "terminal")]
    picked_idx = 1
    for r in clip1:
        t = r["t"]
        if t < t_tv:
            def desk(dr, area):
                draw_window_card(dr, area, "Browser", BLUE, kind="browser")
            raw_frames.append(render_frame(0, r, [], "ACTIVE", GREEN, "监听", "① 张掌进任务视图 → 自然手移光标 → V 字切窗", False, "", desk))
        elif t < t_c1:
            mx, my = map_lm_to_cursor(r["lm"])
            picked_idx = (0 if mx < 0.5 else 1) + (0 if my < 0.5 else 2)
            def desk(dr, area, mx=mx, my=my, hover_idx=picked_idx):
                ax1, ay1, ax2, ay2 = area
                aw, ah = ax2 - ax1, ay2 - ay1
                boxes = [
                    (ax1, ay1, ax1 + aw * 0.48, ay1 + ah * 0.46),
                    (ax1 + aw * 0.52, ay1, ax2, ay1 + ah * 0.46),
                    (ax1, ay1 + ah * 0.52, ax1 + aw * 0.48, ay2),
                    (ax1 + aw * 0.52, ay1 + ah * 0.52, ax2, ay2),
                ]
                for idx_c, (box, (name, col, kind)) in enumerate(zip(boxes, card_meta)):
                    draw_window_card(dr, box, name, col, highlighted=(idx_c == hover_idx), kind=kind)
                cx = lerp(ax1, ax2, mx)
                cy = lerp(ay1, ay2, my)
                draw_cursor_arrow(dr, cx, cy, accent=GREEN)
            raw_frames.append(render_frame(0, r, [], "TASK VIEW", BLUE, "任务视图", "① 张掌进任务视图 → 自然手移光标 → V 字切窗", True, "CURSOR BOX", desk, "Win+Tab"))
        else:
            p_name, p_col, p_kind = card_meta[picked_idx]
            def desk(dr, area, n=p_name, c=p_col, k=p_kind):
                draw_window_card(dr, area, n, c, highlighted=True, kind=k)
            raw_frames.append(render_frame(0, r, [], "ACTIVE", GREEN, "监听", "① 张掌进任务视图 → 自然手移光标 → V 字切窗", False, "", desk, f"V → 切到 {p_name}"))

    # Hold final frame of scene 1 briefly
    for _ in range(4):
        raw_frames.append(raw_frames[-1])

    # Scene 2: REAL swipe_left -> snap_left -> opposite RIGHT-HALF cursor -> peace click hovered right tile (95.2..98.1)
    clip2 = load_clip(rows, 95.2, 98.1)
    t_sl = next(r["t"] for r in clip2 if r.get("ev", {}).get("action") == "snap_left")
    t_c2 = next(r["t"] for r in clip2 if r.get("ev", {}).get("action") == "left_click")
    palm_trail: list[tuple[float, float]] = []
    picked_right_top = True
    left_name, left_col, left_kind = card_meta[picked_idx]
    for r in clip2:
        t = r["t"]
        palm_trail.append((r["lm"][9][0], r["lm"][9][1]))
        if len(palm_trail) > 5:
            palm_trail.pop(0)
        if t < t_sl:
            def desk(dr, area, n=left_name, c=left_col, k=left_kind):
                draw_window_card(dr, area, n, c, highlighted=True, kind=k)
            raw_frames.append(render_frame(1, r, palm_trail, "ACTIVE", GREEN, "监听", "② 左甩分屏 → 自动对侧右半区选窗 → V 字完成分屏", False, "", desk))
        elif t < t_c2:
            mx, my = map_lm_to_cursor(r["lm"], x_range=(0.52, 0.98))
            picked_right_top = my < 0.50
            def desk(dr, area, mx=mx, my=my, pick_top=picked_right_top, n=left_name, c=left_col, k=left_kind):
                ax1, ay1, ax2, ay2 = area
                aw, ah = ax2 - ax1, ay2 - ay1
                draw_window_card(dr, (ax1, ay1, ax1 + aw * 0.485, ay2), n, c, highlighted=True, kind=k)
                rx1, rx2 = ax1 + aw * 0.515, ax2
                draw_rounded(dr, (rx1, ay1, rx2, ay2), 8, fill=(22, 27, 37), outline=BLUE, width=1)
                draw_window_card(dr, (rx1 + 8 * SCALE, ay1 + 8 * SCALE, rx2 - 8 * SCALE, ay1 + ah * 0.47), "Browser", BLUE, highlighted=pick_top, kind="browser")
                draw_window_card(dr, (rx1 + 8 * SCALE, ay1 + ah * 0.52, rx2 - 8 * SCALE, ay2 - 8 * SCALE), "Editor", GREEN, highlighted=(not pick_top), kind="editor")
                draw_cursor_arrow(dr, lerp(ax1, ax2, mx), lerp(ay1, ay2, my), accent=BLUE)
            raw_frames.append(render_frame(1, r, [], "SNAP ASSIST", BLUE, "分屏选窗", "② 左甩分屏 → 自动对侧右半区选窗 → V 字完成分屏", True, "SNAP R-HALF", desk, "Win+← → 对侧右半区"))
        else:
            r_name, r_col, r_kind = ("Browser", BLUE, "browser") if picked_right_top else ("Editor", GREEN, "editor")
            def desk(dr, area, n=left_name, c=left_col, k=left_kind, rn=r_name, rc=r_col, rk=r_kind):
                ax1, ay1, ax2, ay2 = area
                aw = ax2 - ax1
                draw_window_card(dr, (ax1, ay1, ax1 + aw * 0.485, ay2), n, c, highlighted=True, kind=k)
                draw_window_card(dr, (ax1 + aw * 0.515, ay1, ax2, ay2), rn, rc, highlighted=True, kind=rk)
            raw_frames.append(render_frame(1, r, [], "ACTIVE", GREEN, "监听", "② 左甩分屏 → 自动对侧右半区选窗 → V 字完成分屏", False, "", desk, "完成左右分屏"))

    for _ in range(8):
        raw_frames.append(raw_frames[-1])

    # Scene 3: REAL snap_left -> open_palm escape -> fist neutral rest (73.2..77.2)
    clip3 = load_clip(rows, 73.2, 77.2)[::2]  # slight speedup for snappy pacing
    t_sl3 = next((r["t"] for r in clip3 if r.get("ev", {}).get("action") == "snap_left"), 73.43)
    t_esc = next((r["t"] for r in clip3 if r.get("ev", {}).get("action") == "escape"), 75.52)
    for r in clip3:
        t = r["t"]
        if t < t_esc:
            def desk(dr, area):
                ax1, ay1, ax2, ay2 = area
                aw, ah = ax2 - ax1, ay2 - ay1
                draw_window_card(dr, (ax1, ay1, ax1 + aw * 0.485, ay2), "Editor", GREEN, kind="editor")
                rx1, rx2 = ax1 + aw * 0.515, ax2
                draw_rounded(dr, (rx1, ay1, rx2, ay2), 8, fill=(22, 27, 37), outline=BLUE, width=1)
                draw_window_card(dr, (rx1 + 8 * SCALE, ay1 + 8 * SCALE, rx2 - 8 * SCALE, ay1 + ah * 0.47), "Browser", BLUE, kind="browser")
                draw_window_card(dr, (rx1 + 8 * SCALE, ay1 + ah * 0.52, rx2 - 8 * SCALE, ay2 - 8 * SCALE), "Notes", AMBER, kind="notes")
            raw_frames.append(render_frame(2, r, [], "SNAP ASSIST", BLUE, "分屏选窗", "③ 不想选时张掌取消 (Esc) · 攥拳为安全休息态", True, "SNAP R-HALF", desk, "张掌保持 → Esc"))
        else:
            is_fist = r.get("pose") == "fist"
            def desk(dr, area):
                ax1, ay1, ax2, ay2 = area
                aw = ax2 - ax1
                draw_window_card(dr, (ax1, ay1, ax1 + aw * 0.485, ay2), "Editor", GREEN if not is_fist else GRAY, kind="editor")
                draw_window_card(dr, (ax1 + aw * 0.515, ay1, ax2, ay2), "Browser", GRAY, kind="browser")
            raw_frames.append(render_frame(2, r, [], "ACTIVE" if not is_fist else "REST (FIST)", GREEN if not is_fist else GRAY, "监听", "③ 不想选时张掌取消 (Esc) · 攥拳为安全休息态", False, "", desk, "已取消 · 攥拳休息不误触" if is_fist else "Esc 已取消"))

    for _ in range(5):
        raw_frames.append(raw_frames[-1])

    # Scene 4: REAL peace -> maximize (Win+Up) (102.0..103.3) + guard badge note
    clip4 = load_clip(rows, 102.0, 103.3)
    t_max = next(r["t"] for r in clip4 if r.get("ev", {}).get("action") == "maximize")
    for idx, r in enumerate(clip4):
        if r["t"] < t_max:
            def desk(dr, area):
                ax1, ay1, ax2, ay2 = area
                draw_window_card(dr, (ax1 + 36 * SCALE, ay1 + 26 * SCALE, ax2 - 36 * SCALE, ay2 - 22 * SCALE), "Editor", GREEN, kind="editor")
            raw_frames.append(render_frame(3, r, [], "ACTIVE", GREEN, "监听", "④ 普通模式 V 字最大化 (Win+↑) · 键鼠操作自动静默 10s", False, "", desk, "V 字 → 最大化"))
        else:
            def desk(dr, area):
                draw_window_card(dr, area, "Editor (Maximized)", GREEN, highlighted=True, kind="editor")
            raw_frames.append(render_frame(3, r, [], "ACTIVE", GREEN, "监听", "④ 普通模式 V 字最大化 (Win+↑) · 键鼠操作自动静默 10s", False, "", desk, "Win+↑ 已最大化"))

    # Hold maximized frame, then show brief amber 10s guard state using last pose dimmed
    last_r = dict(clip4[-1])
    last_r["pose"] = "fist"
    for _ in range(6):
        raw_frames.append(raw_frames[-1])
    for i in range(10):
        rem = 10.0 - i * 0.2
        def desk_g(dr, area, rem=rem):
            draw_window_card(dr, area, "Editor (Maximized)", GRAY, kind="editor")
            ax1, ay1, ax2, ay2 = area
            bx1, by1, bx2, by2 = ax1 + 60 * SCALE, ay1 + 92 * SCALE, ax2 - 60 * SCALE, ay1 + 162 * SCALE
            draw_rounded(dr, (bx1, by1, bx2, by2), 10, fill=(32, 26, 18), outline=AMBER, width=2)
            dr.text((bx1 + 22 * SCALE, by1 + 16 * SCALE), f"键鼠操作防误触 · 暂停 {rem:.1f}s", font=F_HEAD, fill=AMBER)
            dr.text((bx1 + 22 * SCALE, by1 + 40 * SCALE), "后台跳过模型推理，停手自动恢复", font=F_SMALL, fill=TEXT_SEC)
        raw_frames.append(render_frame(3, last_r, [], f"GUARD {rem:.1f}s", AMBER, "键鼠防误触", "④ 普通模式 V 字最大化 (Win+↑) · 键鼠操作自动静默 10s", False, "", desk_g))

    # Shared 160-color palette for crisp colors & compact GIF
    montage = Image.new("RGB", (FINAL_W * 2, FINAL_H * 2))
    n = len(raw_frames)
    montage.paste(raw_frames[n // 8], (0, 0))
    montage.paste(raw_frames[n * 3 // 8], (FINAL_W, 0))
    montage.paste(raw_frames[n * 5 // 8], (0, FINAL_H))
    montage.paste(raw_frames[n - 2], (FINAL_W, FINAL_H))
    palette_img = montage.quantize(colors=160, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)

    frames = [im.quantize(palette=palette_img, dither=Image.Dither.NONE) for im in raw_frames]
    frames[0].save(
        OUT_GIF,
        save_all=True,
        append_images=frames[1:],
        duration=110,
        loop=0,
        optimize=True,
        disposal=1,
    )
    print(f"[OK] Saved {OUT_GIF} ({len(frames)} frames, {FINAL_W}x{FINAL_H}, {OUT_GIF.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
