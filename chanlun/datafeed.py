# -*- coding: utf-8 -*-
"""
datafeed.py —— 数据层

职责：
  1) 定义统一的 K 线数据结构 Bar
  2) 在线抓取前复权日/周 K 线（腾讯自选股同源公开接口）
  3) CSV / JSON 落盘与读取（软件可完全离线运行）
  4) 数据合法性校验（清洗、去重、排序、OHLC 约束）
  5) 由日线合成周线，用于多级别（区间套）分析

零第三方依赖，仅使用 Python 标准库。

【重要口径】
  - 抓取源：web.ifzq.gtimg.cn/appstock/app/fqkline/get，与腾讯自选股（westock-mcp）同源。
    返回单根格式 [date, open, close, high, low, volume, ...]，本模块统一转换为
    (open, high, low, close) 顺序，避免下游把 close/high 弄反。
  - 复权：默认 qfq（前复权）。不同复权口径会得到不同的分型/笔，禁止混用。
  - 时间方向：内部一律 **升序**（旧 -> 新），索引 idx 从 0 开始。
"""
from __future__ import annotations

import csv
import datetime
import json
import math
import os
import ssl
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict, field, replace
from typing import Iterable

__all__ = [
    "Bar", "fetch_kline", "fetch_full_history", "fetch_minute_kline", "fetch_name",
    "save_csv", "load_csv", "save_json", "load_json", "validate_bars",
    "resample_weekly", "dataset_manifest", "slice_bars", "MINUTE_KLT",
    "RANGE_LABELS", "RANGE_ORDER", "FULL_HISTORY_LMT", "fetch_intraday",
    # v2.16.0：分钟线长历史（多源并集 + 批量分批 + 按时间增量合并）
    "fetch_minute_history", "merge_minute_bars", "MIN_HISTORY_TARGET",
    # v2.17.0：K 线增量保存（无变化零写入 / 纯追加只追加 / 变化才重写）
    "bar_signature", "diff_bars", "incremental_save_csv",
]

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ChanLunStudio/1.0"
_API = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_QUOTE_API = "https://qt.gtimg.cn/q="
_NAME_CACHE: dict[str, str] = {}

# --------------------------------------------------------------------------- #
# 全历史区间口径（v2.2.0）
# --------------------------------------------------------------------------- #
FULL_HISTORY_LMT = 100000
RANGE_LABELS = {
    "all": "上市以来", "10y": "近10年", "5y": "近5年", "3y": "近3年",
    "1y": "近1年", "6m": "近半年", "120": "近120根",
}
RANGE_ORDER = ("all", "10y", "5y", "3y", "1y", "6m", "120")


def slice_bars(bars: list[Bar], key: str) -> list[Bar]:
    """按区间口径截取 K 线（返回新的引用列表，不修改原序列的 idx）。

    all = 上市以来全量；10y/5y/3y/1y/6m 按自然日回溯；120 = 最后 120 根。
    区间不足 20 根时回退到最后 120 根，保证缠论引擎始终有足够样本。
    """
    if not bars:
        return []
    if key not in RANGE_LABELS or key == "all":
        return list(bars)
    if key == "120":
        return list(bars[-120:]) if len(bars) > 120 else list(bars)
    months = {"10y": 120, "5y": 60, "3y": 36, "1y": 12, "6m": 6}[key]
    try:
        end = datetime.date.fromisoformat(bars[-1].date[:10])
    except ValueError:
        return list(bars)
    y, m = end.year, end.month - months
    while m <= 0:
        y -= 1
        m += 12
    cutoff = datetime.date(y, m, min(end.day, 28)).isoformat()
    out = [b for b in bars if b.date[:10] >= cutoff]
    return out if len(out) >= 20 else list(bars[-120:])


@dataclass(slots=True)
class Bar:
    """一根标准 K 线。价格为浮点数，volume 为手/股（口径跟随数据源，仅用于相对比较）。"""
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: float = 0.0
    turnover: float = 0.0
    idx: int = 0                 # 在序列中的位置（升序，0 起）

    def as_row(self) -> list:
        return [self.date, self.open, self.high, self.low, self.close,
                self.volume, self.amount, self.turnover]

    @property
    def is_up(self) -> bool:
        return self.close >= self.open

    @property
    def typical(self) -> float:
        return (self.high + self.low + self.close) / 3.0


CSV_HEADER = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]


