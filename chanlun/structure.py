# -*- coding: utf-8 -*-
"""
structure.py —— 缠论几何结构层（软件核心）

单向流水线，每一层只依赖上一层，禁止跨层引用：

    原始 K 线 Bar
      └─ merge_include()   包含关系处理 -> MKLine（合并 K 线）
           └─ find_fractals()  分型识别 -> Fractal（顶/底分型）
                └─ build_strokes()  笔 -> Stroke
                     └─ build_segments()  线段 -> Segment
                          └─ build_centers()  中枢 -> Center

【口径声明】所有定义均为可计算的形式化定义，与《教你炒股票》原文的对应关系
见 DESIGN.md。缠论笔/线段划分本身存在分歧，本模块通过 Config 把口径参数化，
使任何结果都可复现、可对比，而不是宣称"唯一正确"。

零第三方依赖。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .datafeed import Bar

__all__ = [
    "MKLine", "merge_include", "Fractal", "find_fractals",
    "Stroke", "build_strokes", "Segment", "build_segments",
    "Center", "build_centers", "FSElem",
]


# =========================================================================== #
# 1. 包含关系处理
# =========================================================================== #
@dataclass(slots=True)
class MKLine:
    """合并后的无包含 K 线。

    start/end  : 覆盖的原始 K 线索引区间（含端点）
    hi_idx/lo_idx : 区间内最高/最低价所在的原始 K 线索引，用于把分型精确定位到真实交易日
    direction  : 发生合并时的处理方向（+1 取高高 / -1 取低低）
    """
    high: float
    low: float
    start: int
    end: int
    hi_idx: int
    lo_idx: int
    direction: int = 0

    @property
    def mid_idx(self) -> int:
        return (self.start + self.end) // 2


def _containing(a_high: float, a_low: float, b_high: float, b_low: float) -> bool:
    """两根 K 线是否存在包含（一根完全覆盖另一根，含相等）。"""
    return (a_high >= b_high and a_low <= b_low) or (b_high >= a_high and b_low <= a_low)


def merge_include(bars: Sequence[Bar]) -> list[MKLine]:
    """按标准规则消除包含关系。

    方向判定：由最近一对「非包含」K 线的相对位置决定，一旦确定在后续合并中保持不变，
    这样才符合"包含处理不改变原趋势方向"的原则。
    合并规则：向上取高高（max(high), max(low)），向下取低低（min(high), min(low)）。
    合并后若与更前一根再次构成包含，继续向前合并（while 循环）。
    """
    out: list[MKLine] = []
    trend = 0  # +1 向上 / -1 向下 / 0 尚未确定
    for b in bars:
        k = MKLine(b.high, b.low, b.idx, b.idx, b.idx, b.idx, 0)
        if out and not _containing(out[-1].high, out[-1].low, k.high, k.low):
            prev = out[-1]
            trend = 1 if (k.high > prev.high and k.low > prev.low) else -1
        out.append(k)

        while len(out) >= 2 and _containing(out[-2].high, out[-2].low,
                                            out[-1].high, out[-1].low):
            a, z = out[-2], out[-1]
            d = trend or (1 if z.high >= a.high else -1)
            if d == 1:
                hi, lo = max(a.high, z.high), max(a.low, z.low)
                hi_idx = a.hi_idx if a.high >= z.high else z.hi_idx
                lo_idx = a.lo_idx if a.low >= z.low else z.lo_idx
            else:
                hi, lo = min(a.high, z.high), min(a.low, z.low)
                hi_idx = a.hi_idx if a.high <= z.high else z.hi_idx
                lo_idx = a.lo_idx if a.low <= z.low else z.lo_idx
            out[-2:] = [MKLine(hi, lo, a.start, z.end, hi_idx, lo_idx, d)]
    return out


# =========================================================================== #
# 2. 分型
# =========================================================================== #
@dataclass(slots=True)
class Fractal:
    """顶/底分型。value 为分型极值，idx 定位到真实 K 线（不是合并 K 线）。"""
    kind: str            # "top" / "bottom"
    m_idx: int           # 中间 K 线在合并序列中的索引
    idx: int             # 极值所在原始 K 线索引
    value: float
    date: str
    left: int            # 左 K 线的 m_idx
    right: int           # 右 K 线的 m_idx

    @property
    def direction(self) -> int:
        return -1 if self.kind == "top" else 1


def find_fractals(mks: Sequence[MKLine], bars: Sequence[Bar]) -> list[Fractal]:
    """三根相邻合并 K 线：中间 K 线高点最高且低点最高 -> 顶分型；反之底分型。"""
    out: list[Fractal] = []
    for i in range(1, len(mks) - 1):
        a, m, b = mks[i - 1], mks[i], mks[i + 1]
        if m.high > a.high and m.high > b.high and m.low > a.low and m.low > b.low:
            out.append(Fractal("top", i, m.hi_idx, m.high,
                               bars[m.hi_idx].date, i - 1, i + 1))
        elif m.low < a.low and m.low < b.low and m.high < a.high and m.high < b.high:
            out.append(Fractal("bottom", i, m.lo_idx, m.low,
                               bars[m.lo_idx].date, i - 1, i + 1))
    return out


# =========================================================================== #
# 3. 笔
# =========================================================================== #
@dataclass(slots=True)
class Stroke:
    """笔：相邻一对反向分型之间的走势。direction +1 向上 / -1 向下。"""
    direction: int
    start: Fractal
    end: Fractal

    @property
    def start_idx(self) -> int:
        return self.start.idx

    @property
    def end_idx(self) -> int:
        return self.end.idx

    @property
    def high(self) -> float:
        return max(self.start.value, self.end.value)

    @property
    def low(self) -> float:
        return min(self.start.value, self.end.value)


def _more_extreme(fx: Fractal, ref: Fractal) -> bool:
    if fx.kind == "top":
        return fx.value > ref.value
    return fx.value < ref.value


def build_strokes(fractals: Sequence[Fractal], min_gap: int = 3) -> list[Stroke]:
    """由分型序列生成笔。

    规则（形式化）：
      1) 相邻笔方向必须相反，且共享端点分型（笔首尾相连）；
      2) 两个分型的合并 K 线索引差 >= min_gap（新笔 3 / 老笔 4）；
      3) 顶分型的 value 必须严格大于底分型的 value；
      4) 若出现与当前端点同向且更极端的分型，则端点延伸至该分型，
         并同步延伸上一笔的终点（保证笔序列连续不交叉）。
    """
    pens: list[Stroke] = []
    cur: Fractal | None = None
    for fx in fractals:
        if cur is None:
            cur = fx
            continue
        if fx.kind == cur.kind:
            if _more_extreme(fx, cur):
                if pens and pens[-1].end.m_idx == cur.m_idx:
                    pens[-1].end = fx
                cur = fx
            continue

        if fx.m_idx - cur.m_idx < min_gap:
            continue  # 间距不足，不成笔
        fx_top, fx_bot = (cur, fx) if cur.kind == "top" else (fx, cur)
        if fx_top.value <= fx_bot.value:
            continue  # 顶不高于底，非法笔
        pens.append(Stroke(-1 if cur.kind == "top" else 1, cur, fx))
        cur = fx
    return pens


# =========================================================================== #
# 4. 线段
# =========================================================================== #
@dataclass(slots=True)
class FSElem:
    """特征序列元素：一根反向笔的价格区间。"""
    high: float
    low: float
    pen_idx: int


@dataclass(slots=True)
class Segment:
    """线段：由至少 min_strokes 根笔组成，是构造中枢的「次级别走势」。

    high/low 取覆盖笔的全部端点极值（不是仅首尾端点），用于中枢重叠计算。
    is_final=False 表示当前尚未被破坏的「未完成线段」，是当下研判的重点。
    """
    direction: int
    start: Fractal
    end: Fractal
    stroke_start: int
    stroke_end: int
    high: float
    low: float
    is_final: bool = True

    @property
    def start_idx(self) -> int:
        return self.start.idx

    @property
    def end_idx(self) -> int:
        return self.end.idx

    @property
    def stroke_count(self) -> int:
        return self.stroke_end - self.stroke_start + 1


def _make_segment(pens: Sequence[Stroke], i: int, j: int, final: bool) -> Segment:
    """由 pens[i..j] 构造线段，端点取首笔起点与末笔终点。"""
    vals = [p.start.value for p in pens[i:j + 1]] + [p.end.value for p in pens[i:j + 1]]
    return Segment(
        direction=pens[i].direction,
        start=pens[i].start, end=pens[j].end,
        stroke_start=i, stroke_end=j,
        high=max(vals), low=min(vals), is_final=final,
    )


def _segments_break(pens: Sequence[Stroke], min_strokes: int = 3,
                    buffer: float = 0.0) -> list[Segment]:
    """笔破坏法（默认）：稳健、无歧义、结果完全可复现。

    向上线段：某根反向（向下）笔的低点跌破「上一根反向笔的低点」，
              且此时已累计 >= min_strokes 根笔 -> 线段在前一根同向笔终点结束。
    向下线段：镜像，用反向（向上）笔的高点突破判定。

    ⚠ 比较基准必须是「上一根反向笔」而不是「历史最不利极值」：
      后者会令阈值单调放松，使线段永不结束（本项目 v0.1 曾踩过此坑，已修正）。
    buffer 为容差（相对比例），>0 时允许反向笔极值小幅劣化而不判定破坏，
    用于抑制震荡市里线段被切得过碎；默认 0.0 即严格口径。
    """
    segs: list[Segment] = []
    n = len(pens)
    i = 0
    while i < n:
        d = pens[i].direction
        prev_rev: float | None = None
        end_j: int | None = None
        j = i + 1
        while j < n:
            p = pens[j]
            if p.direction == -d:
                extreme = p.low if d == 1 else p.high
                if (prev_rev is not None
                        and (j - 1 - i + 1) >= min_strokes
                        and ((d == 1 and extreme < prev_rev * (1.0 - buffer)) or
                             (d == -1 and extreme > prev_rev * (1.0 + buffer)))):
                    end_j = j - 1
                    break
                prev_rev = extreme
            j += 1
        if end_j is None:
            # 剩余笔构成未完成线段（只有 >= min_strokes 根才登记）
            if n - i >= min_strokes:
                segs.append(_make_segment(pens, i, n - 1, False))
            break
        segs.append(_make_segment(pens, i, end_j, True))
        i = end_j + 1
    return segs


def _segments_feature(pens: Sequence[Stroke], min_strokes: int = 3) -> list[Segment]:
    """特征序列标准法（可选）：对反向笔序列做包含处理，出现分型则线段结束。

    向上线段取所有向下笔构成特征序列，特征序列出现顶分型 -> 线段结束；
    向下线段取所有向上笔，出现底分型 -> 线段结束（原文"第一种情况"）。
    若全程未出现标准分型，则剩余笔登记为未完成线段。
    注：原文"第二种情况"（特征序列缺口需后续确认）在本实现中并入未完成线段处理，
    不额外做二次确认，避免引入未来函数；该取舍在 DESIGN.md 中说明。
    """
    segs: list[Segment] = []
    n = len(pens)
    i = 0
    while i < n:
        d = pens[i].direction
        fs: list[FSElem] = [FSElem(pens[j].high, pens[j].low, j)
                            for j in range(i + 1, n) if pens[j].direction == -d]
        merged: list[FSElem] = []
        for e in fs:
            merged.append(e)
            while len(merged) >= 2 and _containing(merged[-2].high, merged[-2].low,
                                                   merged[-1].high, merged[-1].low):
                a, z = merged[-2], merged[-1]
                if d == 1:
                    hi, lo = max(a.high, z.high), max(a.low, z.low)
                else:
                    hi, lo = min(a.high, z.high), min(a.low, z.low)
                merged[-2:] = [FSElem(hi, lo, z.pen_idx)]

        end_pen: int | None = None
        for t in range(1, len(merged) - 1):
            a, m, b = merged[t - 1], merged[t], merged[t + 1]
            if d == 1:
                hit = (m.high > a.high and m.high > b.high
                       and m.low > a.low and m.low > b.low)
            else:
                hit = (m.low < a.low and m.low < b.low
                       and m.high < a.high and m.high < b.high)
            if not hit:
                continue
            j = m.pen_idx            # 该特征元素对应的反向笔
            end_j = j - 1           # 线段结束于其前一根同向笔
            if end_j - i + 1 >= min_strokes:
                end_pen = end_j
                break
        if end_pen is None:
            if n - i >= min_strokes:
                segs.append(_make_segment(pens, i, n - 1, False))
            break
        segs.append(_make_segment(pens, i, end_pen, True))
        i = end_pen + 1
    return segs


def build_segments(pens: Sequence[Stroke], method: str = "break",
                   min_strokes: int = 3, buffer: float = 0.0) -> list[Segment]:
    if len(pens) < min_strokes:
        return []
    if method == "feature":
        return _segments_feature(pens, min_strokes)
    return _segments_break(pens, min_strokes, buffer)


# =========================================================================== #
# 5. 中枢
# =========================================================================== #
@dataclass(slots=True)
class Center:
    """中枢：连续 >= 3 个次级别走势段的价格重叠区。

    ZD = max(前三段的 low)，ZG = min(前三段的 high)，ZG >= ZD 才成立。
    中枢区间一经前三段确定不再随延伸改变；延伸只增加段数（9 段触发升级）。
    """
    zd: float
    zg: float
    seg_start: int
    seg_end: int
    count: int
    start_idx: int
    end_idx: int
    start_date: str
    end_date: str
    level: int = 1
    upgraded: bool = False

    @property
    def mid(self) -> float:
        return (self.zd + self.zg) / 2.0


def build_centers(segments: Sequence, bars: Sequence[Bar],
                  min_segments: int = 3, upgrade_at: int = 9,
                  allow_touch: bool = True,
                  extend_band: float = 0.5) -> list[Center]:
    """扫描「次级别走势序列」，识别中枢及其延伸。

    segments 可以是 Stroke（笔中枢，默认）或 Segment（线段中枢），
    只要元素具备 .low/.high/.start_idx/.end_idx 即可（鸭子类型）。

    ⚠ 级别选择很关键：线段中枢的区间若取「内部所有笔端点极值」会非常宽，
      导致几乎所有后续段都与之重叠、中枢无限延伸，进而没有离开段可比较背驰。
      因此默认用笔中枢；线段中枢仅作结构对照，见 DESIGN.md「中枢级别」章节。
    """
    centers: list[Center] = []
    n = len(segments)
    i = 0
    while i + min_segments - 1 < n:
        trio = segments[i:i + min_segments]
        zd = max(s.low for s in trio)
        zg = min(s.high for s in trio)
        ok = zg >= zd if allow_touch else zg > zd
        if not ok:
            i += 1
            continue
        # 延伸判据（工程修正）：
        #   ① 段区间与 [ZD, ZG] 有交集；
        #   ② 段的**终点**仍落回中枢带（带宽 = 中枢高度 * extend_band，
        #      并至少保留 0.5% 价格容差）。
        # 只判 ① 会把「一根从 19 涨到 31 的突破笔」也算成中枢震荡段
        # （其区间 [19,31] 与 [18,19.46] 确有交集），导致中枢无限延伸、
        # 突破段被吞掉、后续「离开段」定义失真 —— 本项目 v0.2 已修正。
        width = max((zg - zd) * extend_band, abs(zg) * 0.005)
        lo_ok, hi_ok = zd - width, zg + width
        j = i + min_segments
        while j < n:
            s = segments[j]
            overlap = s.low <= zg and s.high >= zd
            back_to_band = lo_ok <= s.end.value <= hi_ok
            if not (overlap and back_to_band):
                break
            j += 1
        count = j - i
        c = Center(
            zd=zd, zg=zg, seg_start=i, seg_end=j - 1, count=count,
            start_idx=segments[i].start_idx, end_idx=segments[j - 1].end_idx,
            start_date=bars[segments[i].start_idx].date,
            end_date=bars[segments[j - 1].end_idx].date,
            level=1, upgraded=count >= upgrade_at,
        )
        if c.upgraded:
            c.level = 2
        centers.append(c)
        i = j if j > i + min_segments else i + min_segments
    return centers
