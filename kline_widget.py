# -*- coding: utf-8 -*-
"""kline_widget.py —— Kivy Canvas 手绘 K 线图（对齐 Windows 版 chart.py 口径）。

- 视图窗口 start/visible：缩放（双指捏合 / 按钮）、平移（单指拖动）、双击复位、全览；
- 十字光标：单指移动跟随，右侧价格徽标 + 底部日期徽标（白字深底）；
- 价格/日期刻度、MA5/20/60、中枢、成交量副图；
- 画线工具 8 种（选择/趋势线/水平线/垂直线/矩形/文字/箭头/擦除），
  坐标用「日期 + 价格」锚定，缩放平移后自动跟随；支持选中、拖动调整、删除；
- 纯 Kivy 原生绘制，无浏览器、无第三方图表库，横竖屏自适应。

仅供技术研究与参考，不构成投资建议。
"""
from __future__ import annotations

import math
import os
import time

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.graphics import Color, Rectangle, Line
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

import drawmodel as dm

# A股配色（与 Windows gui/theme.py 对齐）
C_UP = (0.87, 0.25, 0.23, 1)       # #DF3F3A 涨/阳线
C_DOWN = (0.05, 0.61, 0.38, 1)     # #0E9C61 跌/阴线
C_BG = (1.0, 1.0, 1.0, 1)
C_GRID = (0.93, 0.95, 0.96, 1)
C_TEXT = (0.12, 0.14, 0.19, 1)
C_MUTED = (0.41, 0.45, 0.52, 1)
C_MA5 = (0.88, 0.64, 0.23, 1)
C_MA20 = (0.18, 0.40, 0.83, 1)
C_MA60 = (0.61, 0.35, 0.72, 1)
C_CENTER = (1.0, 0.96, 0.85, 0.75)
C_CENTER_LINE = (0.85, 0.64, 0.20, 0.9)
C_CROSS = (0.54, 0.58, 0.64, 1)
C_BADGE = (0.16, 0.20, 0.26, 0.92)  # 深底白字
C_STROKE = (0.72, 0.47, 0.09, 1)
C_SEG = (0.45, 0.27, 0.80, 1)
C_SIGNAL = (0.88, 0.25, 0.23, 1)

# 自绘文字开关：默认开启；若设备字体渲染崩溃，可通过 settings.json 里
# kline_text=0 关闭（只影响图内文字，K线/刻度/画线/交互全部保留）。
_CJK_TEXT_ENABLED = True


def set_text_enabled(enabled):
    global _CJK_TEXT_ENABLED
    _CJK_TEXT_ENABLED = bool(enabled)