# --------------------------------------------------------------------------- #
# 在线抓取
# --------------------------------------------------------------------------- #
def _http_json(url: str, timeout: float = 12.0) -> dict:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def fetch_kline(code: str, days: int = 320, period: str = "day",
                fq: str = "qfq", timeout: float = 12.0) -> list[Bar]:
    """抓取单只标的的前复权 K 线。

    code   : sh600519 / sz000001 / sh000300
    days   : 期望根数（接口最多返回其可得范围）
    period : day / week / month
    fq     : qfq 前复权 / hfq 后复权 / "" 不复权
    """
    code = code.strip().lower()
    key = f"{fq}{period}" if fq else period
    param = f"{code},{period},,,{days},{fq}" if fq else f"{code},{period},,,{days}"
    url = _API + "?" + urllib.parse.urlencode({"param": param})
    payload = _http_json(url, timeout)
    if payload.get("code") != 0:
        raise RuntimeError(f"行情接口返回异常 code={payload.get('code')} msg={payload.get('msg')}")
    node = payload.get("data", {}).get(code) or {}
    rows = node.get(key) or node.get("qfq" + period) or node.get(period) or []
    if not rows:
        raise RuntimeError(f"{code} 未取到 {period}/{fq} 数据（可用字段：{list(node)[:8]}）")

    bars: list[Bar] = []
    for r in rows:
        # [date, open, close, high, low, volume, ...]
        d = str(r[0])
        o, c, h, l = float(r[1]), float(r[2]), float(r[3]), float(r[4])
        v = float(r[5]) if len(r) > 5 and r[5] not in ("", None) else 0.0
        # 个别交易日高低价可能被数据源写反，这里做一次规范化保护
        hi, lo = max(o, c, h, l), min(o, c, h, l)
        bars.append(Bar(date=d, open=o, high=hi, low=lo, close=c,
                        volume=v, amount=0.0, turnover=0.0))
    bars.sort(key=lambda b: b.date)
    return validate_bars(bars)


# --------------------------------------------------------------------------- #
# 上市以来全历史日线（v2.2.0）
#
# 腾讯 fqkline/get 硬上限约 640 根（仅约 2.5 年），拿不到上市起点的长历史，
# 因此全历史主源改用东方财富 push2his：
#   fqt=2 后复权全历史（价格恒正、无除权跳空） -> 乘以归一化因子 k
#   k = 同日标准前复权收盘 / 同日后复权收盘（前复权末根收盘即最新实际收盘）
# 得到「等比前复权」序列：覆盖上市首日、价格恒正、末根收盘与行情报价一致，
# 且与腾讯前复权近端口径近似。加法前复权在长历史下会因累计分红出现负价
# （如贵州茅台 2001 年为 -312），该口径从根上规避此问题。
# --------------------------------------------------------------------------- #
_EM_API = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_EM_FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"


def _em_kline(code: str, fqt: int, lmt: int, klt: int = 101,
              timeout: float = 20.0) -> list[list[str]]:
    q = {"secid": ("1." if code[:2] == "sh" else "0.") + code[2:],
         "fields1": "f1,f2,f3,f4,f5,f6", "fields2": _EM_FIELDS2,
         "klt": str(klt), "fqt": str(fqt), "beg": "19900101",
         "end": "20500101", "lmt": str(lmt)}
    payload = _http_json(_EM_API + "?" + urllib.parse.urlencode(q), timeout)
    dat = payload.get("data") or {}
    return [x.split(",") for x in (dat.get("klines") or [])]


def fetch_full_history(code: str, timeout: float = 20.0,
                       retries: int = 1) -> list[Bar]:
    """抓取标的上市以来的全部日线（等比前复权），时间升序。

    返回 list[Bar]；bars[0].date 即可得数据起点（通常为上市首日）。
    东财失败时抛错，由调用方回退到腾讯近端接口或本地缓存。
    """
    code = code.strip().lower()
    errors = []
    for _ in range(max(1, retries + 1)):
        try:
            hfq = _em_kline(code, 2, FULL_HISTORY_LMT, timeout=timeout)
            if len(hfq) < 20:
                raise RuntimeError("后复权全历史为空")
            base_rows = _em_kline(code, 1, 5, timeout=timeout)
            if not base_rows:
                raise RuntimeError("前复权基准为空")
            last = hfq[-1]
            base = next((r for r in reversed(base_rows) if r[0] == last[0]),
                        base_rows[-1])
            k = float(base[2]) / float(last[2])
            if not math.isfinite(k) or k <= 0:
                raise RuntimeError("复权归一化因子非法 k=%s" % k)
            out: list[Bar] = []
            for r in hfq:
                try:
                    o, c, h, l = (float(r[i]) * k for i in (1, 2, 3, 4))
                    v = float(r[5]) if r[5] not in ("", None) else 0.0
                    amt = float(r[6]) if len(r) > 6 and r[6] not in ("", None) else 0.0
                    to = (float(r[10]) if len(r) > 10 and r[10] not in ("", None)
                          else 0.0)
                except (IndexError, TypeError, ValueError):
                    continue
                out.append(Bar(date=r[0], open=o, close=c,
                               high=max(o, c, h, l), low=min(o, c, h, l),
                               volume=v, amount=amt, turnover=to))
            out.sort(key=lambda b: b.date)
            bars = validate_bars(out, strict=False)
            if len(bars) < 20:
                raise RuntimeError("有效 K 线不足 20 根")
            return bars
        except Exception as e:
            errors.append("%s:%s" % (type(e).__name__, str(e)[:70]))
    raise RuntimeError("全历史日线抓取失败：%s" % " | ".join(errors))


