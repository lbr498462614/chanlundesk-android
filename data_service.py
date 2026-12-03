# -*- coding: utf-8 -*-
"""data_service.py —— Android 版数据服务层。

职责：
  1. 复用 chanlun 核心引擎（零第三方依赖）做真实行情拉取与缠论分析；
  2. 本地 JSON 持久化（自选股 / 持仓 / 设置），落 App 私有可写目录；
  3. 与桌面版 v2.18 的数据结构保持一致，方便两边互通。

所有行情失败一律如实返回错误，绝不虚构数据。
"""
from __future__ import annotations

import json
import os
import threading
import traceback

from chanlun import datafeed as df
from chanlun.analyzer import analyze, analyze_multi

PERIOD_CN = {"day": "日线", "week": "周线", "m60": "60分", "m30": "30分",
             "m15": "15分", "m5": "5分", "m1": "1分"}


class DataService:
    def __init__(self, root_dir: str):
        self.root = root_dir
        os.makedirs(root_dir, exist_ok=True)
        self.watch_path = os.path.join(root_dir, "watchlist.json")
        self.portfolio_path = os.path.join(root_dir, "portfolio.json")
        self.settings_path = os.path.join(root_dir, "settings.json")
        self.annotations_path = os.path.join(root_dir, "annotations.json")
        self._lock = threading.Lock()

    # ---------------- 通用 JSON 读写 ---------------- #
    def _load(self, path: str, default):
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return default

    def _save(self, path: str, obj) -> bool:
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2, default=str)
            os.replace(tmp, path)
            return True
        except Exception:
            return False

    # ---------------- 行情 ---------------- #
    @staticmethod
    def normalize(code: str) -> str:
        c = (code or "").strip().lower()
        if c.startswith(("sh", "sz", "bj")):
            return c
        if c.startswith(("6", "9")):
            return "sh" + c
        if c.startswith(("0", "3")):
            return "sz" + c
        if c.startswith(("4", "8")):
            return "bj" + c
        return "sh" + c if c else c

    def fetch_bars(self, code: str, period: str = "day", days: int = 320):
        """拉取真实 K 线，返回 (bars, meta)。失败 meta['error'] 有值。"""
        code = self.normalize(code)
        if not code.strip("shzj"):
            return [], {"error": "请输入证券代码"}
        try:
            if period == "day":
                bars = df.fetch_kline(code, days=days, period="day")
                if not bars:
                    bars = df.fetch_full_history(code)
            elif period in ("m1", "m5", "m15", "m30", "m60"):
                bars, meta = df.fetch_minute_history(code, period=period)
                return bars, meta
            elif period == "week":
                day = df.fetch_kline(code, days=max(days, 400), period="day")
                bars = df.resample_weekly(day) if day else []
            else:
                return [], {"error": "不支持的周期: %s" % period}
            if not bars:
                return [], {"error": "取不到 %s 的真实行情（数据源不可达或代码无效）" % code}
            name = df.fetch_name(code) or ""
            return bars, {"code": code, "name": name, "count": len(bars),
                          "start": bars[0].date, "end": bars[-1].date,
                          "source": "真实行情"}
        except Exception:
            # 无效代码 / 接口异常统一为友好提示，不暴露底层异常类型，绝不虚构数据
            return [], {"error": "取不到真实行情：代码无效或数据源不可达（%s %s）" %
                        (code, PERIOD_CN.get(period, period))}

    def analyze(self, bars, code="", name="", level="day"):
        """缠论结构化分析，返回 AnalysisResult 或 None。"""
        try:
            return analyze(bars, code=code, name=name, level=level)
        except Exception:
            return None

    def analyze_multi(self, bars, code="", name=""):
        try:
            return analyze_multi(bars, code=code, name=name)
        except Exception:
            return None

    # ---------------- 自选股 ---------------- #
    def watchlist(self) -> dict:
        d = self._load(self.watch_path, {})
        if not isinstance(d, dict):
            d = {}
        d.setdefault("groups", {"全部": []})
        return d

    def watch_add(self, code: str, name: str = "", group: str = "全部") -> dict:
        d = self.watchlist()
        code = (code or "").strip()
        if not code:
            return {"ok": False, "msg": "代码不能为空"}
        c = code.lower()
        if c.startswith(("sh", "sz", "bj")):
            norm = c
        elif c.startswith("6") or c.startswith("9"):
            norm = "sh" + c
        elif c.startswith(("0", "3")):
            norm = "sz" + c
        elif c.startswith(("4", "8")):
            norm = "bj" + c
        else:
            norm = c
        groups = d.setdefault("groups", {})
        g = groups.setdefault(group, [])
        for item in g:
            if item.get("code") == norm or item.get("code") == code:
                return {"ok": False, "msg": "已在自选股中"}
        try:
            if not name:
                name = df.fetch_name(code) or ""
        except Exception:
            name = ""
        g.append({"code": norm, "name": name or code, "added": ""})
        self._save(self.watch_path, d)
        return {"ok": True, "msg": "已加入自选股"}

    def watch_remove(self, code: str, group: str = "全部") -> dict:
        d = self.watchlist()
        groups = d.get("groups", {})
        g = groups.get(group, [])
        before = len(g)
        d["groups"][group] = [x for x in g
                              if x.get("code") not in (code, "sh" + code, "sz" + code)]
        self._save(self.watch_path, d)
        return {"ok": len(d["groups"][group]) < before, "msg": "已移除"}

    # ---------------- 持仓（复用 v2.18 结构） ---------------- #
    def portfolio(self) -> dict:
        d = self._load(self.portfolio_path, {})
        if not isinstance(d, dict):
            d = {}
        d.setdefault("trades", [])
        return d

    def save_portfolio(self, d: dict) -> bool:
        return self._save(self.portfolio_path, d)

    # ---------------- 设置 ---------------- #
    def settings(self) -> dict:
        d = self._load(self.settings_path, {})
        if not isinstance(d, dict):
            d = {}
        d.setdefault("period", "day")
        d.setdefault("last_code", "")
        return d

    def save_settings(self, d: dict) -> bool:
        return self._save(self.settings_path, d)

    # ---------------- K线画线持久化（对齐 Windows annotations.json） ---------------- #
    def annotations_load(self, key: str) -> list:
        """按 code|level 桶读取画线；坏数据过滤为空，绝不让绘图崩溃。"""
        d = self._load(self.annotations_path, {})
        if not isinstance(d, dict):
            return []
        items = d.get("items", {})
        v = items.get(key, []) if isinstance(items, dict) else []
        if not isinstance(v, list):
            return []
        KINDS = ("trend", "hline", "vline", "rect", "text", "arrow")
        return [a for a in v if isinstance(a, dict) and a.get("kind") in KINDS
                and isinstance(a.get("d1"), str) and isinstance(a.get("p1"), (int, float))]

    def annotations_save(self, key: str, items: list) -> bool:
        """写入单个桶，其他标的/周期的画线不受影响。"""
        d = self._load(self.annotations_path, {})
        if not isinstance(d, dict):
            d = {}
        d.setdefault("version", 1)
        bucket = d.setdefault("items", {})
        if not isinstance(bucket, dict):
            bucket = d["items"] = {}
        bucket[key] = list(items or [])
        return self._save(self.annotations_path, d)

    def annotations_clear(self, key: str) -> bool:
        d = self._load(self.annotations_path, {})
        if not isinstance(d, dict):
            return False
        bucket = d.get("items", {})
        if isinstance(bucket, dict):
            bucket.pop(key, None)
        return self._save(self.annotations_path, d)
