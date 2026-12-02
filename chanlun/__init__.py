# -*- coding: utf-8 -*-
"""ChanLunStudio —— 零依赖缠论结构化分析引擎。"""
from .config import Config, DEFAULT
from .datafeed import Bar, load_csv, fetch_kline, validate_bars
from .analyzer import analyze, analyze_multi, integrity_check, AnalysisResult
from .structure import (merge_include, find_fractals, build_strokes,
                        build_segments, build_centers)
from . import paths

__version__ = "1.1.0"
__build__ = "exe-1.1.0"
__all__ = [
    "Config", "DEFAULT", "Bar", "load_csv", "fetch_kline", "validate_bars",
    "analyze", "analyze_multi", "integrity_check", "AnalysisResult",
    "merge_include", "find_fractals", "build_strokes", "build_segments",
    "build_centers", "paths", "__version__", "__build__",
]