# --------------------------------------------------------------------------- #
# 分钟级 K 线（1 / 5 / 30 分钟）
#
# 腾讯 mkline：与日线同源家族，返回 [YYYYMMDDHHMM, 开, 收, 高, 低, 量, {}, 换手]
# 东财 push2his：备用源，klines 每行 "YYYY-MM-DD HH:MM,开,收,高,低,量,额,振幅"
# 两个源的 O/C/H/L 顺序都与日线接口一致，统一转换为 Bar 后按时间升序。
# --------------------------------------------------------------------------- #
_MIN_API = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
MINUTE_KLT = {"m1": 1, "m5": 5, "m15": 15, "m30": 30, "m60": 60}


def _fmt_minute_dt(s: str) -> str:
    """腾讯 '202611101356' -> '2026-11-10 13:56'；已带分隔符则原样返回。"""
    s = (s or "").strip()
    if len(s) == 12 and s.isdigit():
        return "%s-%s-%s %s:%s" % (s[:4], s[4:6], s[6:8], s[8:10], s[10:12])
    return s


def _minute_bars(rows, limit: int) -> list[Bar]:
    out: list[Bar] = []
    for r in rows:
        if not isinstance(r, (list, tuple)) or len(r) < 6:
            continue
        try:
            d = _fmt_minute_dt(str(r[0]))
            o, c, h, l = float(r[1]), float(r[2]), float(r[3]), float(r[4])
            v = float(r[5]) if r[5] not in ("", None) else 0.0
        except (TypeError, ValueError):
            continue
        # 与日线一致：数据源偶有高低写反，统一取四价极值保护
        out.append(Bar(date=d, open=o, high=max(o, c, h, l),
                       low=min(o, c, h, l), close=c, volume=v))
    out.sort(key=lambda b: b.date)
    if limit > 0 and len(out) > limit:
        out = out[-limit:]
    return validate_bars(out, strict=False)


def _secid(code: str) -> str:
    return ("1." if code[:2] == "sh" else "0.") + code[2:]


def fetch_minute_kline(code: str, period: str = "m30", limit: int = 320,
                       timeout: float = 10.0, retries: int = 1) -> list[Bar]:
    """抓取分钟级前复权 K 线；腾讯主源失败自动切换东方财富备用源。

    period : m1 / m5 / m15 / m30 / m60
    limit  : 期望根数（取最新 limit 根）
    返回   : 时间升序的 list[Bar]，date 形如 '2026-11-10 13:56'
    """
    code = code.strip().lower()
    per = period.strip().lower()
    if per not in MINUTE_KLT:
        raise ValueError("不支持的分钟周期：%s（可用 %s）" %
                         (period, "/".join(MINUTE_KLT)))
    errors = []

    for _ in range(max(1, retries + 1)):
        try:
            param = "%s,%s,,%d" % (code, per, limit)
            url = _MIN_API + "?" + urllib.parse.urlencode({"param": param})
            payload = _http_json(url, timeout)
            if payload.get("code") != 0:
                raise RuntimeError("code=%s" % payload.get("code"))
            node = (payload.get("data") or {}).get(code) or {}
            rows = node.get(per) or []
            if not rows:
                raise RuntimeError("无 %s 字段（可用 %s）" % (per, list(node)[:6]))
            return _minute_bars(rows, limit)
        except Exception as e:
            errors.append("腾讯:%s:%s" % (type(e).__name__, str(e)[:60]))

    query = {"secid": _secid(code), "fields1": "f1,f2,f3,f4,f5,f6",
             "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
             "klt": str(MINUTE_KLT[per]), "fqt": "1", "beg": "0",
             "end": "20500101", "lmt": str(max(limit, 320))}
    for _ in range(max(1, retries + 1)):
        try:
            payload = _http_json(_EM_API + "?" + urllib.parse.urlencode(query), timeout)
            dat = payload.get("data") or {}
            rows = [x.split(",") for x in (dat.get("klines") or [])]
            if not rows:
                raise RuntimeError("klines 为空")
            return _minute_bars(rows, limit)
        except Exception as e:
            errors.append("东财:%s:%s" % (type(e).__name__, str(e)[:60]))
    raise RuntimeError("分钟 K 线抓取失败（%s）：%s" % (per, " | ".join(errors)))


