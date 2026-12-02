# -*- coding: utf-8 -*-
"""kline_widget.py —— Kivy Canvas 手绘 K 线图（红涨绿跌 / 均线 / 中枢 / 成交量）。

纯 Kivy 原生绘制，无浏览器、无第三方图表库。随容器尺寸自适应（横竖屏皆可）。
"""
from __future__ import annotations

from kivy.graphics import Color, Rectangle, Line
from kivy.uix.widget import Widget
from kivy.metrics import dp, sp

# A股配色：红涨绿跌
C_UP = (0.86, 0.25, 0.29, 1)      # 阳线 红
C_DOWN = (0.13, 0.66, 0.38, 1)    # 阴线 绿
C_BG = (0.99, 0.99, 0.99, 1)
C_GRID = (0.90, 0.90, 0.91, 1)
C_TEXT = (0.20, 0.22, 0.26, 1)
C_MA20 = (0.95, 0.60, 0.15, 1)    # MA20 橙
C_MA60 = (0.30, 0.45, 0.85, 1)    # MA60 蓝
C_CENTER = (0.60, 0.35, 0.80, 0.18)  # 中枢 紫
C_VOL = (0.70, 0.72, 0.76, 1)


class KLineWidget(Widget):
    """自绘 K 线图。调用 set_result(result) 传入 AnalysisResult。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.result = None
        self._price_min = 0.0
        self._price_max = 1.0
        self._vol_max = 1.0
        self.bind(size=self._redraw, pos=self._redraw)

    def set_result(self, result):
        self.result = result
        self._recalc_range()
        self._redraw()

    def clear(self):
        self.result = None
        self.canvas.clear()

    def _recalc_range(self):
        r = self.result
        if not r or not r.bars:
            self._price_min, self._price_max = 0.0, 1.0
            self._vol_max = 1.0
            return
        bars = r.bars
        lows = [b.low for b in bars]
        highs = [b.high for b in bars]
        lo, hi = min(lows), max(highs)
        if hi <= lo:
            hi = lo + 1
        pad = (hi - lo) * 0.08
        self._price_min = lo - pad
        self._price_max = hi + pad
        self._vol_max = max((b.volume for b in bars), default=1) or 1

    def _y_price(self, price, top, bottom, ph):
        span = self._price_max - self._price_min
        if span <= 0:
            span = 1
        return bottom + (price - self._price_min) / span * ph

    def _redraw(self, *args):
        self.canvas.clear()
        w, h = self.size
        if w < 40 or h < 40:
            return
        with self.canvas:
            Color(*C_BG)
            Rectangle(pos=self.pos, size=self.size)

        r = self.result
        if not r or not r.bars:
            return

        x0, y0 = self.pos
        pad_l, pad_r = dp(46), dp(8)
        pad_t, pad_b = dp(18), dp(16)
        vol_h = h * 0.20
        gap = dp(6)
        chart_top = y0 + h - pad_t
        chart_bottom = y0 + pad_b + vol_h + gap
        chart_h = chart_top - chart_bottom
        plot_w = w - pad_l - pad_r
        bars = r.bars
        n = len(bars)
        if n == 0 or plot_w <= 0:
            return
        step = plot_w / n
        bw = max(1.0, step * 0.62)

        # 网格 + 价格刻度（用 Canvas Line，文字刻度由外部 Label 覆盖层简化为省略）
        with self.canvas:
            Color(*C_GRID)
            for i in range(1, 4):
                gy = chart_bottom + chart_h * i / 4
                Line(points=[x0 + pad_l, gy, x0 + w - pad_r, gy], width=1)

        # 中枢矩形（先画，作为背景）
        try:
            for c in r.centers:
                si, ei = getattr(c, "start_idx", None), getattr(c, "end_idx", None)
                if si is None or ei is None:
                    si = getattr(c, "seg_start", 0)
                    ei = getattr(c, "seg_end", min(n - 1, si + 1))
                si, ei = max(0, int(si)), min(n - 1, int(ei))
                cx1 = x0 + pad_l + step * si
                cx2 = x0 + pad_l + step * (ei + 1)
                cy1 = self._y_price(c.zd, chart_top, chart_bottom, chart_h)
                cy2 = self._y_price(c.zg, chart_top, chart_bottom, chart_h)
                with self.canvas:
                    Color(*C_CENTER)
                    Rectangle(pos=(cx1, min(cy1, cy2)),
                              size=(max(1, cx2 - cx1), abs(cy2 - cy1)))
        except Exception:
            pass

        # 蜡烛图
        for i, b in enumerate(bars):
            cx = x0 + pad_l + step * i + step / 2
            up = b.close >= b.open
            col = C_UP if up else C_DOWN
            yo = self._y_price(b.open, chart_top, chart_bottom, chart_h)
            yc = self._y_price(b.close, chart_top, chart_bottom, chart_h)
            yh = self._y_price(b.high, chart_top, chart_bottom, chart_h)
            yl = self._y_price(b.low, chart_top, chart_bottom, chart_h)
            with self.canvas:
                Color(*col)
                Line(points=[cx, yl, cx, yh], width=1.2)
                body_bottom = min(yo, yc)
                body_h = abs(yc - yo)
                if body_h < 1.2:
                    body_h = 1.2
                Rectangle(pos=(cx - bw / 2, body_bottom), size=(bw, body_h))

        # 均线 MA20 / MA60（接口真值）
        for key, col in (("ma20", C_MA20), ("ma60", C_MA60)):
            try:
                vals = (r.mas or {}).get(key) or []
                pts = []
                for i, v in enumerate(vals):
                    if v is None:
                        continue
                    cx = x0 + pad_l + step * i + step / 2
                    cy = self._y_price(v, chart_top, chart_bottom, chart_h)
                    pts.extend([cx, cy])
                if len(pts) >= 4:
                    with self.canvas:
                        Color(*col)
                        Line(points=pts, width=1.6)
            except Exception:
                pass

        # 成交量副图
        vol_base = y0 + pad_b
        for i, b in enumerate(bars):
            cx = x0 + pad_l + step * i + step / 2
            vh = (b.volume / self._vol_max) * (vol_h - dp(4)) if self._vol_max else 0
            col = C_UP if b.close >= b.open else C_DOWN
            with self.canvas:
                Color(*col)
                Rectangle(pos=(cx - bw / 2, vol_base), size=(bw, max(1, vh)))
        with self.canvas:
            Color(*C_GRID)
            Line(points=[x0 + pad_l, vol_base - dp(2), x0 + w - pad_r, vol_base - dp(2)], width=1)
