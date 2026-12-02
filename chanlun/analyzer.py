# -*- coding: utf-8 -*-
"""
analyzer.py —— 编排层与完整性自检

analyze() 是软件唯一的分析入口：
    数据清洗 -> 包含处理 -> 分型 -> 笔 -> 线段 -> 中枢 -> 指标/背驰 -> 买卖点 -> 自检
integrity_check() 对每一层输出做形式化不变量校验，任何一条失败都会在结果中标记，
审核脚本据此判定"该标的是否通过功能审核"，而不是只看程序有没有抛异常。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .config import Config, DEFAULT
from .datafeed import Bar, resample_weekly, validate_bars
from .indicators import macd, ma
from .signals import (DivergenceRecord, Signal, analyze_divergences,
                      classify_trend, find_signals)
from .structure import (Center, Fractal, MKLine, Segment, Stroke,
                        build_centers, build_segments, build_strokes,
                        find_fractals, merge_include, _containing)

__all__ = ["AnalysisResult", "analyze", "integrity_check", "analyze_multi"]


@dataclass
class AnalysisResult:
    code: str
    name: str
    bars: list[Bar]
    mks: list[MKLine]
    fractals: list[Fractal]
    strokes: list[Stroke]
    segments: list[Segment]
    units: list                    # 构造中枢所用的次级别走势序列（笔或线段）
    centers: list[Center]
    signals: list[Signal]
    divergences: list[DivergenceRecord]
    trend: str
    trend_detail: str
    m: dict
    mas: dict
    cfg: Config
    level: str = "day"
    integrity: dict = field(default_factory=dict)

    # ---------- 摘要 ----------
    def summary(self) -> dict:
        c = self.centers[-1] if self.centers else None
        return {
            "code": self.code, "name": self.name, "level": self.level,
            "bars": len(self.bars),
            "start": self.bars[0].date, "end": self.bars[-1].date,
            "last_close": round(self.bars[-1].close, 3),
            "merged_klines": len(self.mks),
            "fractals": len(self.fractals),
            "tops": sum(1 for f in self.fractals if f.kind == "top"),
            "bottoms": sum(1 for f in self.fractals if f.kind == "bottom"),
            "strokes": len(self.strokes),
            "segments": len(self.segments),
            "centers": len(self.centers),
            "signals": len(self.signals),
            "signal_kinds": {k: sum(1 for s in self.signals if s.kind == k)
                             for k in ("B1", "B2", "B3", "S1", "S2", "S3")},
            "divergences": sum(1 for d in self.divergences if d.result.divergent),
            "trend": self.trend, "trend_detail": self.trend_detail,
            "last_center": ([round(c.zd, 3), round(c.zg, 3), c.count, c.upgraded]
                            if c else None),
            "integrity_passed": self.integrity.get("passed", False),
            "fingerprint": self.cfg.fingerprint(),
        }

    def to_dict(self) -> dict:
        d = self.summary()
        d["config"] = self.cfg.to_dict()
        d["integrity"] = self.integrity
        d["centers_detail"] = [
            {"index": i, "zd": round(c.zd, 3), "zg": round(c.zg, 3),
             "count": c.count, "level": c.level, "upgraded": c.upgraded,
             "seg_start": c.seg_start, "seg_end": c.seg_end,
             "start_date": c.start_date, "end_date": c.end_date}
            for i, c in enumerate(self.centers)]
        d["signals_detail"] = [s.to_dict() for s in self.signals]
        d["divergences_detail"] = [x.to_dict() for x in self.divergences]
        d["segments_detail"] = [
            {"index": i, "direction": s.direction, "start_date": self.bars[s.start_idx].date,
             "end_date": self.bars[s.end_idx].date, "start_value": round(s.start.value, 3),
             "end_value": round(s.end.value, 3), "high": round(s.high, 3),
             "low": round(s.low, 3), "strokes": s.stroke_count, "is_final": s.is_final}
            for i, s in enumerate(self.segments)]
        return d


# --------------------------------------------------------------------------- #
# 完整性自检
# --------------------------------------------------------------------------- #
def integrity_check(r: AnalysisResult) -> dict:
    """逐层形式化校验。返回 {'passed':bool,'checks':[...], 'failed':[...] }。"""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    bars, mks = r.bars, r.mks
    n = len(bars)

    # --- 数据层 ---
    add("K线时间严格升序", all(bars[i].date < bars[i + 1].date for i in range(n - 1)),
        f"{n} 根")
    add("OHLC 约束", all(b.high >= max(b.open, b.close) and b.low <= min(b.open, b.close)
                        for b in bars))
    add("索引连续", all(b.idx == i for i, b in enumerate(bars)))

    # --- 包含处理 ---
    add("合并K线无相邻包含",
        all(not _containing(mks[i].high, mks[i].low, mks[i + 1].high, mks[i + 1].low)
            for i in range(len(mks) - 1)),
        f"{len(mks)} 根合并K线")
    add("合并K线完整覆盖原始序列",
        (mks[0].start == 0 and mks[-1].end == n - 1 and
         all(mks[i].end + 1 == mks[i + 1].start for i in range(len(mks) - 1))))
    add("合并K线高低约束", all(k.high >= k.low for k in mks))
    add("极值索引落在覆盖区间",
        all(k.start <= k.hi_idx <= k.end and k.start <= k.lo_idx <= k.end for k in mks))

    # --- 分型 ---
    fx = r.fractals
    add("分型索引严格递增", all(fx[i].idx < fx[i + 1].idx for i in range(len(fx) - 1)),
        f"{len(fx)} 个分型")
    add("分型类型合法", all(f.kind in ("top", "bottom") for f in fx))
    add("分型位置在范围内", all(0 <= f.idx < n for f in fx))

    # --- 笔 ---
    ps = r.strokes
    gap = r.cfg.gap()
    add("笔方向交替", all(ps[i].direction == -ps[i + 1].direction
                         for i in range(len(ps) - 1)), f"{len(ps)} 笔")
    add("笔首尾相连",
        all(ps[i].end.m_idx == ps[i + 1].start.m_idx for i in range(len(ps) - 1)))
    add("笔时间顺序", all(p.start_idx < p.end_idx for p in ps))
    add("笔顶高于底", all(p.high > p.low for p in ps))
    add("笔最小间隔",
        all(p.end.m_idx - p.start.m_idx >= gap for p in ps), f"gap>={gap}")

    # --- 线段 ---
    ss = r.segments
    add("线段至少3笔", all(s.stroke_count >= r.cfg.seg_min_strokes for s in ss),
        f"{len(ss)} 段")
    add("线段方向交替", all(ss[i].direction == -ss[i + 1].direction
                           for i in range(len(ss) - 1)))
    add("线段端点连续",
        all(ss[i].end_idx <= ss[i + 1].start_idx for i in range(len(ss) - 1)))
    add("线段笔区间不交叉",
        all(ss[i].stroke_end + 1 == ss[i + 1].stroke_start for i in range(len(ss) - 1)))
    add("线段高低约束", all(s.high >= s.low for s in ss))
    add("线段位置在范围内", all(0 <= s.start_idx < n and 0 <= s.end_idx < n for s in ss))
    add("至多一个未完成线段", sum(1 for s in ss if not s.is_final) <= 1)

    # --- 中枢 ---
    cs, un = r.centers, r.units
    add("中枢 ZG>=ZD", all(c.zg >= c.zd for c in cs), f"{len(cs)} 个中枢")
    add("中枢至少3段", all(c.count >= r.cfg.center_min_segments for c in cs))
    add("中枢区间不互相覆盖",
        all(cs[i].seg_end < cs[i + 1].seg_start for i in range(len(cs) - 1)))
    add("中枢前三段确有重叠",
        all(min(un[c.seg_start + k].high for k in range(3)) >=
            max(un[c.seg_start + k].low for k in range(3)) for c in cs))
    add("中枢位置在范围内", all(0 <= c.start_idx < n and 0 <= c.end_idx < n for c in cs))

    # --- 信号 / 无未来函数 ---
    sg = r.signals
    add("信号索引在范围内", all(0 <= s.idx < n and 0 <= s.confirm_idx < n for s in sg),
        f"{len(sg)} 个信号")
    add("信号确认不早于信号点（无未来函数）",
        all(s.confirm_idx >= s.idx and s.lag_bars >= 0 for s in sg))
    add("信号类型合法", all(s.kind in ("B1", "B2", "B3", "S1", "S2", "S3") for s in sg))
    add("MACD 长度对齐",
        len(r.m["dif"]) == n and len(r.m["dea"]) == n and len(r.m["hist"]) == n)

    failed = [c["name"] for c in checks if not c["ok"]]
    return {"passed": not failed, "checks": checks, "failed": failed,
            "total": len(checks), "passed_count": len(checks) - len(failed)}


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def analyze(bars: Sequence[Bar], code: str = "", name: str = "",
            cfg: Config | None = None, level: str = "day") -> AnalysisResult:
    cfg = cfg or DEFAULT
    src = validate_bars(list(bars))
    if cfg.exclude_last > 0:
        src = src[:max(20, len(src) - cfg.exclude_last)]
        for i, b in enumerate(src):
            b.idx = i

    mks = merge_include(src)
    fx = find_fractals(mks, src)
    ps = build_strokes(fx, min_gap=cfg.gap())
    ss = build_segments(ps, method=cfg.seg_method,
                        min_strokes=cfg.seg_min_strokes,
                        buffer=cfg.seg_break_buffer)
    # 中枢级别：默认笔中枢（区间窄、结构清晰），线段中枢仅作对照
    units = ps if cfg.center_source == "stroke" else ss
    cs = build_centers(units, src, min_segments=cfg.center_min_segments,
                       upgrade_at=cfg.center_upgrade_at,
                       allow_touch=cfg.center_allow_touch,
                       extend_band=cfg.center_extend_band)
    m = macd(src, cfg.macd_short, cfg.macd_long, cfg.macd_mid)
    closes = [b.close for b in src]
    mas = {f"ma{p}": ma(closes, p) for p in cfg.ma_periods}
    divs = analyze_divergences(units, cs, src, m, cfg)
    trend, detail = classify_trend(cs)
    sigs = find_signals(units, cs, src, divs, cfg)

    r = AnalysisResult(
        code=code, name=name or code, bars=src, mks=mks, fractals=fx,
        strokes=ps, segments=ss, units=units, centers=cs, signals=sigs,
        divergences=divs, trend=trend, trend_detail=detail,
        m=m, mas=mas, cfg=cfg, level=level,
    )
    r.integrity = integrity_check(r)
    return r


def analyze_multi(bars: Sequence[Bar], code: str = "", name: str = "",
                  cfg: Config | None = None) -> dict:
    """多级别（区间套）对照：日线 + 由日线合成的周线，同一套参数分别独立计算。"""
    cfg = cfg or DEFAULT
    day = analyze(bars, code, name, cfg, level="day")
    wk_bars = resample_weekly(day.bars)
    week = analyze(wk_bars, code, name, cfg, level="week")
    resonance = "共振" if day.trend == week.trend else "级别背离"
    return {"day": day, "week": week, "resonance": resonance,
            "detail": f"日线={day.trend} / 周线={week.trend} -> {resonance}"}