# --------------------------------------------------------------------------- #
# 分钟级长历史（v2.16.0）
#
# 背景与可行性（实测，2026-11）：
#   * 腾讯 mkline 单次硬上限 640 根；limit>=1000 反而回落到 320；不支持日期分段。
#   * 东财 push2his 分钟线：m1 通常仅 240 根（当日）、m5 可达 1500+ 根、
#     m30 约 256 根；请求超大 lmt 或跨度过大的 beg/end 会被断连。
#   结论：**没有任何单一接口能一次返回很长的分钟历史**。因此采用两条真实路径：
#     1) 每次调用做「腾讯 + 东财多源并集」，取两源时间戳之并集（天然更深）；
#     2) 每次刷新把本批结果与 queries/ 里既有历史按时间戳合并、增量累积，
#        使历史随刷新次数单调变长；上限 MIN_HISTORY_TARGET 防止内存/加载膨胀。
#   绝不插值、补点或用日线合成分钟线；取不到就更短并如实标注。
# --------------------------------------------------------------------------- #

# 各周期期望累积上限（根）——取可行且不过度拖慢加载的保守值。
# m1：约 5 个交易日×240；m5：约 25 个交易日×48；m30：约 120 个交易日×8。
MIN_HISTORY_TARGET = {"m1": 1200, "m5": 1280, "m15": 1200,
                      "m30": 1040, "m60": 960}


def merge_minute_bars(existing, incoming, cap=0) -> list[Bar]:
    """按时间戳合并「旧缓存 + 新抓取」的分钟 K 线（纯函数，绝不虚构数据）。

    规则：
      - 键为 Bar.date（形如 '2026-11-10 13:56'）；同一时间戳以 incoming 为准
        （新抓取的复权值更新），existing 中更早的历史保留；
      - 时间严格升序，重建 idx；两个输入都不修改（返回新对象）；
      - cap>0 时只保留最新 cap 根，避免无限累积拖慢加载与结构计算。

    供刷新落盘与离线缓存读取共用：重复调用幂等。
    """
    merged: dict[str, Bar] = {}
    for b in (existing or []):
        try:
            key = str(b.date).strip()
            if key:
                merged[key] = b
        except Exception:
            continue
    for b in (incoming or []):
        try:
            key = str(b.date).strip()
            if key:
                merged[key] = b
        except Exception:
            continue
    if not merged:
        return []
    keys = sorted(merged)
    if cap > 0 and len(keys) > cap:
        keys = keys[-cap:]
    # 克隆后再重建 idx，绝不修改调用方传入的 Bar 对象（纯函数契约）。
    return [replace(merged[k], idx=i) for i, k in enumerate(keys)]


