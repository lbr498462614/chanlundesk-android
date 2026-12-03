# -*- coding: utf-8 -*-
"""drawmodel.py —— K 线视图窗口与画线数据模型（纯 Python，无 Kivy 依赖）。

对齐 Windows 版 gui/chart.py 的视图/坐标/画线口径：
  - 视图用 start / visible 窗口，缩放锚点定位、平移钳制、双击复位；
  - 画线坐标用「K 线日期 + 价格」锚定，缩放/平移/重绘后自动跟随；
  - 8 种工具：select / trend / hline / vline / rect / text / arrow / eraser；
  - 线段用 Liang-Barsky 裁到可见索引区间；
  - 所有函数为纯函数，便于无 Kivy 环境下单元测试。

本模块不产出任何投资建议，仅供技术研究与参考。
"""
from __future__ import annotations

import math
import time

# ---- 与 Windows gui/annotations.py 完全一致的常量口径 ----
KINDS = ("trend", "hline", "vline", "rect", "text", "arrow")
KIND_LABEL = {
    "trend": "趋势线", "hline": "水平线", "vline": "垂直线",
    "rect": "矩形", "text": "文字", "arrow": "箭头",
}
DRAW_TOOLS = (
    ("select", "选择"), ("trend", "趋势线"), ("hline", "水平线"),
    ("vline", "垂直线"), ("rect", "矩形"), ("text", "文字"),
    ("arrow", "箭头"), ("eraser", "擦除"),
)
TOOL_KEYS = tuple(k for k, _ in DRAW_TOOLS)
DRAW_COLORS = (
    ("#E0A000", "金色"), ("#DF3F3A", "红色"), ("#2D66D4", "蓝色"),
    ("#7446CB", "紫色"), ("#0E9C61", "绿色"), ("#3A465C", "深灰"),
)
DEFAULT_COLOR = "#E0A000"

MIN_VISIBLE = 20
DEFAULT_VISIBLE = 200


def norm_tool(tool) -> str:
    return tool if tool in TOOL_KEYS else "select"


def norm_color(color) -> str:
    return color if any(color == c for c, _ in DRAW_COLORS) else DEFAULT_COLOR


def hex_rgba(color, alpha=1.0):
    """#RRGGBB -> (r,g,b,a) 0~1，供 Kivy Color 使用；非法色回落金色。"""
    s = color or DEFAULT_COLOR
    if isinstance(s, str) and s.startswith("#") and len(s) == 7:
        try:
            return (int(s[1:3], 16) / 255.0, int(s[3:5], 16) / 255.0,
                    int(s[5:7], 16) / 255.0, alpha)
        except ValueError:
            pass
    return (0.878, 0.627, 0.0, alpha)


def valid_annotation(a) -> bool:
    return (isinstance(a, dict) and a.get("kind") in KINDS
            and isinstance(a.get("d1"), str)
            and isinstance(a.get("p1"), (int, float)))