class KLineCanvas(Widget):
    """绘图画布：视图/坐标/交互/渲染。KLineWidget 负责外层工具条。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.result = None
        self.bars = []
        self._idxs = {}
        self.level = "day"
        self.start, self.visible = 0, dm.DEFAULT_VISIBLE
        self._pmin, self._pmax = 0.0, 1.0
        self._vol_max = 1.0
        self._geom = None
        self.cross = None
        self.draw_tool = "select"
        self.draw_color = dm.DEFAULT_COLOR
        self.annotations = []
        self.selected = None          # (index, part)
        self._draw_start = None       # 画线起点像素
        self._draw_cur = None
        self._drag = None             # {x0, start, moved}
        self._edit = None             # {idx, part, anchor(i,p)} 标记拖动调整
        self._touches = {}            # uid -> (x, y)
        self._pinch = None
        self._last_tap = (0.0, 0.0, 0.0)  # time, x, y
        self._text_cache = {}
        self.on_annotations_change = None   # callback(list)
        self.on_hover = None                # callback(bar or None)
        self.on_status = None               # callback(str)
        self._hover_enabled = False         # 仅十字光标移动时上报，避免重绘冲掉画线提示
        self.bind(size=self._redraw, pos=self._redraw)

    # ------------------------ 对外接口 ------------------------ #
    def set_result(self, result, level="day", keep_view=False):
        self.result = result
        self.bars = list(result.bars) if result else []
        self._idxs = dm.date_index(self.bars)
        self.level = level or "day"
        if not keep_view or self.visible > len(self.bars):
            self.start, self.visible = dm.default_view(len(self.bars))
        self.cross = None
        self.selected = None
        self._draw_start = self._draw_cur = None
        self._recalc_range()
        self._redraw()

    def clear(self):
        self.result = None
        self.bars = []
        self._idxs = {}
        self.annotations = []
        self.selected = None
        self.cross = None
        self.start, self.visible = 0, dm.DEFAULT_VISIBLE
        self.canvas.clear()
        self.canvas.after.clear()

    def set_annotations(self, items):
        self.annotations = dm.sanitize_items(items)
        self.selected = None
        self._redraw()
        return list(self.annotations)

    def get_annotations(self):
        return [dict(a) for a in self.annotations]

    def set_draw_tool(self, tool):
        self.draw_tool = dm.norm_tool(tool)
        self._draw_start = self._draw_cur = None
        self.canvas.after.clear()
        self._redraw()
        return self.draw_tool

    def set_draw_color(self, color):
        self.draw_color = dm.norm_color(color)
        self._redraw()
        return self.draw_color

    def view(self):
        return {"start": self.start, "visible": self.visible,
                "total": len(self.bars), "end": min(len(self.bars), self.start + self.visible)}

    def zoom(self, factor, ratio=None):
        self.start, self.visible = dm.zoom_view(
            self.start, self.visible, factor,
            ratio if ratio is not None else 0.5, len(self.bars))
        self._recalc_range()
        self._redraw()
        return self.view()

    def pan(self, delta_bars):
        self.start = dm.pan_view(self.start, self.visible, delta_bars, len(self.bars))
        self._recalc_range()
        self._redraw()

    def reset_view(self):
        self.start, self.visible = dm.default_view(len(self.bars))
        self._recalc_range()
        self._redraw()

    def full_view(self):
        self.visible = len(self.bars) or dm.MIN_VISIBLE
        self.start = 0
        self._recalc_range()
        self._redraw()

    def add_annotation(self, a):
        if not dm.valid_annotation(a):
            return False
        self.annotations.append(dict(a))
        self._notify_annotations()
        self._redraw()
        return True

    def remove_annotation(self, index):
        if not (0 <= index < len(self.annotations)):
            return False
        self.annotations.pop(index)
        self.selected = None
        self._notify_annotations()
        self._redraw()
        return True

    def clear_annotations(self):
        n = len(self.annotations)
        self.annotations = []
        self.selected = None
        self._notify_annotations()
        self._redraw()
        return n

    def undo(self):
        return self.remove_annotation(len(self.annotations) - 1) if self.annotations else False

    def _notify_annotations(self):
        if self.on_annotations_change:
            try:
                self.on_annotations_change(list(self.annotations))
            except Exception:
                pass

    # ------------------------ 坐标与几何 ------------------------ #
    def _recalc_range(self):
        r = self.result
        if not r or not self.bars:
            self._pmin, self._pmax, self._vol_max = 0.0, 1.0, 1.0
            return
        lo = self.start
        hi = min(len(self.bars), self.start + self.visible)
        self._pmin, self._pmax = dm.price_range(
            self.bars, getattr(r, "mas", None), getattr(r, "strokes", None),
            getattr(r, "centers", None), getattr(r, "signals", None), lo, hi)
        self._vol_max = max((b.volume for b in self.bars[lo:hi]), default=1) or 1

    def _geometry(self):
        w, h = self.size
        x0, y0 = self.pos
        pad_l, pad_r = dp(48), dp(8)
        pad_t, pad_b = dp(16), dp(18)
        vol_h = max(dp(46), h * 0.18)
        gap = dp(8)
        main_top = y0 + h - pad_t
        main_bot = y0 + pad_b + vol_h + gap
        self._geom = {
            "x0": x0 + pad_l, "x1": x0 + w - pad_r,
            "main_t": main_bot, "main_b": main_top,   # Canvas y 向上：main_b 在上方
            "top": y0 + pad_t, "bot": y0 + h - pad_b,
            "vol_bot": y0 + pad_b, "vol_top": y0 + pad_b + vol_h,
            "w": w, "h": h,
        }
        return self._geom

    def _X(self, i):
        g = self._geom
        return g["x0"] + (i - self.start + 0.5) * (g["x1"] - g["x0"]) / max(1, self.visible)

    def _Y(self, p):
        g = self._geom
        return (g["main_t"] + (p - self._pmin) /
                max(1e-9, self._pmax - self._pmin) * (g["main_b"] - g["main_t"]))

    def _price_at(self, y):
        g = self._geom
        return (self._pmax - (y - g["main_t"]) /
                max(1e-9, g["main_b"] - g["main_t"]) * (self._pmax - self._pmin))

    def _data_at(self, px, py):
        g = self._geom
        return dm.data_at(px, py, self.start, self.visible,
                          g["x0"], g["x1"], g["main_t"], g["main_b"],
                          self._pmin, self._pmax)

    def _clamp_draw_point(self, x, y):
        g = self._geom
        return (max(g["x0"], min(g["x1"], x)),
                max(g["main_t"], min(g["main_b"], y)))

    def _text(self, text, size=None, bold=False, color=None):
        """把文字渲染为纹理（缓存），白字由调用方放深底徽标上。

        Android 上 CoreLabel 依赖 SDL2_ttf + 已注册字体，个别机型/字体组合
        在 refresh() 阶段会抛异常甚至崩溃。这里做双重保护：
          1) try/except 捕获 Python 层异常；
          2) 全局 KIVY_CJK_TEXT 开关可在字体渲染不稳时彻底关闭自绘文字，
             只保留 K 线/刻度/画线图形，保证应用不闪退（功能不回归）。
        """
        if not _CJK_TEXT_ENABLED:
            return None
        sz = int(size or sp(10))
        key = (str(text), sz, bool(bold), color)
        tex = self._text_cache.get(key)
        if tex is None:
            try:
                lbl = CoreLabel(text=str(text), font_size=sz, bold=bold)
                lbl.refresh()
                tex = lbl.texture
            except Exception:
                tex = None
            if len(self._text_cache) > 120:
                self._text_cache.clear()
            self._text_cache[key] = tex
        return tex

    def _draw_text(self, text, x, y, size=None, bold=False, color=None):
        tex = self._text(text, size, bold, color)
        if tex is None:
            return
        col = color or C_TEXT
        with self.canvas:
            Color(*col)
            Rectangle(texture=tex, pos=(x, y), size=tex.size)

    # ------------------------ 主绘制 ------------------------ #
    def _redraw(self, *args):
        # 兜底：任何绘图异常都不得冒泡到主线程，否则 Android 上直接闪退。
        # 单个子绘制失败时静默跳过该层，其余 K 线/交互仍可用。
        try:
            self.canvas.clear()
            w, h = self.size
            if w < 60 or h < 60:
                return
            g = self._geometry()
            with self.canvas:
                Color(*C_BG)
                Rectangle(pos=self.pos, size=self.size)
            r = self.result
            if not r or not self.bars:
                self._draw_text("输入证券代码，点「分析」拉取真实行情", g["x0"],
                                (g["main_t"] + g["main_b"]) / 2,
                                size=sp(13), color=C_MUTED)
                self._draw_overlay()
                return
            # 按各函数真实签名分组调用：单参数 g / 双参数 (g, r)。
            # 单层异常只跳过该层，不影响其余绘制。
            for fn in (self._draw_grid, self._draw_candles,
                       self._draw_volume, self._draw_annotations):
                try:
                    fn(g)
                except Exception:
                    pass
            for fn in (self._draw_centers, self._draw_mas, self._draw_structure):
                try:
                    fn(g, r)
                except Exception:
                    pass
            self._draw_overlay()
        except Exception:
            pass

    def _draw_grid(self, g):
        with self.canvas:
            Color(*C_GRID)
            for k in range(1, 4):
                gy = g["main_t"] + (g["main_b"] - g["main_t"]) * k / 4
                Line(points=[g["x0"], gy, g["x1"], gy], width=1)
            Line(points=[g["x0"], g["main_t"], g["x0"], g["main_b"]], width=1)
            Line(points=[g["x1"], g["main_t"], g["x1"], g["main_b"]], width=1)
        for k in range(5):
            p = self._pmin + (self._pmax - self._pmin) * k / 4
            gy = g["main_t"] + (g["main_b"] - g["main_t"]) * k / 4
            self._draw_text("%.2f" % p, g["x0"] - dp(46), gy - dp(5),
                            size=sp(9), color=C_MUTED)
        # 日期刻度（最多 5 个）
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        cnt = max(0, hi - lo)
        ticks = sorted(set(int(lo + cnt * k / 4) for k in range(5))) if cnt else []
        for i in ticks:
            if 0 <= i < len(self.bars):
                self._draw_text(self.bars[i].date[5:], self._X(i) - dp(18), g["vol_bot"] - dp(14),
                                size=sp(9), color=C_MUTED)

    def _draw_centers(self, g, r):
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        try:
            for c in getattr(r, "centers", []) or []:
                si, ei = getattr(c, "start_idx", None), getattr(c, "end_idx", None)
                if si is None or ei is None:
                    continue
                if ei < lo or si >= hi:
                    continue
                x1 = self._X(max(si, lo))
                x2 = self._X(min(ei, hi - 1)) + (g["x1"] - g["x0"]) / max(1, self.visible) * 0.8
                y1, y2 = self._Y(c.zd), self._Y(c.zg)
                with self.canvas:
                    Color(*C_CENTER)
                    Rectangle(pos=(x1, min(y1, y2)), size=(max(1, x2 - x1), abs(y2 - y1)))
                    Color(*C_CENTER_LINE)
                    Line(rectangle=(x1, min(y1, y2), max(1, x2 - x1), abs(y2 - y1)), width=1)
        except Exception:
            pass

    def _draw_candles(self, g):
        lo = self.start
        hi = min(len(self.bars), self.start + self.visible)
        step = (g["x1"] - g["x0"]) / max(1, self.visible)
        bw = max(1.0, step * 0.62)
        for i in range(lo, hi):
            b = self.bars[i]
            cx = self._X(i)
            up = b.close >= b.open
            col = C_UP if up else C_DOWN
            yo, yc = self._Y(b.open), self._Y(b.close)
            yh, yl = self._Y(b.high), self._Y(b.low)
            with self.canvas:
                Color(*col)
                Line(points=[cx, yl, cx, yh], width=1.2)
                body_h = max(1.2, abs(yc - yo))
                Rectangle(pos=(cx - bw / 2, min(yo, yc)), size=(bw, body_h))

    def _draw_mas(self, g, r):
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        for key, col in (("ma5", C_MA5), ("ma20", C_MA20), ("ma60", C_MA60)):
            try:
                vals = (getattr(r, "mas", None) or {}).get(key) or []
                pts = []
                for i in range(lo, hi):
                    if i < len(vals) and isinstance(vals[i], (int, float)):
                        pts.extend((self._X(i), self._Y(vals[i])))
                if len(pts) >= 4:
                    with self.canvas:
                        Color(*col)
                        Line(points=pts, width=1.6)
            except Exception:
                pass

    def _draw_structure(self, g, r):
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        try:
            pts = []
            for p in getattr(r, "strokes", []) or []:
                a, b = p.start, p.end
                if getattr(a, "idx", -1) >= hi or getattr(b, "idx", -1) < lo:
                    continue
                pts.extend((self._X(a.idx), self._Y(a.value),
                            self._X(b.idx), self._Y(b.value)))
            if len(pts) >= 4:
                with self.canvas:
                    Color(*C_STROKE)
                    Line(points=pts, width=1.8)
        except Exception:
            pass
        try:
            for s in getattr(r, "signals", []) or []:
                i = getattr(s, "idx", -1)
                if not (lo <= i < hi):
                    continue
                x, y = self._X(i), self._Y(s.price)
                with self.canvas:
                    Color(*C_SIGNAL)
                    Line(circle=(x, y, dp(6)), width=2)
        except Exception:
            pass

    def _draw_volume(self, g):
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        step = (g["x1"] - g["x0"]) / max(1, self.visible)
        bw = max(1.0, step * 0.62)
        with self.canvas:
            Color(*C_GRID)
            Line(points=[g["x0"], g["vol_bot"], g["x1"], g["vol_bot"]], width=1)
        for i in range(lo, hi):
            b = self.bars[i]
            vh = (b.volume / self._vol_max) * (g["vol_top"] - g["vol_bot"] - dp(2)) if self._vol_max else 0
            with self.canvas:
                Color(*(C_UP if b.close >= b.open else C_DOWN))
                Rectangle(pos=(self._X(i) - bw / 2, g["vol_bot"]), size=(bw, max(1, vh)))

    def _draw_annotations(self, g):
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        pts_cache = []
        for idx, a in enumerate(self.annotations):
            pts = dm.annotation_screen_points(
                a, self.bars, self._idxs, self.start, self.visible,
                g["x0"], g["x1"], g["main_t"], g["main_b"],
                self._pmin, self._pmax, lo, hi)
            if not pts:
                continue
            pts_cache.append((idx, a, pts))
            ax, ay, bx, by = pts
            col = dm.hex_rgba(a.get("color"), 0.95)
            wid = max(1.4, float(a.get("width", 2)) * 0.7)
            kind = a.get("kind")
            text_to_draw = None
            with self.canvas:
                Color(*col)
                if kind in ("hline", "vline"):
                    Line(points=[ax, ay, bx, by], width=wid, dash_length=dp(6), dashed=True)
                elif kind == "rect":
                    Line(rectangle=(min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)),
                         width=wid, dash_length=dp(5), dashed=True)
                elif kind == "text":
                    txt = a.get("text") or "标记"
                    tw = max(dp(40), min(dp(240), len(txt) * sp(9) + dp(14)))
                    Color(*col[:3] + (0.92,))
                    Rectangle(pos=(ax, ay - dp(11)), size=(tw, dp(22)))
                    text_to_draw = (txt[:80], ax + dp(4), ay - dp(6))
                else:  # trend / arrow
                    Line(points=[ax, ay, bx, by], width=wid + 0.5)
                    if kind == "arrow":
                        ang = math.atan2(by - ay, bx - ax)
                        L = dp(11)
                        for d in (2.6, -2.6):
                            Line(points=[bx, by,
                                         bx - L * math.cos(ang + d),
                                         by - L * math.sin(ang + d)], width=wid + 0.5)
                if kind in ("trend", "rect", "arrow"):
                    Line(circle=(ax, ay, dp(3.5)), width=1.4)
                    Line(circle=(bx, by, dp(3.5)), width=1.4)
            # 文字单独绘制，避免嵌套 with 污染 Color 状态；白字落在饱和底色上
            if text_to_draw:
                self._draw_text(text_to_draw[0], text_to_draw[1], text_to_draw[2],
                                size=sp(10), bold=True, color=(1, 1, 1, 1))
        self._pts_cache = pts_cache
        # 选中态：控制点高亮
        if self.selected and 0 <= self.selected[0] < len(self.annotations):
            for idx, a, pts in pts_cache:
                if idx == self.selected[0]:
                    ax, ay, bx, by = pts
                    with self.canvas:
                        Color(*dm.hex_rgba(a.get("color")))
                        for px, py in ((ax, ay), (bx, by)):
                            Line(circle=(px, py, dp(6)), width=2)
                    break

    def _draw_overlay(self, *args):
        """十字光标 + 画线预览，单独画在 canvas.after，移动时不重绘主图。"""
        self.canvas.after.clear()
        g = getattr(self, "_geom", None)
        if not g or not self.bars:
            return
        # 十字光标
        if self.cross and self.draw_tool == "select":
            x, y = self.cross
            if g["x0"] <= x <= g["x1"] and g["main_t"] <= y <= g["main_b"]:
                lo, hi = self.start, min(len(self.bars), self.start + self.visible)
                i = dm.idx_at(x, self.start, self.visible, g["x0"], g["x1"], len(self.bars))
                if i is not None:
                    cx = self._X(i)
                    price = self._price_at(y)
                    with self.canvas.after:
                        Color(*C_CROSS)
                        Line(points=[cx, g["main_t"], cx, g["main_b"]],
                             width=1, dash_length=dp(4), dashed=True)
                        Line(points=[g["x0"], y, g["x1"], y],
                             width=1, dash_length=dp(4), dashed=True)
                    # 价格徽标（深底白字）
                    with self.canvas.after:
                        Color(*C_BADGE)
                        Rectangle(pos=(g["x1"] + dp(2), y - dp(9)),
                                  size=(dp(44), dp(18)))
                    self._draw_overlay_text("%.2f" % price, g["x1"] + dp(4), y - dp(6), (1, 1, 1, 1))
                    # 日期徽标
                    d = self.bars[i].date
                    bw = dp(52)
                    with self.canvas.after:
                        Color(*C_BADGE)
                        Rectangle(pos=(max(g["x0"], min(cx - bw / 2, g["x1"] - bw)),
                                       g["main_t"] - dp(18)), size=(bw, dp(17)))
                    self._draw_overlay_text(d[5:], max(g["x0"], min(cx - bw / 2, g["x1"] - bw)) + dp(3),
                                            g["main_t"] - dp(15), (1, 1, 1, 1))
                    if self.on_hover and self._hover_enabled:
                        try:
                            self.on_hover(self.bars[i])
                        except Exception:
                            pass
        # 画线预览
        if self.draw_tool != "select" and self._draw_start and self._draw_cur:
            ax, ay = self._clamp_draw_point(*self._draw_start)
            bx, by = self._clamp_draw_point(*self._draw_cur)
            col = dm.hex_rgba(self.draw_color, 0.9)
            with self.canvas.after:
                Color(*col)
                tool = self.draw_tool
                if tool == "hline":
                    Line(points=[g["x0"], ay, g["x1"], ay], width=1.6,
                         dash_length=dp(5), dashed=True)
                elif tool == "vline":
                    Line(points=[ax, g["main_t"], ax, g["main_b"]], width=1.6,
                         dash_length=dp(5), dashed=True)
                elif tool == "rect":
                    Line(rectangle=(min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)),
                         width=1.6, dash_length=dp(5), dashed=True)
                elif tool == "text":
                    Line(rectangle=(ax, ay - dp(10), dp(90), dp(20)), width=1.6,
                         dash_length=dp(4), dashed=True)
                else:
                    Line(points=[ax, ay, bx, by], width=1.8,
                         dash_length=dp(5), dashed=True)

    def _draw_overlay_text(self, text, x, y, color):
        tex = self._text(text, size=sp(9), color=color)
        if tex is not None:
            with self.canvas.after:
                Color(*color)
                Rectangle(texture=tex, pos=(x, y), size=tex.size)

    # ------------------------ 触摸交互 ------------------------ #
    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)
        if not self.bars:
            return True
        self._geom = self._geometry()
        self._touches[touch.uid] = touch.pos
        if len(self._touches) == 2:
            pts = list(self._touches.values())
            dist = math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1])
            midx = (pts[0][0] + pts[1][0]) / 2
            ratio = max(0.0, min(1.0, (midx - self._geom["x0"]) /
                                 max(1.0, self._geom["x1"] - self._geom["x0"])))
            self._pinch = {"dist": dist, "start": self.start, "visible": self.visible,
                           "ratio": ratio, "midx": midx}
            self._drag = None
            self._draw_start = None
            return True
        if self.draw_tool != "select":
            x, y = self._clamp_draw_point(*touch.pos)
            self._draw_start = (x, y)
            self._draw_cur = (x, y)
            self.cross = None
            self._draw_overlay()
            return True
        # select：先判断是否点到已选中的标记端点/本体，进入编辑拖动
        g = self._geom
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        hit = dm.hit_test(touch.pos[0], touch.pos[1], self.annotations, self.bars,
                          self._idxs, self.start, self.visible, g["x0"], g["x1"],
                          g["main_t"], g["main_b"], self._pmin, self._pmax, lo, hi, dp(12))
        if hit and self.selected and hit[0] == self.selected[0]:
            i, p = self._data_at(*self._clamp_draw_point(*touch.pos))
            self._edit = {"idx": hit[0], "part": hit[1], "anchor": (i, p), "moved": False}
            self._hover_enabled = False
            return True
        # 否则记录视图拖动，双击检测
        self._drag = {"x": touch.pos[0], "y": touch.pos[1],
                      "start": self.start, "moved": False}
        now = time.time()
        lt, lx, ly = self._last_tap
        if now - lt < 0.35 and math.hypot(touch.pos[0] - lx, touch.pos[1] - ly) < dp(20):
            self.reset_view()
            self._drag = None
            self._last_tap = (0.0, 0.0, 0.0)
            if self.on_status:
                self.on_status("已复位视图（最近 %d 根）" % self.visible)
            return True
        self._last_tap = (now, touch.pos[0], touch.pos[1])
        self.cross = touch.pos
        self._hover_enabled = True
        self._draw_overlay()
        return True

    def on_touch_move(self, touch):
        if touch.uid not in self._touches:
            return super().on_touch_move(touch)
        self._touches[touch.uid] = touch.pos
        if len(self._touches) >= 2 and self._pinch:
            pts = list(self._touches.values())[:2]
            dist = math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1])
            p = self._pinch
            if dist > 1 and p["dist"] > 1:
                factor = p["dist"] / dist  # 手指张开->visible 变小->放大
                self.start, self.visible = dm.zoom_view(
                    p["start"], p["visible"], factor, p["ratio"], len(self.bars))
                self._recalc_range()
                self._redraw()
            return True
        if self.draw_tool != "select" and self._draw_start:
            self._draw_cur = self._clamp_draw_point(*touch.pos)
            self._draw_overlay()
            return True
        if self._edit:
            i, p = self._data_at(*self._clamp_draw_point(*touch.pos))
            ai, ap = self._edit["anchor"]
            e = self._edit
            idx = e["idx"]
            if 0 <= idx < len(self.annotations):
                updated = dm.move_annotation(self.annotations[idx], e["part"],
                                             i - ai, p - ap, self.bars, self._idxs)
                if dm.valid_annotation(updated):
                    self.annotations[idx] = updated
                    e["anchor"] = (i, p)
                    e["moved"] = True
                    self._recalc_range()
                    self._redraw()
            return True
        if self._drag:
            g = self._geom
            dx = touch.pos[0] - self._drag["x"]
            if abs(dx) > dp(4):
                self._drag["moved"] = True
            step = (g["x1"] - g["x0"]) / max(1, self.visible)
            self.start = dm.clamp_start(self._drag["start"] - dx / step,
                                        self.visible, len(self.bars))
            self.cross = touch.pos
            self._recalc_range()
            self._redraw()
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        self._touches.pop(touch.uid, None)
        if not self._touches:
            self._hover_enabled = False
            if self.draw_tool == "select":
                self.cross = None
                self._draw_overlay()
        if len(self._touches) < 2:
            self._pinch = None
        if self.draw_tool != "select" and self._draw_start:
            x, y = self._clamp_draw_point(*touch.pos)
            self._commit_draw(x, y)
            self._draw_start = self._draw_cur = None
            self._draw_overlay()
            return True
        if self._edit:
            if self._edit.get("moved"):
                self._notify_annotations()
                if self.on_status:
                    self.on_status("已调整第 %d 条标记" % (self._edit["idx"] + 1))
            self._edit = None
            return True
        if self._drag:
            if not self._drag["moved"]:
                self._handle_tap(touch.pos)
            self._drag = None
            return True
        return super().on_touch_up(touch)

    def _handle_tap(self, pos):
        if self.draw_tool != "select":
            return
        g = self._geom
        lo, hi = self.start, min(len(self.bars), self.start + self.visible)
        if self.draw_tool == "eraser":
            hit = dm.hit_test(pos[0], pos[1], self.annotations, self.bars, self._idxs,
                              self.start, self.visible, g["x0"], g["x1"],
                              g["main_t"], g["main_b"], self._pmin, self._pmax, lo, hi, dp(10))
            if hit:
                self.remove_annotation(hit[0])
                if self.on_status:
                    self.on_status("已删除一条标记")
            return
        hit = dm.hit_test(pos[0], pos[1], self.annotations, self.bars, self._idxs,
                          self.start, self.visible, g["x0"], g["x1"],
                          g["main_t"], g["main_b"], self._pmin, self._pmax, lo, hi, dp(10))
        if hit:
            self.selected = hit
            self._redraw()
            if self.on_status:
                self.on_status("已选中第 %d 条标记（%s），再次按住拖动可调整" %
                               (hit[0] + 1, dm.KIND_LABEL.get(self.annotations[hit[0]].get("kind"), "标记")))
        else:
            if self.selected is not None:
                self.selected = None
                self._redraw()

    def _commit_draw(self, x, y):
        if not self.bars or not self._draw_start:
            return
        ax, ay = self._clamp_draw_point(*self._draw_start)
        tool = self.draw_tool
        if tool == "eraser":
            self._handle_tap((x, y))
            return
        bx, by = self._clamp_draw_point(x, y)
        if tool in ("trend", "rect", "arrow") and math.hypot(bx - ax, by - ay) < dp(6):
            return
        i1, p1 = self._data_at(ax, ay)
        i2, p2 = self._data_at(bx, by)
        d1 = dm.date_at(self.bars, i1)
        d2 = dm.date_at(self.bars, i2)
        if not d1:
            return
        if tool == "text":
            self._ask_text(lambda txt: self._add_text_annotation(d1, p1, txt))
            return
        self.add_annotation(dm.new_annotation(tool, d1, p1, d2, p2,
                                              color=self.draw_color))
        if self.on_status:
            self.on_status("已绘制 %s（%s）" % (dm.KIND_LABEL.get(tool, tool), d1))

    def _add_text_annotation(self, d1, p1, text):
        if not text or not text.strip():
            return
        self.add_annotation(dm.new_annotation("text", d1, p1, text=text.strip(),
                                              color=self.draw_color))
        if self.on_status:
            self.on_status("已添加文字标记：%s" % text.strip()[:20])

    def _ask_text(self, callback):
        ti = TextInput(hint_text="请输入文字（最多 80 字）", multiline=False,
                       font_size=sp(15), size_hint_y=None, height=dp(44))
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(12))
        box.add_widget(ti)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        ok = Button(text="确定", font_size=sp(14))
        cancel = Button(text="取消", font_size=sp(14))
        btns.add_widget(ok); btns.add_widget(cancel); btns.add_widget(Button(text="", font_size=sp(14)))
        box.add_widget(btns)
        pop = Popup(title="文字标记", content=box, size_hint=(0.86, 0.32))
        def on_ok(_):
            callback(ti.text); pop.dismiss()
        def on_cancel(_):
            pop.dismiss()
        ok.bind(on_press=on_ok); cancel.bind(on_press=on_cancel)
        pop.open()


class KLineWidget(BoxLayout):
    """外层：工具条（8 工具 + 6 色 + 撤销/清空/视图）+ 绘图画布。

    保持与已有 main.py 的 set_result()/clear() 调用兼容。
    """

    def __init__(self, **kw):
        super().__init__(orientation="vertical", spacing=dp(4), **kw)
        # 应急开关：settings.json 里 kline_text=0 时关闭图内自绘文字，
        # 规避个别设备 CoreLabel 字体渲染崩溃；默认开启，视觉与 v2.19 一致。
        try:
            from data_service import DataService
            st = kw.get("settings")
            if st is None:
                _root = os.environ.get("CHANLUN_ROOT")
                if _root:
                    st = DataService(_root).settings()
            if st and str(st.get("kline_text", "1")) in ("0", "False", "false"):
                set_text_enabled(False)
        except Exception:
            pass
        self.canvas_view = KLineCanvas(size_hint=(1, 1))
        self._tool_btns = {}
        self._color_btns = {}
        self._build_toolbar()
        self.add_widget(self.canvas_view)

    def _build_toolbar(self):
        # Kivy 2.2.1 的 ScrollView 无 bar_height 属性（仅有 bar_width），
        # 传 bar_height 会在构造时抛 TypeError 导致应用闪退。
        scroll = ScrollView(size_hint_y=None, height=dp(38), do_scroll_x=True,
                            do_scroll_y=False, bar_width=dp(2))
        tools = BoxLayout(orientation="horizontal", spacing=dp(3),
                          size_hint_x=None, height=dp(34))
        tools.width = dp(52) * len(dm.DRAW_TOOLS) + dp(8)
        for key, label in dm.DRAW_TOOLS:
            b = Button(text=label, font_size=sp(11), size_hint_x=None, width=dp(50))
            b.bind(on_press=lambda inst, k=key: self.on_tool(k))
            tools.add_widget(b)
            self._tool_btns[key] = b
        scroll.add_widget(tools)
        self.add_widget(scroll)

        row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(34), spacing=dp(3))
        for color, label in dm.DRAW_COLORS:
            b = Button(text=label, font_size=sp(10), size_hint_x=None, width=dp(50),
                       background_color=dm.hex_rgba(color, 1.0))
            b.bind(on_press=lambda inst, c=color: self.on_color(c))
            row.add_widget(b)
            self._color_btns[color] = b
        for label, cb in (("撤销", lambda i: self.undo()),
                          ("清空线", lambda i: self.clear_annotations()),
                          ("复位", lambda i: self.reset_view()),
                          ("全览", lambda i: self.full_view()),
                          ("放大", lambda i: self.zoom(0.85)),
                          ("缩小", lambda i: self.zoom(1.18))):
            b = Button(text=label, font_size=sp(10), size_hint_x=None, width=dp(52))
            b.bind(on_press=cb)
            row.add_widget(b)
        scroll2 = ScrollView(size_hint_y=None, height=dp(38), do_scroll_x=True,
                             do_scroll_y=False, bar_width=dp(2))
        row.width = dp(52) * (len(dm.DRAW_COLORS) + 6) + dp(8)
        scroll2.add_widget(row)
        self.add_widget(scroll2)
        self.on_tool("select")
        self.on_color(dm.DEFAULT_COLOR)

    # ---------------- 工具条事件 ---------------- #
    def on_tool(self, key):
        tool = self.canvas_view.set_draw_tool(key)
        for k, b in self._tool_btns.items():
            b.background_color = (0.18, 0.40, 0.83, 1) if k == tool else (1, 1, 1, 1)
        return tool

    def on_color(self, color):
        color = self.canvas_view.set_draw_color(color)
        for c, b in self._color_btns.items():
            b.border = (dp(2), dp(2), dp(2), dp(2)) if c == color else (dp(1), dp(1), dp(1), dp(1))

    # ---------------- 代理接口（兼容 main.py） ---------------- #
    def set_result(self, result, level="day", keep_view=False):
        self.canvas_view.set_result(result, level=level, keep_view=keep_view)

    def clear(self):
        self.canvas_view.clear()

    def set_annotations(self, items):
        return self.canvas_view.set_annotations(items)

    def get_annotations(self):
        return self.canvas_view.get_annotations()

    def set_context(self, store, key=None):
        """store 为 DataService（含 annotations_load/save），key 为 code|level。"""
        self.canvas_view._ann_store = store
        self.canvas_view._ann_key = key or ""
        items = []
        if store and key:
            items = store.annotations_load(key)
        self.canvas_view.set_annotations(items)
        def persist(items):
            if store and key:
                store.annotations_save(key, items)
        self.canvas_view.on_annotations_change = persist
        return list(self.canvas_view.annotations)

    def reset_view(self):
        self.canvas_view.reset_view()

    def full_view(self):
        self.canvas_view.full_view()

    def zoom(self, factor):
        self.canvas_view.zoom(factor)

    def undo(self):
        self.canvas_view.undo()

    def clear_annotations(self):
        self.canvas_view.clear_annotations()

    def view(self):
        return self.canvas_view.view()
