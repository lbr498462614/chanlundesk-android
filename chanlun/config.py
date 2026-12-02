# -*- coding: utf-8 -*-
"""
config.py —— 全局可复现参数

缠论实现最大的坑是"口径不可复现"：同一个标的、不同参数会画出不同的笔和中枢。
本模块把所有主观口径集中成显式参数，任何一次分析都把参数哈希写进结果，
保证「同一份数据 + 同一组参数 => 完全相同的结果」。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass
class Config:
    # ---- 笔 ----
    pen_mode: str = "new"          # new 新笔(间隔>=3) / old 老笔(间隔>=4)
    pen_min_gap: int = 0           # 0 = 跟随 pen_mode；>0 可手工覆盖（合并K线索引差）

    # ---- 线段 ----
    seg_method: str = "break"      # break 笔破坏法(默认,稳健) / feature 特征序列标准法
    seg_min_strokes: int = 3       # 线段最少笔数
    seg_break_buffer: float = 0.0  # 笔破坏容差(相对比例)，0=严格

    # ---- 中枢 ----
    center_source: str = "stroke"  # stroke 笔中枢(默认,主流) / segment 线段中枢
    center_min_segments: int = 3   # 中枢最少次级别段数
    center_upgrade_at: int = 9     # 9 段升级为高一级别中枢
    center_allow_touch: bool = True  # ZG == ZD 是否算有重叠
    center_extend_band: float = 0.5  # 延伸时允许段终点偏离中枢带的宽度(相对中枢高度)

    # ---- 指标 ----
    macd_short: int = 12
    macd_long: int = 26
    macd_mid: int = 9
    ma_periods: tuple = (5, 20, 60)

    # ---- 背驰 ----
    div_area_ratio: float = 0.90   # 后段/前段 MACD 面积比低于此值视为力度衰减
    div_require_dif: bool = True   # 同时要求 DIF 峰值未创新高
    div_require_new_extreme: bool = True  # 同时要求价格创新高/新低

    # ---- 数据 ----
    exclude_last: int = 0          # 剔除末尾 N 根（用于排除当日未完成 K 线）

    # ---- 信号 ----
    signal_b3_confirm_bars: int = 1  # 第三类买卖点回试确认所需的最少 K 线

    def gap(self) -> int:
        if self.pen_min_gap > 0:
            return self.pen_min_gap
        return 4 if self.pen_mode == "old" else 3

    def fingerprint(self) -> str:
        raw = json.dumps(asdict(self), ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["fingerprint"] = self.fingerprint()
        return d


DEFAULT = Config()