def fetch_minute_history(code: str, period: str = "m30",
                         target: int = 0, timeout: float = 10.0,
                         retries: int = 1) -> tuple[list[Bar], dict]:
    """抓取「尽量长」的分钟 K 线历史：腾讯 + 东财 两源真实并集。

    与 fetch_minute_kline 的区别：本函数不把结果截断到单次 limit，而是把两个
    数据源各自能返回的全部真实 K 线按时间戳取并集后返回，从而突破单源上限。

    返回 (bars, meta)：
      - bars：时间升序的 list[Bar]，只含两源真实取到的点，无插值无伪造；
      - meta：{ok, sources:[...], counts:{源:根数}, merged, span:[首,末], errors:[...]}
        —— 供刷新报告 / 自检 / 独立校验读取，明确标注每源贡献与降级。

    两源全部失败时抛 RuntimeError（由调用方决定保留旧缓存，绝不伪装本次结果）。
    """
    code = code.strip().lower()
    per = period.strip().lower()
    if per not in MINUTE_KLT:
        raise ValueError("不支持的分钟周期：%s（可用 %s）" %
                         (period, "/".join(MINUTE_KLT)))
    target = int(target) if target and int(target) > 0 else MIN_HISTORY_TARGET.get(per, 640)
    pools: list[tuple[str, list[Bar]]] = []
    errors: list[str] = []

    # --- 源 1：腾讯 mkline（前复权，单次 640 根为该接口实测有效上限）---
    try:
        param = "%s,%s,,%d" % (code, per, 640)
        url = _MIN_API + "?" + urllib.parse.urlencode({"param": param})
        payload = _http_json(url, timeout)
        node = (payload.get("data") or {}).get(code) or {}
        rows = node.get(per) or []
        if not rows:
            raise RuntimeError("无 %s 字段" % per)
        tx = _minute_bars(rows, 0)
        if tx:
            pools.append(("腾讯", tx))
    except Exception as e:
        errors.append("腾讯:%s:%s" % (type(e).__name__, str(e)[:70]))

    # --- 源 2：东财 push2his（前复权 fqt=1，lmt 保守取 1500 防断连）---
    # m5 实测可达 1536 根、显著深于腾讯；m1/m30 东财较浅但可作独立交叉来源。
    q = {"secid": _secid(code), "fields1": "f1,f2,f3,f4,f5,f6",
         "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
         "klt": str(MINUTE_KLT[per]), "fqt": "1", "beg": "0",
         "end": "20500101", "lmt": "1500"}
    em = []
    # 东财只负责「加深」，腾讯已保底；用更短超时避免拖慢切周期的加载体验。
    em_timeout = min(timeout, 6.0)
    for _ in range(max(1, retries)):
        try:
            payload = _http_json(_EM_API + "?" + urllib.parse.urlencode(q), em_timeout)
            rows = [x.split(",") for x in
                    ((payload.get("data") or {}).get("klines") or [])]
            em = _minute_bars(rows, 0)
            if em:
                pools.append(("东财", em))
            break
        except Exception as e:
            errors.append("东财:%s:%s" % (type(e).__name__, str(e)[:70]))

    if not pools:
        raise RuntimeError("%s 长历史抓取失败（两源均无数据）：%s" %
                           (per, " | ".join(errors)))

    # 逐源并入：先并入的作为底，后并入的同键覆盖；腾讯优先并入（其口径与日线一致），
    # 东财后并入补充腾讯没有的更早时间戳。最后再缩到 target 上限。
    merged: list[Bar] = []
    for _src, seq in pools:
        merged = merge_minute_bars(merged, seq, 0)
    merged = merge_minute_bars(merged, [], target)
    meta = {
        "ok": True,
        "sources": [s for s, _ in pools],
        "counts": {s: len(v) for s, v in pools},
        "merged": len(merged),
        "span": [merged[0].date, merged[-1].date] if merged else ["", ""],
        "errors": errors,
        "target": target,
        "degraded": (len(pools) < 2),
    }
    return merged, meta


# --------------------------------------------------------------------------- #
# 当日分时（v2.6.0）
#
# 腾讯 minute/query 返回最近一个交易日的逐分钟价格点：
#   "0930 3611.54 4320688 5433472579.20"
#   = [HHMM, 该分钟价格, 当日累计成交量(手), 当日累计成交额(元)]
#
# 【真实口径声明】分时接口只给「每分钟一个价格点」，不提供真实分钟 OHLC。
# 因此构造 Bar 时：开 = 上一分钟价格（首根用自身价格），收 = 该分钟价格，
# 高/低 = 开收两点极值，量/额 = 相邻累计值之差（负值钳为 0）。
# 这是价格点序列的 K 线化表达，不等同于交易所分钟 K 线，界面与导出均须标注。
# 非交易时段接口会返回最近一个交易日的数据，date 字段如实返回，不伪装成「今日」。
# --------------------------------------------------------------------------- #
_INTRADAY_API = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"