def new_annotation(kind, d1, p1, d2="", p2=0.0, text="",
                   color=DEFAULT_COLOR, width=2) -> dict:
    """新建标记：坐标为日期 + 价格（不是像素/索引）。"""
    return {
        "kind": kind, "d1": str(d1), "p1": float(p1),
        "d2": str(d2 or d1), "p2": float(p2 if p2 else p1),
        "text": str(text or "")[:80], "color": norm_color(color),
        "width": max(1, min(4, int(width or 2))),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def annotation_key(code: str, level: str) -> str:
    return "%s|%s|all" % (code or "", level or "day")


def annotation_rows(items: list) -> list:
    """给「我的标记」列表：(#, 类型, 起点, 终点, 内容, 颜色)。"""
    out = []
    for i, a in enumerate(items or [], 1):
        kind = a.get("kind", "")
        p1, p2 = a.get("p1", 0.0), a.get("p2", 0.0)
        d1, d2 = a.get("d1", ""), a.get("d2", "")
        if kind == "hline":
            pos = "价位 %.2f" % p1
        elif kind == "vline":
            pos = d1
        else:
            pos = "%s @ %.2f" % (d1, p1)
        end = ("%s @ %.2f" % (d2, p2)) if kind in ("trend", "rect", "arrow") else "—"
        out.append((i, KIND_LABEL.get(kind, kind), pos, end,
                    a.get("text", "") or "—", a.get("color", "")))
    return out


def sanitize_items(items) -> list:
    """载入时过滤脏数据，任何一条坏记录都不会让绘图崩溃。"""
    if not isinstance(items, list):
        return []
    return [a for a in items if valid_annotation(a)]


# ------------------------ 视图窗口数学 ------------------------ #
def clamp_start(start, visible, total):
    """把窗口起点钳制到 [0, total-visible]。"""
    start = int(start or 0)
    visible = int(visible or DEFAULT_VISIBLE)
    return max(0, min(max(0, total - visible), start))


def default_view(total):
    visible = min(DEFAULT_VISIBLE, total) if total else MIN_VISIBLE
    return clamp_start(max(0, total - visible), visible, total), visible


def zoom_view(start, visible, factor, ratio, total):
    """按锚点比例缩放窗口。ratio∈[0,1] 为锚点在窗口中的相对位置。

    对齐 Windows：anchor_idx = start + ratio*visible；
    new_start = clamp(anchor_idx - ratio*new_visible)。
    """
    total = int(total or 0)
    if total <= 0:
        return 0, MIN_VISIBLE
    old_v = int(visible or DEFAULT_VISIBLE)
    new_v = max(MIN_VISIBLE, min(total, int(round(old_v * factor))))
    if new_v == old_v:
        return clamp_start(start, old_v, total), old_v
    ratio = max(0.0, min(1.0, float(ratio or 0.5)))
    anchor_idx = start + ratio * old_v
    return clamp_start(anchor_idx - ratio * new_v, new_v, total), new_v


def pan_view(start, visible, delta_bars, total):
    return clamp_start(start + delta_bars, visible, total)


def date_index(bars) -> dict:
    return {b.date: i for i, b in enumerate(bars or [])}


def date_at(bars, i):
    if not bars:
        return ""
    j = max(0, min(len(bars) - 1, int(round(i or 0))))
    return bars[j].date


def data_at(px, py, start, visible, x0, x1, main_t, main_b, pmin, pmax):
    """像素 -> (浮点K线索引, 价格)，对齐 Windows _data_at。"""
    bw = (x1 - x0) / max(1, visible)
    i = start + (px - x0) / bw - 0.5
    p = pmax - (py - main_t) / max(1e-9, main_b - main_t) * (pmax - pmin)
    return i, p


def idx_at(px, start, visible, x0, x1, total):
    if px < x0 or px > x1 or total <= 0:
        return None
    bw = (x1 - x0) / max(1, visible)
    i = int(start + (px - x0) / bw)
    return max(0, min(total - 1, i))


def clip_segment(i0, v0, i1, v1, left, right):
    """Liang-Barsky：把线段裁到索引区间 [left, right]，与 Windows 同口径。"""
    di, dv = i1 - i0, v1 - v0
    t0, t1 = 0.0, 1.0
    for p, q in ((-di, i0 - left), (di, right - i0)):
        if abs(p) < 1e-12:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
    if t0 > t1:
        return None
    return (i0 + di * t0, v0 + dv * t0, i0 + di * t1, v0 + dv * t1)


def price_range(bars, mas, strokes, centers, signals, lo, hi,
                include_ma=True, include_struct=True):
    """可见区间价格范围（含均线/笔/中枢/信号），带 7% 留白。"""
    vals = []
    for i in range(max(0, lo), min(len(bars or []), hi)):
        b = bars[i]
        vals.extend((b.high, b.low))
    if include_ma:
        for key in ("ma5", "ma20", "ma60"):
            seq = (mas or {}).get(key) or []
            for i in range(max(0, lo), min(len(seq), hi)):
                v = seq[i]
                if isinstance(v, (int, float)) and math.isfinite(v) and v > 0:
                    vals.append(v)
    if include_struct:
        for p in strokes or []:
            for fx in (getattr(p, "start", None), getattr(p, "end", None)):
                if fx is not None and lo <= getattr(fx, "idx", -1) < hi:
                    vals.append(getattr(fx, "value", 0))
        for c in centers or []:
            if getattr(c, "end_idx", -1) >= lo and getattr(c, "start_idx", 10 ** 9) < hi:
                vals.extend((c.zd, c.zg))
        for s in signals or []:
            if lo <= getattr(s, "idx", -1) < hi:
                vals.append(s.price)
    vals = [v for v in vals if isinstance(v, (int, float)) and math.isfinite(v)]
    if not vals:
        return 0.0, 1.0
    pmin, pmax = min(vals), max(vals)
    pad = (pmax - pmin) * 0.07 or max(0.01, abs(pmax) * 0.01)
    return pmin - pad, pmax + pad


# ------------------------ 命中测试 ------------------------ #
def dist_to_segment(px, py, ax, ay, bx, by):
    """点到线段的最短距离（像素）。"""
    dx, dy = bx - ax, by - ay
    den = dx * dx + dy * dy
    if den < 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / den))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_in_rect(px, py, ax, ay, bx, by, tol=6.0):
    return (min(ax, bx) - tol <= px <= max(ax, bx) + tol
            and min(ay, by) - tol <= py <= max(ay, by) + tol)


