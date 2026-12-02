# -*- coding: utf-8 -*-
"""
indicators.py —— 指标与力度层

缠论本身不依赖任何技术指标，背驰的严格定义是"走势力度的衰竭"。
工程上用两类可计算的力度代理：
  ① 段内 MACD 同号柱面积（最常用，缠师原文亦用 MACD 辅助）
  ② 段内 DIF 极值、价格幅度、K 线根数、平均成交量（辅助交叉验证）

【口径】MACD 采用标准 EMA(12,26,9)，柱 = 2*(DIF-DEA)。
本模块自行实现（纯标准库），不依赖任何第三方库，也不在前台二次计算。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .datafeed import Bar
from .structure import Segment

__all__ = ["ema", "macd", "ma", "Force", "segment_force", "Divergence",
           "compare_divergence"]


def ema(values: Sequence[float], n: int) -> list[float]:
    """指数移动平均。首值取 values[0]，平滑系数 2/(n+1)。"""
    if not values:
        return []
    a = 2.0 / (n + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(out[-1] * (1 - a) + float(v) * a)
    return out


def ma(values: Sequence[float], n: int) -> list[float | None]:
    """简单移动平均，前 n-1 根返回 None（不使用未来数据）。"""
    out: list[float | None] = []
    s = 0.0
    for i, v in enumerate(values):
        s += float(v)
        if i >= n:
            s -= float(values[i - n])
        out.append(s / n if i >= n - 1 else None)
    return out


def macd(bars: Sequence[Bar], short: int = 12, long: int = 26,
         mid: int = 9) -> dict:
    """返回 {'dif':[], 'dea':[], 'hist':[]}。hist = 2*(dif-dea)，长度与 bars 一致。"""
    closes = [b.close for b in bars]
    e_s, e_l = ema(closes, short), ema(closes, long)
    dif = [a - b for a, b in zip(e_s, e_l)]
    dea = ema(dif, mid)
    hist = [2.0 * (a - b) for a, b in zip(dif, dea)]
    return {"dif": dif, "dea": dea, "hist": hist}


@dataclass(slots=True)
class Force:
    """一段走势的力度画像。"""
    macd_area: float       # 同向 MACD 柱面积
    dif_peak: float        # 同向 DIF 极值（带符号）
    price_amp: float       # 价格幅度（相对起点）
    bar_count: int         # 覆盖 K 线根数
    avg_volume: float      # 段内平均成交量
    start_idx: int
    end_idx: int
    total_area: float = 0.0   # 区间内 |MACD柱| 总和（短段净面积为 0 时的力度代理）

    def to_dict(self) -> dict:
        return {
            "macd_area": round(self.macd_area, 4),
            "total_area": round(self.total_area, 4),
            "dif_peak": round(self.dif_peak, 4),
            "price_amp": round(self.price_amp, 4),
            "bar_count": self.bar_count,
            "avg_volume": round(self.avg_volume, 2),
            "start_idx": self.start_idx, "end_idx": self.end_idx,
        }


def segment_force(seg: Segment, bars: Sequence[Bar], m: dict) -> Force:
    """统计一个线段区间内的力度。方向由线段方向决定，只累加同号 MACD 柱。"""
    a, b = max(0, seg.start_idx), min(len(bars) - 1, seg.end_idx)
    if b < a:
        a, b = b, a
    hist = m["hist"][a:b + 1]
    difs = m["dif"][a:b + 1]
    vols = [x.volume for x in bars[a:b + 1]]
    if seg.direction == 1:
        area = sum(h for h in hist if h > 0)
        peak = max(difs) if difs else 0.0
    else:
        area = sum(-h for h in hist if h < 0)
        peak = min(difs) if difs else 0.0
    start_px = seg.start.value or 1.0
    return Force(
        macd_area=area, dif_peak=peak,
        price_amp=abs(seg.end.value - seg.start.value) / abs(start_px),
        bar_count=b - a + 1,
        avg_volume=sum(vols) / len(vols) if vols else 0.0,
        start_idx=a, end_idx=b,
        total_area=sum(abs(h) for h in hist),
    )


@dataclass(slots=True)
class Divergence:
    """背驰判定结果。"""
    kind: str                 # "趋势背驰" / "盘整背驰" / "无背驰"
    divergent: bool
    area_ratio: float         # 后段面积 / 前段面积
    amp_ratio: float          # 后段幅度 / 前段幅度
    price_new_extreme: bool
    dif_not_confirm: bool
    front: Force
    back: Force
    reason: str

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "divergent": self.divergent,
            "area_ratio": round(self.area_ratio, 4),
            "amp_ratio": round(self.amp_ratio, 4),
            "price_new_extreme": self.price_new_extreme,
            "dif_not_confirm": self.dif_not_confirm,
            "front": self.front.to_dict(), "back": self.back.to_dict(),
            "reason": self.reason,
        }


def compare_divergence(front_seg: Segment, back_seg: Segment,
                       front: Force, back: Force,
                       area_ratio: float = 0.90,
                       require_dif: bool = True,
                       require_new_extreme: bool = True,
                       kind: str = "趋势背驰") -> Divergence:
    """比较同向两段的力度，判定是否背驰。

    背驰成立需同时满足（可配置）：
      1) 后段价格相对前段创新高/新低（趋势未完但力度将尽）；
      2) 后段 MACD 同号柱面积 / 前段 < area_ratio；
      3) 后段 DIF 极值未超越前段（动能未确认）。
    前段面积为 0 时判定为数据不足，直接返回「无背驰」。
    """
    # 力度代理选择：优先用「同向 MACD 柱净面积」；
    # 笔中枢下短段常出现净面积为 0（MACD 柱尚未转向），此时退化为
    # 「区间内 |MACD柱| 总面积」，并在 reason 中明确标注口径，避免静默失真。
    front_area, back_area = front.macd_area, back.macd_area
    proxy = "同向柱净面积"
    if front_area <= 0 or back_area <= 0:
        front_area, back_area = front.total_area, back.total_area
        proxy = "总柱面积代理(净面积为0)"
    if front_area <= 0:
        return Divergence("数据不足", False, 0.0, 0.0, False, False,
                          front, back, "前后段 MACD 力度均为 0，无法比较")

    ar = back_area / front_area
    ampr = back.price_amp / front.price_amp if front.price_amp > 0 else 0.0
    d = back_seg.direction
    if d == 1:
        new_extreme = back_seg.end.value > front_seg.end.value
        dif_ok = back.dif_peak < front.dif_peak
    else:
        new_extreme = back_seg.end.value < front_seg.end.value
        dif_ok = back.dif_peak > front.dif_peak

    ok_ar = ar < area_ratio
    ok_ext = new_extreme or not require_new_extreme
    ok_dif = dif_ok or not require_dif
    ok = ok_ar and ok_ext and ok_dif
    reason = (f"[{proxy}] 面积比 {ar:.2f}({'<阈值 ' + str(area_ratio) if ok_ar else '未衰减'}), "
              f"价格{'创新高/低' if new_extreme else '未创新高/低'}, "
              f"DIF{'未确认' if dif_ok else '同步确认'}")
    return Divergence(kind if ok else "无背驰", ok, ar, ampr,
                      new_extreme, dif_ok, front, back, reason)