def fetch_intraday(code: str, timeout: float = 8.0, retries: int = 1) -> dict:
    """抓取最近交易日的真实分时价格点，返回结构化 dict（失败不抛、绝不编数）。

    返回字段：
      ok / bars(list[Bar]) / date(YYYY-MM-DD) / points / last_time / last_price /
      cum_volume / cum_amount / source / stale(非今日) / error
    """
    code = (code or "").strip().lower()
    out = {"ok": False, "bars": [], "date": "", "points": 0,
           "last_time": "", "last_price": 0.0, "cum_volume": 0.0,
           "cum_amount": 0.0, "source": "腾讯分时 minute/query",
           "stale": False, "error": ""}
    if not code:
        out["error"] = "标的代码为空"
        return out
    errors = []
    for _ in range(max(1, retries + 1)):
        try:
            url = _INTRADAY_API + "?" + urllib.parse.urlencode({"code": code})
            payload = _http_json(url, timeout)
            if payload.get("code") != 0:
                raise RuntimeError("接口 code=%s" % payload.get("code"))
            node = ((payload.get("data") or {}).get(code) or {}).get("data") or {}
            rows = node.get("data") or []
            if not rows:
                raise RuntimeError("分时数据为空")
            raw_date = str(node.get("date") or "")
            if len(raw_date) == 8 and raw_date.isdigit():
                day = "%s-%s-%s" % (raw_date[:4], raw_date[4:6], raw_date[6:8])
            else:
                day = raw_date[:10]
            if len(day) != 10:
                raise RuntimeError("分时日期非法 %r" % raw_date)

            bars, prev_close, pv, pa = [], None, 0.0, 0.0
            last_price, last_time = 0.0, ""
            for line in rows:
                parts = str(line).split()
                if len(parts) < 3:
                    continue
                hhmm = parts[0].strip()
                if len(hhmm) != 4 or not hhmm.isdigit():
                    continue
                try:
                    price = float(parts[1])
                    cv = float(parts[2]) if len(parts) > 2 else 0.0
                    ca = float(parts[3]) if len(parts) > 3 else 0.0
                except (ValueError, TypeError):
                    continue
                if price <= 0 or not math.isfinite(price):
                    continue
                o = prev_close if prev_close is not None else price
                v = max(0.0, cv - pv)
                a = max(0.0, ca - pa)
                bars.append(Bar(date="%s %s:%s" % (day, hhmm[:2], hhmm[2:]),
                                open=o, high=max(o, price), low=min(o, price),
                                close=price, volume=v, amount=a))
                prev_close, pv, pa = price, cv, ca
                last_price, last_time = price, "%s:%s" % (hhmm[:2], hhmm[2:])
            if len(bars) < 2:
                raise RuntimeError("有效分时点不足 2 个")
            bars = validate_bars(bars, strict=False)
            today = datetime.date.today().isoformat()
            out.update({
                "ok": True, "bars": bars, "date": day, "points": len(bars),
                "last_time": last_time, "last_price": last_price,
                "cum_volume": pv, "cum_amount": pa,
                "stale": day != today, "error": "",
            })
            return out
        except Exception as e:
            errors.append("%s:%s" % (type(e).__name__, str(e)[:90]))
    out["error"] = "分时抓取失败：" + " | ".join(errors)
    return out