def annotation_screen_points(a, bars, idxs, start, visible, x0, x1,
                             main_t, main_b, pmin, pmax, lo, hi):
    """把一条标记换算成屏幕两点 (ax,ay,bx,by)；不可见或被裁掉返回 None。

    idxs 为 {日期: 索引} 映射。hline 用整幅宽度，vline 用整幅高度。
    """
    kind = a.get("kind")
    p1, p2 = a.get("p1", 0.0), a.get("p2", 0.0)
    i1 = idxs.get(a.get("d1", ""))
    i2 = idxs.get(a.get("d2", ""))

    def X(i):
        return x0 + (i - start + 0.5) * (x1 - x0) / max(1, visible)

    def Y(p):
        return main_b - (p - pmin) / max(1e-9, pmax - pmin) * (main_b - main_t)

    if kind == "hline":
        y = Y(p1)
        if main_t - 2 <= y <= main_b + 2:
            return x0, y, x1, y
        return None
    if i1 is None:
        return None
    if kind == "vline":
        x = X(i1)
        if x0 - 2 <= x <= x1 + 2:
            return x, main_t, x, main_b
        return None
    if kind == "text":
        x, y = X(i1), Y(p1)
        if x0 - 2 <= x <= x1 + 2 and main_t - 2 <= y <= main_b + 2:
            return x, y, x, y
        return None
    if i2 is None:
        i2 = i1
    seg = clip_segment(i1, p1, i2, p2, lo - 0.5, hi - 0.5)
    if not seg:
        return None
    return X(seg[0]), Y(seg[1]), X(seg[2]), Y(seg[3])


def hit_test(px, py, items, bars, idxs, start, visible, x0, x1,
             main_t, main_b, pmin, pmax, lo, hi, tol=8.0):
    """命中测试：从后往前找。返回 (index, part)；part ∈ body/p1/p2，未命中返回 None。"""
    for idx in range(len(items) - 1, -1, -1):
        a = items[idx]
        pts = annotation_screen_points(a, bars, idxs, start, visible, x0, x1,
                                       main_t, main_b, pmin, pmax, lo, hi)
        if not pts:
            continue
        ax, ay, bx, by = pts
        kind = a.get("kind")
        if kind in ("trend", "rect", "arrow"):
            # 端点优先（便于拖动调整）
            if math.hypot(px - ax, py - ay) <= tol:
                return idx, "p1"
            if math.hypot(px - bx, py - by) <= tol:
                return idx, "p2"
        if kind in ("hline", "vline", "text", "trend", "arrow"):
            if dist_to_segment(px, py, ax, ay, bx, by) <= tol:
                return idx, "body"
        elif kind == "rect":
            if point_in_rect(px, py, ax, ay, bx, by, tol) and (
                    min(abs(px - ax), abs(px - bx), abs(py - ay), abs(py - by)) <= tol):
                return idx, "body"
    return None


def move_annotation(a, part, di, dp, bars, idxs):
    """拖动标记：body 整体平移；p1/p2 调整对应端点。di 为 K 线索引增量，dp 为价格增量。"""
    a = dict(a)
    kind = a.get("kind")
    if kind == "hline":
        a["p1"] = float(a.get("p1", 0)) + dp
        a["p2"] = float(a.get("p2", 0)) + dp
    elif kind == "vline":
        i1 = idxs.get(a.get("d1", ""))
        if i1 is not None:
            j = max(0, min(len(bars) - 1, int(round(i1 + di))))
            a["d1"] = bars[j].date
    elif kind == "text":
        i1 = idxs.get(a.get("d1", ""))
        if i1 is not None:
            j = max(0, min(len(bars) - 1, int(round(i1 + di))))
            a["d1"] = bars[j].date
        a["p1"] = float(a.get("p1", 0)) + dp
        a["p2"] = a["p1"]
    else:
        if part == "p1":
            i = idxs.get(a.get("d1", ""))
            if i is not None:
                j = max(0, min(len(bars) - 1, int(round(i + di))))
                a["d1"] = bars[j].date
            a["p1"] = float(a.get("p1", 0)) + dp
        elif part == "p2":
            i = idxs.get(a.get("d2", ""))
            if i is not None:
                j = max(0, min(len(bars) - 1, int(round(i + di))))
                a["d2"] = bars[j].date
            a["p2"] = float(a.get("p2", 0)) + dp
        else:
            i1 = idxs.get(a.get("d1", ""))
            i2 = idxs.get(a.get("d2", ""))
            if i1 is not None:
                j = max(0, min(len(bars) - 1, int(round(i1 + di))))
                a["d1"] = bars[j].date
            if i2 is not None:
                j = max(0, min(len(bars) - 1, int(round(i2 + di))))
                a["d2"] = bars[j].date
            a["p1"] = float(a.get("p1", 0)) + dp
            a["p2"] = float(a.get("p2", 0)) + dp
    return a
