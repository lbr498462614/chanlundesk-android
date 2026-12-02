# -*- coding: utf-8 -*-
"""
signals.py —— 走势分类、背驰明细与三类买卖点

【诚实性设计】缠论第一类买卖点在原文中需要"走势走完"才能确认，天然带后视偏差。
本模块为每个信号显式记录：
  - idx / date      : 信号对应的分型位置（图上画在这里）
  - confirm_idx     : 该信号最早可被确认的 K 线位置
  - lag_bars        : 确认滞后根数 = confirm_idx - idx
  - realtime        : 是否可近似实时使用
绝不做"把事后信号伪装成实时信号"的事。审核脚本会校验 lag_bars >= 0。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .config import Config
from .datafeed import Bar
from .indicators import (Divergence, compare_divergence, segment_force)
from .structure import Center, Segment

__all__ = ["Signal", "DivergenceRecord", "classify_trend",
           "analyze_divergences", "find_signals"]


@dataclass(slots=True)
class Signal:
    kind: str             # B1/B2/B3/S1/S2/S3
    idx: int
    date: str
    price: float
    confirm_idx: int
    lag_bars: int
    realtime: bool
    reason: str
    ref_center: int = -1

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "idx": self.idx, "date": self.date,
            "price": round(self.price, 3), "confirm_idx": self.confirm_idx,
            "lag_bars": self.lag_bars, "realtime": self.realtime,
            "reason": self.reason, "ref_center": self.ref_center,
        }


@dataclass(slots=True)
class DivergenceRecord:
    center_index: int
    direction: int
    front_seg: int
    back_seg: int
    front_date: str
    back_date: str
    result: Divergence

    def to_dict(self) -> dict:
        d = {"center_index": self.center_index, "direction": self.direction,
             "front_seg": self.front_seg, "back_seg": self.back_seg,
             "front_date": self.front_date, "back_date": self.back_date}
        d.update(self.result.to_dict())
        return d


def classify_trend(centers: Sequence[Center]) -> tuple[str, str]:
    """依据中枢序列判定走势类型：上升趋势 / 下降趋势 / 盘整。"""
    if len(centers) < 2:
        if len(centers) == 1:
            return "盘整", "仅 1 个中枢，未完成趋势构造"
        return "未成势", "中枢数量不足，走势类型待定"
    a, b = centers[-2], centers[-1]
    if b.zd > a.zg:
        return "上升趋势", f"相邻中枢不重叠且上移（前 ZG={a.zg:.2f} < 后 ZD={b.zd:.2f}）"
    if b.zg < a.zd:
        return "下降趋势", f"相邻中枢不重叠且下移（前 ZD={a.zd:.2f} > 后 ZG={b.zg:.2f}）"
    return "盘整", f"相邻中枢区间重叠（前 [{a.zd:.2f},{a.zg:.2f}] / 后 [{b.zd:.2f},{b.zg:.2f}]）"


def analyze_divergences(units: Sequence, centers: Sequence[Center],
                        bars: Sequence[Bar], m: dict, cfg: Config) -> list[DivergenceRecord]:
    """对每个中枢做「进入段 vs 离开段」力度比较，形成可审核的背驰明细表。

    units 为构造中枢所用的次级别走势序列（笔或线段）。
    离开段 = 中枢末段之后的第一段；进入段 = 中枢之前与离开段**同方向**的最近一段
    （中枢延伸会改变奇偶性，若只取紧邻前一段可能方向相反，故向前回溯至多 3 段）。
    """
    out: list[DivergenceRecord] = []
    for ci, c in enumerate(centers):
        bi = c.seg_end + 1
        if bi >= len(units):
            continue
        b = units[bi]
        fi = next((i for i in range(c.seg_start - 1,
                                     max(-1, c.seg_start - 4), -1)
                   if i >= 0 and units[i].direction == b.direction), None)
        if fi is None:
            continue
        f = units[fi]
        ff = segment_force(f, bars, m)
        bf = segment_force(b, bars, m)
        dv = compare_divergence(
            f, b, ff, bf,
            area_ratio=cfg.div_area_ratio,
            require_dif=cfg.div_require_dif,
            require_new_extreme=cfg.div_require_new_extreme,
            kind="趋势背驰" if len(centers) >= 2 else "盘整背驰",
        )
        out.append(DivergenceRecord(
            center_index=ci, direction=b.direction,
            front_seg=fi, back_seg=bi,
            front_date=bars[f.end_idx].date, back_date=bars[b.end_idx].date,
            result=dv,
        ))
    return out


def _mk(kind: str, seg: Segment, bars: Sequence[Bar], reason: str,
        ci: int, realtime: bool, confirm_gap: int = 1) -> Signal:
    idx = seg.end_idx
    confirm = min(idx + confirm_gap, len(bars) - 1)
    return Signal(
        kind=kind, idx=idx, date=bars[idx].date, price=seg.end.value,
        confirm_idx=confirm, lag_bars=confirm - idx,
        realtime=realtime, reason=reason, ref_center=ci,
    )


def find_signals(units: Sequence, centers: Sequence[Center],
                 bars: Sequence[Bar], divs: Sequence[DivergenceRecord],
                 cfg: Config) -> list[Signal]:
    """生成一、二、三类买卖点。全部只描述结构事实，不含任何操作建议。

    units 为构造中枢所用的次级别走势序列，所有段索引均指向它。
    """
    sigs: list[Signal] = []
    trend, _ = classify_trend(centers)

    # ---------------- 第一类：离开段相对进入段背驰 ----------------
    b1_ref: dict[int, int] = {}   # 段索引 -> 所属中枢索引
    s1_ref: dict[int, int] = {}
    dv_by_center = {d.center_index: d for d in divs}
    for ci, c in enumerate(centers):
        d = dv_by_center.get(ci)
        if d is None or not d.result.divergent:
            continue
        bi = c.seg_end + 1
        if bi >= len(units):
            continue
        seg = units[bi]
        if d.direction == -1:
            sigs.append(_mk("B1", seg, bars,
                            f"下跌离开段力度衰竭（面积比 {d.result.area_ratio:.2f}），"
                            f"走势类型={trend}", ci, False))
            b1_ref[bi] = ci
        else:
            sigs.append(_mk("S1", seg, bars,
                            f"上涨离开段力度衰竭（面积比 {d.result.area_ratio:.2f}），"
                            f"走势类型={trend}", ci, False))
            s1_ref[bi] = ci

    # ---------------- 第二类：一类之后首次回试不破一类极值 ----------------
    # ⚠ 必须是 k+2 而不是 k+1：走势段方向严格交替，B1 出现在向下段 k 的终点，
    #   k+1 是向上反弹段，k+2 才是"回调段"。早期版本查 k+1 且要求 direction=-1，
    #   与交替性矛盾，导致 B2/S2 永远无法触发（v0.6 修正）。
    for k, ci in b1_ref.items():
        j = k + 2
        if j >= len(units):
            continue
        s = units[j]
        if s.direction == -1 and s.low > units[k].end.value:
            sigs.append(_mk("B2", s, bars,
                            f"B1 后首次回调不破前低（{s.low:.2f} > "
                            f"{units[k].end.value:.2f}）", ci, True))
    for k, ci in s1_ref.items():
        j = k + 2
        if j >= len(units):
            continue
        s = units[j]
        if s.direction == 1 and s.high < units[k].end.value:
            sigs.append(_mk("S2", s, bars,
                            f"S1 后首次反弹不破前高（{s.high:.2f} < "
                            f"{units[k].end.value:.2f}）", ci, True))

    # ---------------- 第三类：离开中枢后回试不重回中枢 ----------------
    for ci, c in enumerate(centers):
        li, ri = c.seg_end + 1, c.seg_end + 2
        if ri >= len(units):
            continue
        leave, retest = units[li], units[ri]
        if leave.direction == 1 and leave.end.value > c.zg and retest.low > c.zg:
            sigs.append(_mk("B3", retest, bars,
                            f"向上离开中枢 [{c.zd:.2f},{c.zg:.2f}] 后回试 "
                            f"低点 {retest.low:.2f} > ZG", ci, True,
                            cfg.signal_b3_confirm_bars))
        elif leave.direction == -1 and leave.end.value < c.zd and retest.high < c.zd:
            sigs.append(_mk("S3", retest, bars,
                            f"向下离开中枢 [{c.zd:.2f},{c.zg:.2f}] 后反抽 "
                            f"高点 {retest.high:.2f} < ZD", ci, True,
                            cfg.signal_b3_confirm_bars))

    sigs.sort(key=lambda s: (s.idx, s.kind))
    # 去重：同一位置同一类型只保留一条
    seen, uniq = set(), []
    for s in sigs:
        key = (s.idx, s.kind)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    return uniq