def fetch_name(code: str, timeout: float = 5.0, retries: int = 1) -> str:
    """查询任意 A 股/指数的中文简称（用于池外标的展示）。

    腾讯行情快照接口返回 GBK 文本：
        v_sz002230="51~科大讯飞~002230~37.96~...";
    第 2 段即简称。**名称只是展示信息**：超时/失败一律回退为代码本身，
    绝不因为取名失败而阻断 K 线抓取与结构分析。
    """
    code = code.strip().lower()
    if not code:
        return code
    if code in _NAME_CACHE:
        return _NAME_CACHE[code]
    for _ in range(max(1, retries + 1)):
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            req = urllib.request.Request(_QUOTE_API + urllib.parse.quote(code),
                                         headers={"User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                text = resp.read().decode("gbk", "ignore")
            parts = text.split("~")
            name = parts[1].strip() if len(parts) > 1 else ""
            if name and len(name) <= 20 and not name.isdigit():
                _NAME_CACHE[code] = name
                return name
        except Exception:
            continue
    _NAME_CACHE[code] = code
    return code


# --------------------------------------------------------------------------- #
# 落盘 / 读取
# --------------------------------------------------------------------------- #
def save_csv(path: str, bars: Iterable[Bar]) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for b in bars:
            w.writerow(b.as_row())
    return path


def load_csv(path: str) -> list[Bar]:
    bars: list[Bar] = []
    with open(path, "r", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            bars.append(Bar(
                date=str(r["date"]).strip(),
                open=float(r["open"]), high=float(r["high"]),
                low=float(r["low"]), close=float(r["close"]),
                volume=float(r.get("volume") or 0),
                amount=float(r.get("amount") or 0),
                turnover=float(r.get("turnover") or 0),
            ))
    return validate_bars(bars)


# --------------------------------------------------------------------------- #
# K 线增量保存（v2.17.0）
#
# 目标：自动更新每次完成后「立即增量保存」，只持久化新增或发生变化的数据，
#       避免重复写入与全量覆盖，且保存结果可被后续调用恢复 / 离线使用。
#
# 语义：
#   - 以 date 为主键（分钟线形如 'YYYY-MM-DD HH:MM'，日线 'YYYY-MM-DD'）。
#   - 新增：date 不在旧文件 -> 写入。
#   - 变化：date 相同但 OHLC/量/额/换手任一不同 -> 用新值覆盖写入（复权修正场景）。
#   - 不变：全部字段一致 -> 不写。
#   - 旧文件里存在、新数据里没有的历史 -> 一律保留（绝不因刷新丢失历史）。
#   - 若新旧完全一致 -> 返回 written=False，磁盘零写入、mtime 不变。
#   - 若变化仅为「在末尾追加更新的时间戳」-> 采用 append 模式，只追加尾部新行；
#     若中间历史值被修正（复权）-> 回退全量原子重写（临时文件 + os.replace）。
#   - 旧版本数据兼容：缺列（volume/amount/turnover）按 0 处理（load_csv 已兼容），
#     文件不存在时按空处理；脏数据行由 load_csv/validate_bars 过滤。
#   - 绝不插值 / 补点 / 伪造；返回结构化证据供自检与离线恢复读取。
# --------------------------------------------------------------------------- #

def bar_signature(b: Bar) -> tuple:
    """一根 K 线的可比较签名（不含 idx；idx 由位置决定，不是数据本身）。"""
    return (str(b.date).strip(),
            round(float(b.open), 6), round(float(b.high), 6),
            round(float(b.low), 6), round(float(b.close), 6),
            round(float(b.volume), 4), round(float(b.amount), 4),
            round(float(b.turnover), 6))


def diff_bars(existing, incoming) -> dict:
    """按 date 比对新旧 K 线，返回增量结论（纯函数，不改入参）。

    返回 dict：
      {added:[Bar], changed:[Bar], unchanged:int, kept:int,
       merged:[Bar], added_dates:[str], changed_dates:[str]}
        - added   : 新数据里旧文件没有的时间戳
        - changed : 时间戳相同但字段值不同的（新值覆盖）
        - unchanged: 时间戳与字段值都相同的根数
        - kept    : 旧文件里有、新数据里没有而被保留的历史根数
        - merged  : 合并后的完整升序序列（供落盘 / 恢复）
    """
    old_map: dict[str, Bar] = {}
    for b in (existing or []):
        try:
            k = str(b.date).strip()
            if k:
                old_map[k] = b
        except Exception:
            continue
    new_map: dict[str, Bar] = {}
    for b in (incoming or []):
        try:
            k = str(b.date).strip()
            if k:
                new_map[k] = b
        except Exception:
            continue

    added, changed = [], []
    unchanged = 0
    for k, nb in new_map.items():
        ob = old_map.get(k)
        if ob is None:
            added.append(nb)
        elif bar_signature(ob) != bar_signature(nb):
            changed.append(nb)
        else:
            unchanged += 1
    kept = sum(1 for k in old_map if k not in new_map)

    # 合并：旧历史全保留，新数据按 date 覆盖/新增，升序重建 idx（纯函数）
    final_map = dict(old_map)
    final_map.update(new_map)
    keys = sorted(final_map) if final_map else []
    merged = [replace(final_map[k], idx=i) for i, k in enumerate(keys)]
    return {
        "added": sorted(added, key=lambda b: str(b.date)),
        "changed": sorted(changed, key=lambda b: str(b.date)),
        "unchanged": unchanged,
        "kept": kept,
        "merged": merged,
        "added_dates": sorted(str(b.date) for b in added),
        "changed_dates": sorted(str(b.date) for b in changed),
    }


def incremental_save_csv(path: str, incoming, cap: int = 0) -> dict:
    """把新抓取的 K 线增量写入 CSV 缓存（原子、幂等、可恢复）。

    参数：
      path     : 目标 CSV（queries/ 缓存，绝不写 data/ 内置数据集由调用方保证）
      incoming : 本批新数据 list[Bar]（不修改入参）
      cap      : >0 时合并结果仅保留最新 cap 根（截断只影响内存返回与落盘，
                 不会回写调用方的 Bar 对象）

    返回 dict（可 JSON 序列化，供刷新报告 / 自检 / 离线恢复读取）：
      {ok, path, mode, written, added, changed, unchanged, kept, total,
       before, after, truncated, reason, error}
      - mode   : 'append' | 'rewrite' | 'none'
      - written: 本函数是否真正写了磁盘（False 表示无变化，零写入）
      - before / after : 落盘前 / 后文件根数
    """
    out = {"ok": False, "path": os.path.basename(path or ""), "mode": "none",
           "written": False, "added": 0, "changed": 0, "unchanged": 0,
           "kept": 0, "total": 0, "before": 0, "after": 0,
           "truncated": 0, "reason": "", "error": ""}
    try:
        existing = []
        if os.path.exists(path):
            try:
                existing = load_csv(path)
            except Exception as e:
                out["error"] = "旧缓存读取失败，改为全量重写：%s" % str(e)[:80]
                existing = []
        out["before"] = len(existing)
        inc = list(incoming or [])
        out["total"] = len(inc)
        if not inc and not existing:
            out["reason"] = "新旧均无数据，跳过写入"
            out["ok"] = True
            return out

        d = diff_bars(existing, inc)
        out["added"] = len(d["added"])
        out["changed"] = len(d["changed"])
        out["unchanged"] = d["unchanged"]
        out["kept"] = d["kept"]

        merged = d["merged"]
        if cap > 0 and len(merged) > cap:
            merged = merged[-cap:]
            out["truncated"] = len(d["merged"]) - len(merged)
        out["after"] = len(merged)

        if not d["added"] and not d["changed"] and not out["truncated"]:
            out["mode"] = "none"
            out["ok"] = True
            out["reason"] = "无新增 / 变化，磁盘零写入（保留原文件与 mtime）"
            return out

        # 降级保护：合并后不应比旧缓存短（除非显式 cap 截断）。
        if not out["truncated"] and existing and len(merged) < len(existing):
            out["mode"] = "none"
            out["reason"] = "降级保护：合并后 %d 根 < 旧 %d 根，拒写" % (
                len(merged), len(existing))
            out["ok"] = False
            return out

        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)

        # 纯尾部追加（无中间值修正 / 无截断 / 旧文件存在）-> 只追加新行，不全量覆盖。
        pure_append = (
            existing and not d["changed"] and not out["truncated"]
            and len(d["added"]) > 0
            and all(str(b.date).strip() > str(existing[-1].date).strip()
                    for b in d["added"])
        )
        if pure_append:
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                for b in d["added"]:
                    w.writerow(b.as_row())
            out["mode"] = "append"
        else:
            # 有复权修正 / 首次落盘 / 截断 -> 全量原子重写，避免半写损坏。
            tmp = path + ".tmp"
            with open(tmp, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(CSV_HEADER)
                for b in merged:
                    w.writerow(b.as_row())
            os.replace(tmp, path)
            out["mode"] = "rewrite"
        out["written"] = True
        out["ok"] = True
        out["reason"] = ("追加 %d 根尾部新数据" % len(d["added"])
                         if pure_append else
                         "增量重写：新增 %d / 变化 %d / 保留 %d / 截断 %d" %
                         (len(d["added"]), len(d["changed"]),
                          d["kept"], out["truncated"]))
    except Exception as e:
        out["error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
        out["ok"] = False
    return out


def save_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=str)
    return path


def load_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- #
# 校验 / 清洗
# --------------------------------------------------------------------------- #
def validate_bars(bars: Iterable[Bar], strict: bool = True) -> list[Bar]:
    """排序、去重、重建 idx，并校验 OHLC 约束。

    若 strict=False，遇到非法记录直接剔除而不是抛错；
    任何情况下都保证：日期严格升序、high >= max(open,close)、low <= min(open,close)。
    """
    out: list[Bar] = []
    seen: set[str] = set()
    for b in sorted(bars, key=lambda x: x.date):
        if b.date in seen:
            continue
        o, h, l, c = b.open, b.high, b.low, b.close
        if min(o, h, l, c) <= 0 or h < l or h < max(o, c) or l > min(o, c):
            if strict:
                raise ValueError(f"非法 K 线 {b.date}: O={o} H={h} L={l} C={c}")
            continue
        seen.add(b.date)
        b.high, b.low = max(o, c, h), min(o, c, h, l)
        b.idx = len(out)
        out.append(b)
    if not out:
        raise ValueError("K 线序列为空")
    return out


# --------------------------------------------------------------------------- #
# 周期合成（多级别 / 区间套）
# --------------------------------------------------------------------------- #
def _iso_week(d: str) -> str:
    import datetime
    y, m, dd = (int(x) for x in d[:10].split("-"))
    dt = datetime.date(y, m, dd)
    iso = dt.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def resample_weekly(bars: list[Bar]) -> list[Bar]:
    """日线 -> 周线（按 ISO 周聚合）。用于高一级别结构对照。"""
    buckets: dict[str, list[Bar]] = {}
    for b in bars:
        buckets.setdefault(_iso_week(b.date), []).append(b)
    out: list[Bar] = []
    for wk in sorted(buckets):
        g = buckets[wk]
        out.append(Bar(
            date=g[-1].date, open=g[0].open,
            high=max(x.high for x in g), low=min(x.low for x in g),
            close=g[-1].close, volume=sum(x.volume for x in g),
            amount=sum(x.amount for x in g), turnover=sum(x.turnover for x in g),
        ))
    for i, b in enumerate(out):
        b.idx = i
    return out


def dataset_manifest(data_dir: str) -> dict:
    """扫描数据集目录，生成清单（代码、根数、起止日期）。"""
    items = []
    for fn in sorted(os.listdir(data_dir)):
        if not fn.lower().endswith(".csv"):
            continue
        try:
            bs = load_csv(os.path.join(data_dir, fn))
        except Exception:
            continue
        items.append({"code": os.path.splitext(fn)[0], "file": fn,
                      "bars": len(bs), "start": bs[0].date, "end": bs[-1].date})
    return {"count": len(items), "items": items}
