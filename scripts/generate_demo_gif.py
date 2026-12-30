"""Generate a privacy-free synthetic demo GIF preview for gesture-desk.

Uses ONLY vector shapes, a synthetic 21-point hand skeleton, and generic
placeholder window names (Browser / Editor / Notes / Terminal). No webcam
frames, screenshots, personal paths, or real window titles are used.
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT_GIF = ROOT / "assets" / "demo.gif"

# Render at 2x then downsample for razor-sharp anti-aliased UI
SCALE = 2
W, H = 800 * SCALE, 440 * SCALE
FINAL_W, FINAL_H = 800, 440

# Color palette (matches status_dot.py & gesture_mvp.py)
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
RED = (235, 80, 60)
GRAY = (138, 146, 160)

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        [
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\segoeuib.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\segoeui.ttf",
        ]
    )
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size * SCALE)
    return ImageFont.load_default()


F_TITLE = load_font(13, bold=True)
F_HEAD = load_font(11, bold=True)
F_BODY = load_font(10, bold=False)
F_SMALL = load_font(9, bold=False)
F_BADGE = load_font(10, bold=True)


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_pose(p1: list[tuple[float, float]], p2: list[tuple[float, float]], t: float) -> list[tuple[float, float]]:
    return [(lerp(a[0], b[0], t), lerp(a[1], b[1], t)) for a, b in zip(p1, p2)]


def make_hand_pose(
    thumb: float = 1.0,
    index: float = 1.0,
    middle: float = 1.0,
    ring: float = 1.0,
    pinky: float = 1.0,
    spread: float = 1.0,
) -> list[tuple[float, float]]:
    """Normalized 21-point hand coordinates relative to palm center."""
    pts: list[tuple[float, float]] = [(0.0, 0.0)] * 21
    # Wrist
    pts[0] = (0.0, 0.36)
    # Knuckles (MCP)
    pts[5] = (-0.17 * spread, -0.02)
    pts[9] = (-0.05 * spread, -0.05)
    pts[13] = (0.07 * spread, -0.02)
    pts[17] = (0.18 * spread, 0.05)

    # Thumb
    pts[1] = (-0.13, 0.25)
    pts[2] = (-0.23, 0.14)
    t_ext = lerp(0.15, 1.0, thumb)
    pts[3] = (lerp(-0.18, -0.34 * spread, t_ext), lerp(0.05, 0.03, t_ext))
    pts[4] = (lerp(-0.08, -0.44 * spread, t_ext), lerp(0.00, -0.07, t_ext))

    def finger(mcp: int, pip: int, dip: int, tip: int, dx: float, up: float, slant: float = 0.0) -> None:
        mx, my = pts[mcp]
        # Curled folds downward slightly in front of palm; extended reaches straight up
        pts[pip] = (mx + dx * 0.35 + slant * 0.3, lerp(my - 0.08, my - 0.20, up))
        pts[dip] = (mx + dx * 0.65 + slant * 0.6, lerp(my + 0.02, my - 0.35, up))
        pts[tip] = (mx + dx + slant, lerp(my + 0.11, my - 0.48, up))

    finger(5, 6, 7, 8, -0.04 * spread, index, slant=-0.03 * spread * index)
    finger(9, 10, 11, 12, -0.01 * spread, middle)
    finger(13, 14, 15, 16, 0.03 * spread, ring)
    finger(17, 18, 19, 20, 0.08 * spread, pinky, slant=0.04 * spread * pinky)
    return pts


POSE_OPEN = make_hand_pose(1.0, 1.0, 1.0, 1.0, 1.0, spread=1.08)
POSE_PEACE = make_hand_pose(0.05, 1.0, 1.0, 0.05, 0.05, spread=1.0)
POSE_INDEX = make_hand_pose(0.25, 1.0, 0.15, 0.10, 0.10, spread=0.95)
POSE_RELAX = make_hand_pose(0.35, 0.35, 0.35, 0.35, 0.35, spread=0.95)


def draw_rounded(draw: ImageDraw.ImageDraw, box, r, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, radius=r * SCALE, fill=fill, outline=outline, width=max(1, width * SCALE))


def draw_hand(
    draw: ImageDraw.ImageDraw,
    pose: list[tuple[float, float]],
    cx: float,
    cy: float,
    hand_px: float,
    edge_color: tuple[int, int, int],
    dim: bool = False,
    highlight_index: bool = False,
    trail: list[tuple[float, float]] | None = None,
) -> tuple[float, float]:
    """Draw a synthetic 21-point hand skeleton and return index-tip pixel coordinates."""
    if trail:
        n = len(trail)
        for i, (tx, ty) in enumerate(trail):
            frac = (i + 1) / max(1, n)
            rad = int((2 + 4 * frac) * SCALE)
            col = tuple(int(c * (0.25 + 0.55 * frac)) for c in edge_color)
            draw.ellipse((tx - rad, ty - rad, tx + rad, ty + rad), fill=col)

    pts = [(cx + x * hand_px, cy + y * hand_px) for (x, y) in pose]
    line_col = tuple(int(c * 0.45) for c in edge_color) if dim else edge_color
    dot_col = (130, 140, 155) if dim else (245, 248, 255)
    for a, b in HAND_CONNECTIONS:
        draw.line((pts[a], pts[b]), fill=line_col, width=max(2, int(2.6 * SCALE)))
    for i, (px, py) in enumerate(pts):
        r = int((3.2 if i in (0, 4, 8, 12, 16, 20) else 2.4) * SCALE)
        draw.ellipse((px - r, py - r, px + r, py + r), fill=dot_col)

    ix, iy = pts[8]
    if highlight_index and not dim:
        rr = 9 * SCALE
        draw.ellipse((ix - rr, iy - rr, ix + rr, iy + rr), outline=edge_color, width=2 * SCALE)
    return ix, iy


def draw_cursor_arrow(draw: ImageDraw.ImageDraw, x: float, y: float, accent=None, click_ring: float = 0.0):
    if click_ring > 0.0:
        rr = int((6 + 22 * click_ring) * SCALE)
        col = accent or BLUE
        alpha_col = tuple(int(lerp(col[i], PANEL_BG[i], click_ring * 0.75)) for i in range(3))
        draw.ellipse((x - rr, y - rr, x + rr, y + rr), outline=alpha_col, width=max(1, int(2.2 * SCALE)))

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


def draw_window_card(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    title: str,
    accent: tuple[int, int, int],
    highlighted: bool = False,
    content_kind: str = "editor",
):
    x1, y1, x2, y2 = box
    w_box = x2 - x1
    h_box = y2 - y1
    border = accent if highlighted else CARD_BORDER
    bw = 2 if highlighted else 1
    draw_rounded(draw, (x1, y1, x2, y2), 7, fill=CARD_BG, outline=border, width=bw)

    # Title bar
    bar_h = min(22 * SCALE, h_box * 0.22)
    draw.rounded_rectangle((x1 + 1, y1 + 1, x2 - 1, y1 + bar_h), radius=6 * SCALE, fill=(38, 45, 60))
    draw.rectangle((x1 + 1, y1 + bar_h * 0.55, x2 - 1, y1 + bar_h), fill=(38, 45, 60))

    # Traffic-like generic dots
    for i, c in enumerate(((96, 108, 128), (110, 122, 142), accent)):
        dx = x1 + (9 + i * 9) * SCALE
        dy = y1 + bar_h * 0.5
        r = 2.4 * SCALE
        draw.ellipse((dx - r, dy - r, dx + r, dy + r), fill=c)

    if w_box > 95 * SCALE:
        draw.text((x1 + 36 * SCALE, y1 + 3 * SCALE), title, font=F_SMALL, fill=TEXT_PRI if highlighted else TEXT_SEC)

    # Abstract fake content bars (100% generic)
    cy = y1 + bar_h + 10 * SCALE
    pad = 12 * SCALE
    inner_w = max(10 * SCALE, w_box - pad * 2)
    line_h = max(3 * SCALE, min(6 * SCALE, h_box * 0.055))
    gap = line_h + 6 * SCALE
    rows = int((y2 - cy - 10 * SCALE) // gap)
    if content_kind == "editor":
        widths = [0.62, 0.85, 0.48, 0.78, 0.90, 0.42, 0.70, 0.55]
        for i in range(max(0, min(rows, len(widths)))):
            col = accent if i in (0, 3) else (62, 73, 94)
            lw = inner_w * widths[i]
            draw.rounded_rectangle((x1 + pad, cy + i * gap, x1 + pad + lw, cy + i * gap + line_h), radius=2 * SCALE, fill=col)
    elif content_kind == "browser":
        # Address bar + block grid
        draw.rounded_rectangle((x1 + pad, cy, x2 - pad, cy + line_h + 4 * SCALE), radius=3 * SCALE, fill=(50, 58, 76))
        gy = cy + gap + 4 * SCALE
        gh = max(12 * SCALE, (y2 - gy - 12 * SCALE) * 0.55)
        if y2 - gy > 24 * SCALE:
            draw.rounded_rectangle((x1 + pad, gy, x1 + pad + inner_w * 0.46, gy + gh), radius=4 * SCALE, fill=(44, 54, 72))
            draw.rounded_rectangle((x1 + pad + inner_w * 0.52, gy, x2 - pad, gy + gh), radius=4 * SCALE, fill=(44, 54, 72))
    elif content_kind == "terminal":
        widths = [0.40, 0.68, 0.52, 0.75, 0.34, 0.60]
        for i in range(max(0, min(rows, len(widths)))):
            col = (70, 170, 110) if i % 2 == 0 else (76, 88, 108)
            draw.rounded_rectangle((x1 + pad, cy + i * gap, x1 + pad + inner_w * widths[i], cy + i * gap + line_h), radius=2 * SCALE, fill=col)
    else:  # notes
        widths = [0.55, 0.88, 0.82, 0.66, 0.90, 0.50]
        for i in range(max(0, min(rows, len(widths)))):
            col = (88, 99, 122) if i == 0 else (58, 68, 86)
            draw.rounded_rectangle((x1 + pad, cy + i * gap, x1 + pad + inner_w * widths[i], cy + i * gap + line_h), radius=2 * SCALE, fill=col)


def draw_status_pill(draw: ImageDraw.ImageDraw, rx: float, ry: float, color: tuple[int, int, int], text: str):
    bbox = draw.textbbox((0, 0), text, font=F_BADGE)
    tw = bbox[2] - bbox[0]
    pw = tw + 28 * SCALE
    ph = 24 * SCALE
    x1 = rx - pw
    y1 = ry
    draw_rounded(draw, (x1, y1, rx, y1 + ph), 12, fill=(18, 22, 30), outline=(52, 60, 76), width=1)
    r = 4.2 * SCALE
    cx = x1 + 12 * SCALE
    cy = y1 + ph * 0.5
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    draw.text((x1 + 21 * SCALE, y1 + 4 * SCALE), text, font=F_BADGE, fill=TEXT_PRI)


def draw_scene_frame(
    scene_idx: int,
    t: float,  # 0..1 within scene
) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    # Top header bar
    draw.text((22 * SCALE, 12 * SCALE), "gesture-desk", font=F_TITLE, fill=TEXT_PRI)
    draw.text((126 * SCALE, 14 * SCALE), "离线手势控窗 · 合成演示（不含真实画面或隐私信息）", font=F_BODY, fill=TEXT_SEC)
    tag_x = W - 22 * SCALE
    draw_status_pill(draw, tag_x, 10 * SCALE, GREEN if scene_idx < 3 else AMBER, "100% 离线模拟")

    # Left panel: simulated camera view
    cam_box = (20 * SCALE, 44 * SCALE, 316 * SCALE, 372 * SCALE)
    cx1, cy1, cx2, cy2 = cam_box
    cw, ch = cx2 - cx1, cy2 - cy1
    draw_rounded(draw, cam_box, 10, fill=PANEL_BG, outline=PANEL_BORDER, width=1)

    # Subtle grid inside simulated camera
    grid_step = 32 * SCALE
    for gx in range(int(cx1 + grid_step), int(cx2), grid_step):
        draw.line(((gx, cy1 + 2), (gx, cy2 - 2)), fill=(28, 33, 45), width=1)
    for gy in range(int(cy1 + grid_step), int(cy2), grid_step):
        draw.line(((cx1 + 2, gy), (cx2 - 2, gy)), fill=(28, 33, 45), width=1)

    # Masked zones (top 42% head-scratch, bottom 15% phone typing)
    y_top_end = cy1 + ch * 0.42
    y_bot_start = cy1 + ch * 0.85
    draw.rounded_rectangle((cx1 + 2, cy1 + 2, cx2 - 2, y_top_end), radius=9 * SCALE, fill=(28, 22, 26))
    draw.rectangle((cx1 + 2, y_top_end - 12 * SCALE, cx2 - 2, y_top_end), fill=(28, 22, 26))
    # Hatch lines on top masked zone
    step = 18 * SCALE
    for hx in range(int(cx1 - ch), int(cx2), step):
        xa = max(cx1 + 2, hx)
        ya = y_top_end if hx >= cx1 + 2 else y_top_end - (cx1 + 2 - hx)
        xb = min(cx2 - 2, hx + (y_top_end - cy1))
        yb = cy1 + 2 if hx + (y_top_end - cy1) <= cx2 - 2 else y_top_end - (xb - hx)
        if xa < xb:
            draw.line(((xa, ya), (xb, yb)), fill=(44, 34, 38), width=1 * SCALE)

    draw.rounded_rectangle((cx1 + 2, y_bot_start, cx2 - 2, cy2 - 2), radius=9 * SCALE, fill=(24, 24, 30))
    draw.rectangle((cx1 + 2, y_bot_start, cx2 - 2, y_bot_start + 12 * SCALE), fill=(24, 24, 30))

    # Active ROI box
    roi_x1, roi_y1 = cx1 + cw * 0.08, y_top_end
    roi_x2, roi_y2 = cx1 + cw * 0.95, y_bot_start
    roi_col = AMBER if scene_idx == 3 else (70, 175, 110)
    draw.rectangle((roi_x1, roi_y1, roi_x2, roi_y2), outline=roi_col, width=max(1, int(1.3 * SCALE)))
    draw.text((cx1 + 14 * SCALE, cy1 + 12 * SCALE), "TOP MASKED (0–42%) · 挠头 / 面部屏蔽", font=F_SMALL, fill=(148, 112, 118))
    draw.text((roi_x1 + 6 * SCALE, roi_y1 + 5 * SCALE), "ACTIVE ZONE", font=F_SMALL, fill=roi_col)
    draw.text((cx1 + 14 * SCALE, y_bot_start + 12 * SCALE), "BOTTOM MASKED (85–100%) · 手机打字屏蔽", font=F_SMALL, fill=TEXT_DIM)

    # Right panel: simulated desktop
    desk_box = (332 * SCALE, 44 * SCALE, 780 * SCALE, 372 * SCALE)
    dx1, dy1, dx2, dy2 = desk_box
    dw, dh = dx2 - dx1, dy2 - dy1
    draw_rounded(draw, desk_box, 10, fill=(17, 21, 29), outline=PANEL_BORDER, width=1)
    # Simulated desktop taskbar
    tb_h = 26 * SCALE
    draw.rounded_rectangle((dx1 + 2, dy2 - tb_h, dx2 - 2, dy2 - 2), radius=8 * SCALE, fill=(24, 29, 40))
    draw.rectangle((dx1 + 2, dy2 - tb_h, dx2 - 2, dy2 - tb_h * 0.5), fill=(24, 29, 40))
    for i, c in enumerate((BLUE, GREEN, GRAY, AMBER)):
        bx = dx1 + dw * 0.5 + (i - 1.5) * 26 * SCALE
        by = dy2 - tb_h * 0.5
        draw_rounded(draw, (bx - 8 * SCALE, by - 7 * SCALE, bx + 8 * SCALE, by + 7 * SCALE), 3, fill=c if i < 2 else (58, 66, 82))

    usable_h = dh - tb_h - 14 * SCALE
    pad = 16 * SCALE

    # Scene-specific animation
    hold_prog = 0.0
    pill_color, pill_text = GREEN, "监听"
    caption = ""
    cam_hud = "ACTIVE"

    if scene_idx == 0:
        # Scene 1: Open palm -> Win+Tab Task View
        cam_hud = "ACTIVE" if t < 0.55 else "TASK VIEW"
        pill_color, pill_text = (GREEN, "监听") if t < 0.55 else (BLUE, "任务视图")
        caption = "① 张开手掌静止  →  打开原生任务视图 (Win+Tab)"

        hx = cx1 + cw * 0.62
        hy = cy1 + ch * 0.65
        pose = lerp_pose(POSE_RELAX, POSE_OPEN, ease_out_cubic(min(1.0, t / 0.25)))
        if t < 0.55:
            hold_prog = max(0.0, min(1.0, (t - 0.12) / 0.40))
        draw_hand(draw, pose, hx, hy, ch * 0.28, GREEN if t < 0.55 else BLUE)

        # Desktop transitions from single window to 4-card Task View
        tv_t = ease_out_cubic(max(0.0, (t - 0.52) / 0.28))
        if tv_t <= 0.01:
            draw_window_card(draw, (dx1 + pad, dy1 + 42 * SCALE, dx2 - pad, dy2 - tb_h - 14 * SCALE), "Browser", BLUE, content_kind="browser")
        else:
            # 4 cards fanning out into 2x2 grid
            targets = [
                (dx1 + pad, dy1 + 42 * SCALE, dx1 + dw * 0.48, dy1 + 42 * SCALE + usable_h * 0.42),
                (dx1 + dw * 0.52, dy1 + 42 * SCALE, dx2 - pad, dy1 + 42 * SCALE + usable_h * 0.42),
                (dx1 + pad, dy1 + 52 * SCALE + usable_h * 0.44, dx1 + dw * 0.48, dy2 - tb_h - 14 * SCALE),
                (dx1 + dw * 0.52, dy1 + 52 * SCALE + usable_h * 0.44, dx2 - pad, dy2 - tb_h - 14 * SCALE),
            ]
            meta = [("Browser", BLUE, "browser"), ("Editor", GREEN, "editor"), ("Notes", AMBER, "notes"), ("Terminal", GRAY, "terminal")]
            for i, ((tx1, ty1, tx2, ty2), (title, col, kind)) in enumerate(zip(targets, meta)):
                sx1, sy1, sx2, sy2 = (dx1 + pad, dy1 + 42 * SCALE, dx2 - pad, dy2 - tb_h - 14 * SCALE)
                bx = (lerp(sx1, tx1, tv_t), lerp(sy1, ty1, tv_t), lerp(sx2, tx2, tv_t), lerp(sy2, ty2, tv_t))
                draw_window_card(draw, bx, title, col, highlighted=(i == 1 and tv_t > 0.9), content_kind=kind)

    elif scene_idx == 1:
        # Scene 2: Low-effort wrist cursor in small box -> Peace click selects Editor
        cam_hud = "TASK VIEW"
        pill_color, pill_text = BLUE, "任务视图"
        caption = "② 食指小幅移动光标（1-Euro 滤波）  →  V 字 / 捏合冻结点击"

        # Draw cyan cursor box inside active zone (label tucked cleanly at top-left)
        cb = (cx1 + cw * 0.44, cy1 + ch * 0.50, cx1 + cw * 0.80, cy1 + ch * 0.78)
        draw.rectangle(cb, outline=BLUE, width=2 * SCALE)
        draw.text((cb[0] + 6 * SCALE, cb[1] - 15 * SCALE), "CURSOR BOX", font=F_SMALL, fill=BLUE)

        # Smooth glide toward Editor card strictly inside cursor box, then freeze on Peace click
        move_t = ease_in_out(min(1.0, t / 0.52))
        hx = lerp(cx1 + cw * 0.54, cx1 + cw * 0.68, move_t)
        hy = lerp(cy1 + ch * 0.74, cy1 + ch * 0.69, move_t)
        pose_t = ease_in_out(max(0.0, min(1.0, (t - 0.54) / 0.16)))
        pose = lerp_pose(POSE_INDEX, POSE_PEACE, pose_t)
        draw_hand(draw, pose, hx, hy, ch * 0.21, GREEN if pose_t > 0.5 else BLUE, highlight_index=(pose_t < 0.5))

        if 0.52 <= t < 0.78:
            hold_prog = max(0.0, min(1.0, (t - 0.52) / 0.24))

        clicked = t >= 0.78
        if not clicked:
            targets = [
                (dx1 + pad, dy1 + 42 * SCALE, dx1 + dw * 0.48, dy1 + 42 * SCALE + usable_h * 0.42),
                (dx1 + dw * 0.52, dy1 + 42 * SCALE, dx2 - pad, dy1 + 42 * SCALE + usable_h * 0.42),
                (dx1 + pad, dy1 + 52 * SCALE + usable_h * 0.44, dx1 + dw * 0.48, dy2 - tb_h - 14 * SCALE),
                (dx1 + dw * 0.52, dy1 + 52 * SCALE + usable_h * 0.44, dx2 - pad, dy2 - tb_h - 14 * SCALE),
            ]
            meta = [("Browser", BLUE, "browser"), ("Editor", GREEN, "editor"), ("Notes", AMBER, "notes"), ("Terminal", GRAY, "terminal")]
            for i, (box, (title, col, kind)) in enumerate(zip(targets, meta)):
                draw_window_card(draw, box, title, col, highlighted=(i == 1 and move_t > 0.75), content_kind=kind)
            mx = lerp(dx1 + dw * 0.28, dx1 + dw * 0.73, move_t)
            my = lerp(dy1 + 170 * SCALE, dy1 + 108 * SCALE, move_t)
            ring = (t - 0.68) / 0.14 if t >= 0.68 else 0.0
            draw_cursor_arrow(draw, mx, my, accent=GREEN, click_ring=max(0.0, min(1.0, ring)))
        else:
            pop = ease_out_cubic(min(1.0, (t - 0.78) / 0.18))
            sx1, sy1, sx2, sy2 = (dx1 + dw * 0.52, dy1 + 42 * SCALE, dx2 - pad, dy1 + 42 * SCALE + usable_h * 0.42)
            bx = (lerp(sx1, dx1 + pad, pop), lerp(sy1, dy1 + 42 * SCALE, pop), lerp(sx2, dx2 - pad, pop), lerp(sy2, dy2 - tb_h - 14 * SCALE, pop))
            draw_window_card(draw, bx, "Editor", GREEN, highlighted=True, content_kind="editor")

    elif scene_idx == 2:
        # Scene 3: Palm swipe left -> Snap Left + Snap Assist right preview
        cam_hud = "ACTIVE" if t < 0.42 else "SNAP ASSIST"
        pill_color, pill_text = (GREEN, "监听") if t < 0.42 else (BLUE, "分屏选窗")
        caption = "③ 掌心向左轻甩  →  左半屏分屏 (Win+←) + 右侧 Snap Assist 预览"

        sw_t = ease_in_out(min(1.0, max(0.0, (t - 0.10) / 0.30)))
        hx = lerp(cx1 + cw * 0.78, cx1 + cw * 0.36, sw_t)
        hy = cy1 + ch * 0.64
        trail = None
        if 0.12 <= t <= 0.48:
            trail = [(lerp(cx1 + cw * 0.78, cx1 + cw * 0.36, max(0.0, sw_t - k * 0.09)), hy) for k in range(1, 5)]
        draw_hand(draw, POSE_OPEN, hx, hy, ch * 0.27, BLUE, trail=trail)

        # Window snaps left, Snap Assist tiles appear right
        snap_t = ease_out_cubic(max(0.0, (t - 0.38) / 0.28))
        right_edge = lerp(dx2 - pad, dx1 + dw * 0.49, snap_t)
        draw_window_card(draw, (dx1 + pad, dy1 + 42 * SCALE, right_edge, dy2 - tb_h - 14 * SCALE), "Editor", GREEN, highlighted=True, content_kind="editor")

        if snap_t > 0.25:
            sa_t = ease_out_cubic((snap_t - 0.25) / 0.75)
            rx1 = dx1 + dw * 0.515
            rx2 = dx2 - pad
            mid_y = dy1 + 42 * SCALE + usable_h * 0.48
            # Subtle dashed-feel container
            draw_rounded(draw, (rx1, dy1 + 42 * SCALE, rx2, dy2 - tb_h - 14 * SCALE), 8, fill=(22, 27, 37), outline=BLUE, width=1)
            if sa_t > 0.2:
                draw_window_card(draw, (rx1 + 10 * SCALE, dy1 + 52 * SCALE, rx2 - 10 * SCALE, mid_y - 6 * SCALE), "Browser", BLUE, highlighted=(t > 0.72), content_kind="browser")
                draw_window_card(draw, (rx1 + 10 * SCALE, mid_y + 6 * SCALE, rx2 - 10 * SCALE, dy2 - tb_h - 24 * SCALE), "Terminal", GRAY, content_kind="terminal")
            if t > 0.56:
                mt = ease_in_out(min(1.0, (t - 0.56) / 0.28))
                draw_cursor_arrow(draw, lerp(dx1 + dw * 0.60, rx1 + (rx2 - rx1) * 0.52, mt), lerp(dy1 + 185 * SCALE, dy1 + 110 * SCALE, mt))

    else:
        # Scene 4: 10s Mouse/Keyboard Guard + Head-scratch top masking
        cam_hud = "GUARD 10.0s"
        pill_color, pill_text = AMBER, "键鼠防误触"
        caption = "④ 使用鼠标 / 键盘自动静默 10s · 挠头进入顶部屏蔽区不误触"

        # Hand rises into top masked zone -> dimmed amber/gray, zero trigger
        up_t = ease_in_out(min(1.0, t / 0.45))
        hx = cx1 + cw * 0.64
        hy = lerp(cy1 + ch * 0.64, cy1 + ch * 0.26, up_t)
        draw_hand(draw, POSE_OPEN, hx, hy, ch * 0.21, AMBER, dim=True)

        # Countdown badge on camera HUD
        rem = max(0.0, 10.0 - t * 3.0)
        cam_hud = f"GUARD {rem:.1f}s"

        # Quiet desktop + subtle amber banner
        draw_window_card(draw, (dx1 + pad, dy1 + 42 * SCALE, dx1 + dw * 0.49, dy2 - tb_h - 14 * SCALE), "Editor", GRAY, content_kind="editor")
        draw_window_card(draw, (dx1 + dw * 0.515, dy1 + 42 * SCALE, dx2 - pad, dy2 - tb_h - 14 * SCALE), "Browser", GRAY, content_kind="browser")

        bx1, by1, bx2, by2 = dx1 + dw * 0.19, dy1 + dh * 0.39, dx1 + dw * 0.81, dy1 + dh * 0.61
        draw_rounded(draw, (bx1, by1, bx2, by2), 10, fill=(32, 26, 18), outline=AMBER, width=2)
        draw.text((bx1 + 24 * SCALE, by1 + 16 * SCALE), f"检测到键鼠操作 · 暂停识别 {rem:.1f}s", font=F_HEAD, fill=AMBER)
        draw.text((bx1 + 24 * SCALE, by1 + 40 * SCALE), "后台跳过模型推理，停手后自动恢复", font=F_SMALL, fill=TEXT_SEC)

    # Camera HUD top badge & hold bar
    hud_col = AMBER if scene_idx == 3 else (BLUE if "VIEW" in cam_hud or "SNAP" in cam_hud else GREEN)
    draw_rounded(draw, (cx1 + 10 * SCALE, cy1 + 32 * SCALE, cx1 + 118 * SCALE, cy1 + 54 * SCALE), 6, fill=(14, 17, 24), outline=hud_col, width=1)
    draw.text((cx1 + 18 * SCALE, cy1 + 35 * SCALE), cam_hud, font=F_BADGE, fill=hud_col)

    if hold_prog > 0.0:
        bx1, bx2 = cx1 + 18 * SCALE, cx2 - 18 * SCALE
        by = cy2 - 12 * SCALE
        draw.rounded_rectangle((bx1, by, bx2, by + 5 * SCALE), radius=2 * SCALE, fill=(44, 52, 66))
        draw.rounded_rectangle((bx1, by, bx1 + (bx2 - bx1) * hold_prog, by + 5 * SCALE), radius=2 * SCALE, fill=hud_col)

    # Desktop top-right status dot pill (authentic mimic of status_dot.py)
    draw_status_pill(draw, dx2 - 12 * SCALE, dy1 + 10 * SCALE, pill_color, pill_text)

    # Bottom caption strip + scene dots
    cap_box = (20 * SCALE, 384 * SCALE, 780 * SCALE, 424 * SCALE)
    draw_rounded(draw, cap_box, 8, fill=PANEL_BG, outline=PANEL_BORDER, width=1)
    draw.text((34 * SCALE, 394 * SCALE), caption, font=F_HEAD, fill=TEXT_PRI)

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
    OUT_GIF.parent.mkdir(parents=True, exist_ok=True)
    raw_frames: list[Image.Image] = []
    frames_per_scene = 22  # 4 * 22 = 88 frames @ 110ms ≈ 9.7s loop

    for scene in range(4):
        for f in range(frames_per_scene):
            t = f / (frames_per_scene - 1)
            raw_frames.append(draw_scene_frame(scene, t))

    # Build one shared 160-color palette preserving vivid green/cyan/amber accents
    montage = Image.new("RGB", (FINAL_W * 2, FINAL_H * 2))
    montage.paste(raw_frames[12], (0, 0))
    montage.paste(raw_frames[22 + 12], (FINAL_W, 0))
    montage.paste(raw_frames[44 + 12], (0, FINAL_H))
    montage.paste(raw_frames[66 + 12], (FINAL_W, FINAL_H))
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
    size_kb = OUT_GIF.stat().st_size / 1024.0
    print(f"[OK] Saved {OUT_GIF} ({len(frames)} frames, {FINAL_W}x{FINAL_H}, {size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
