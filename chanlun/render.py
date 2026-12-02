# -*- coding: utf-8 -*-
"""
render.py —— 离线自包含 HTML 图文研判面板

设计约束（刻意与"依赖 CDN 的前端图表"区分）：
  * 单文件、零网络依赖、双击即可打开，可微信/邮件转发
  * K 线、笔、线段、中枢、分型、买卖点、成交量、MACD 全部用手写 SVG 绘制
  * 不加载 ECharts / 不执行任何远程脚本，避免内网、断网、CDN 失效时白屏
  * 图层开关用极少量内联 JS，仅控制 <g> 的 display

配色遵循 A 股习惯：上涨/阳线/买点 = 红，下跌/阴线/卖点 = 绿。
"""
from __future__ import annotations

import html
import os
from typing import Sequence

from .analyzer import AnalysisResult

__all__ = ["render_html", "render_index"]

UP = "#d94a4a"      # 红：涨 / 买点
DOWN = "#2f9e6e"    # 绿：跌 / 卖点
INK = "#2b2b2b"
MUTED = "#8a8a8a"
GRID = "#ece7e3"
BLUE = "#3a6ea5"
ORANGE = "#e08b2c"
PURPLE = "#7956a8"


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _fmt(v: float) -> str:
    return f"{v:.2f}"


def render_html(r: AnalysisResult, path: str, multi: dict | None = None) -> str:
    """把一次分析结果渲染成单文件 HTML。返回落盘路径。"""
    bars, n = r.bars, len(r.bars)
    W, H = 1240, 790
    L, R = 62, 22
    PW = W - L - R
    TOP, PH = 46, 400           # 主图
    VY, VH = 486, 88            # 成交量
    MY, MH = 614, 132           # MACD

    prices = [b.high for b in bars] + [b.low for b in bars]
    pmax, pmin = max(prices), min(prices)
    pad = (pmax - pmin) * 0.06 or 1.0
    pmax, pmin = pmax + pad, pmin - pad

    def X(i: int) -> float:
        return L + (i * PW / max(1, n - 1))

    def Y(p: float) -> float:
        return TOP + (pmax - p) / (pmax - pmin) * PH

    step = PW / max(1, n - 1)
    bw = max(1.4, min(7.0, step * 0.62))

    # ---------------- 主图：网格 / 蜡烛 / 均线 ----------------
    main: list[str] = []
    for k in range(6):
        p = pmin + (pmax - pmin) * k / 5
        y = Y(p)
        main.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W-R}" y2="{y:.1f}" '
                    f'stroke="{GRID}" stroke-width="1"/>')
        main.append(f'<text x="{L-8}" y="{y+4:.1f}" text-anchor="end" '
                    f'font-size="11" fill="{MUTED}">{_fmt(p)}</text>')

    candles: list[str] = []
    for b in bars:
        x = X(b.idx)
        col = UP if b.is_up else DOWN
        yh, yl = Y(b.high), Y(b.low)
        yo, yc = Y(b.open), Y(b.close)
        candles.append(
            f'<g><title>{_e(b.date)} 开{_fmt(b.open)} 高{_fmt(b.high)} '
            f'低{_fmt(b.low)} 收{_fmt(b.close)} 量{int(b.volume)}</title>'
            f'<line x1="{x:.1f}" y1="{yh:.1f}" x2="{x:.1f}" y2="{yl:.1f}" '
            f'stroke="{col}" stroke-width="1"/>'
            f'<rect x="{x-bw/2:.1f}" y="{min(yo,yc):.1f}" width="{bw:.1f}" '
            f'height="{max(1.0,abs(yo-yc)):.1f}" fill="{col if b.is_up else col}" '
            f'opacity="{1 if b.is_up else 0.85}"/></g>')

    ma_layers: list[str] = []
    for key, color in (("ma20", ORANGE), ("ma60", PURPLE), ("ma5", "#9aa7b4")):
        vals = r.mas.get(key) or []
        pts = [f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(vals) if v is not None]
        if len(pts) > 1:
            ma_layers.append(f'<polyline points="{" ".join(pts)}" fill="none" '
                             f'stroke="{color}" stroke-width="1.4" opacity="0.85"/>')

    # ---------------- 缠论结构层 ----------------
    fx_layer: list[str] = []
    for f in r.fractals:
        x, y = X(f.idx), Y(f.value)
        if f.kind == "top":
            fx_layer.append(f'<path d="M{x:.1f},{y-9:.1f} l-4,-7 l8,0 z" fill="{DOWN}"/>')
        else:
            fx_layer.append(f'<path d="M{x:.1f},{y+9:.1f} l-4,7 l8,0 z" fill="{UP}"/>')

    pen_layer: list[str] = []
    pts = []
    for p in r.strokes:
        if not pts:
            pts.append(f"{X(p.start_idx):.1f},{Y(p.start.value):.1f}")
        pts.append(f"{X(p.end_idx):.1f},{Y(p.end.value):.1f}")
    if pts:
        pen_layer.append(f'<polyline points="{" ".join(pts)}" fill="none" '
                         f'stroke="{BLUE}" stroke-width="1.7" opacity="0.9"/>')

    seg_layer: list[str] = []
    for s in r.segments:
        seg_layer.append(
            f'<g><title>线段 {_e(r.bars[s.start_idx].date)}~{_e(r.bars[s.end_idx].date)} '
            f'{"未确认" if not s.is_final else "已确认"}</title>'
            f'<line x1="{X(s.start_idx):.1f}" y1="{Y(s.start.value):.1f}" '
            f'x2="{X(s.end_idx):.1f}" y2="{Y(s.end.value):.1f}" '
            f'stroke="{PURPLE}" stroke-width="3.2" opacity="0.9"/></g>')

    center_layer: list[str] = []
    for i, c in enumerate(r.centers):
        x1, x2 = X(c.start_idx), X(c.end_idx)
        y1, y2 = Y(c.zg), Y(c.zd)
        center_layer.append(
            f'<g><title>中枢{i+1} ZD={_fmt(c.zd)} ZG={_fmt(c.zg)} '
            f'{c.count}段 {"已升级" if c.upgraded else ""}</title>'
            f'<rect x="{x1:.1f}" y="{y1:.1f}" width="{max(3,x2-x1):.1f}" '
            f'height="{max(3,y2-y1):.1f}" fill="{ORANGE}" fill-opacity="0.13" '
            f'stroke="{ORANGE}" stroke-width="1.3" stroke-dasharray="4,3"/>'
            f'<text x="{(x1+x2)/2:.1f}" y="{y1-4:.1f}" text-anchor="middle" '
            f'font-size="10" fill="{ORANGE}">Z{i+1}</text></g>')

    sig_layer: list[str] = []
    for s in r.signals:
        x, y = X(s.idx), Y(s.price)
        col = UP if s.kind.startswith("B") else DOWN
        dy = -16 if s.kind.startswith("B") else 22
        sig_layer.append(
            f'<g><title>{_e(s.kind)} {_e(s.date)} 价{_fmt(s.price)} '
            f'滞后{s.lag_bars}根 {_e(s.reason)}</title>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{col}" '
            f'stroke="#fff" stroke-width="1.5"/>'
            f'<text x="{x:.1f}" y="{y+dy:.1f}" text-anchor="middle" '
            f'font-size="11" font-weight="700" fill="{col}">{_e(s.kind)}</text></g>')

    # ---------------- 成交量 ----------------
    vol_layer: list[str] = []
    vmax = max((b.volume for b in bars), default=1) or 1
    for b in bars:
        h = b.volume / vmax * VH
        vol_layer.append(f'<rect x="{X(b.idx)-bw/2:.1f}" y="{VY+VH-h:.1f}" '
                         f'width="{bw:.1f}" height="{h:.1f}" '
                         f'fill="{UP if b.is_up else DOWN}" opacity="0.65"/>')

    # ---------------- MACD ----------------
    mac_layer: list[str] = []
    hist, dif, dea = r.m["hist"], r.m["dif"], r.m["dea"]
    mmax = max([abs(x) for x in hist + dif + dea] + [0.001]) * 1.15
    mid = MY + MH / 2

    def MYv(v: float) -> float:
        return mid - v / mmax * (MH / 2)

    for i, h in enumerate(hist):
        y0, y1 = MYv(0), MYv(h)
        mac_layer.append(f'<rect x="{X(i)-bw/2:.1f}" y="{min(y0,y1):.1f}" '
                         f'width="{bw:.1f}" height="{max(0.6,abs(y1-y0)):.1f}" '
                         f'fill="{UP if h >= 0 else DOWN}" opacity="0.8"/>')
    for series, color in ((dif, BLUE), (dea, ORANGE)):
        p = " ".join(f"{X(i):.1f},{MYv(v):.1f}" for i, v in enumerate(series))
        mac_layer.append(f'<polyline points="{p}" fill="none" stroke="{color}" '
                         f'stroke-width="1.2" opacity="0.9"/>')

    # ---------------- 时间轴 ----------------
    axis: list[str] = []
    for k in range(0, n, max(1, n // 8)):
        axis.append(f'<text x="{X(k):.1f}" y="{MY+MH+20:.1f}" text-anchor="middle" '
                    f'font-size="10" fill="{MUTED}">{_e(bars[k].date[2:])}</text>')

    svg = f'''<svg viewBox="0 0 {W} {H}" width="100%" preserveAspectRatio="xMidYMid meet"
      style="background:#fff;border-radius:10px" xmlns="http://www.w3.org/2000/svg">
  <rect x="0" y="0" width="{W}" height="{H}" fill="#fff"/>
  <text x="{L}" y="26" font-size="13" fill="{INK}" font-weight="700">
    {_e(r.name)} {_e(r.code)} · {_e(r.level)} · {_e(r.bars[0].date)} ~ {_e(r.bars[-1].date)}</text>
  <text x="{W-R}" y="26" text-anchor="end" font-size="11" fill="{MUTED}">
    红涨绿跌｜鼠标悬停查看明细</text>
  <g id="ly-grid">{''.join(main)}</g>
  <g id="ly-ma">{''.join(ma_layers)}</g>
  <g id="ly-candle">{''.join(candles)}</g>
  <g id="ly-center">{''.join(center_layer)}</g>
  <g id="ly-seg">{''.join(seg_layer)}</g>
  <g id="ly-pen">{''.join(pen_layer)}</g>
  <g id="ly-fx">{''.join(fx_layer)}</g>
  <g id="ly-sig">{''.join(sig_layer)}</g>
  <line x1="{L}" y1="{VY+VH}" x2="{W-R}" y2="{VY+VH}" stroke="{GRID}"/>
  <g id="ly-vol">{''.join(vol_layer)}</g>
  <line x1="{L}" y1="{mid:.1f}" x2="{W-R}" y2="{mid:.1f}" stroke="{GRID}"/>
  <g id="ly-macd">{''.join(mac_layer)}</g>
  {''.join(axis)}
  <text x="{L}" y="{VY-6}" font-size="11" fill="{MUTED}">成交量</text>
  <text x="{L}" y="{MY-6}" font-size="11" fill="{MUTED}">MACD(12,26,9)　柱=2×(DIF−DEA)</text>
</svg>'''

    # ---------------- 报告区 ----------------
    s = r.summary()
    integ = r.integrity
    last_c = r.centers[-1] if r.centers else None
    multi_txt = ""
    if multi:
        multi_txt = (f'<div class="card"><h2>多级别对照（区间套）</h2>'
                     f'<p>日线：<b>{_e(multi["day"].trend)}</b>（{len(multi["day"].centers)} 个中枢）　'
                     f'周线：<b>{_e(multi["week"].trend)}</b>（{len(multi["week"].centers)} 个中枢）　'
                     f'→ <b>{_e(multi["resonance"])}</b></p>'
                     f'<p class="muted">周线由同一份日线按 ISO 周合成，使用完全相同的算法与参数，'
                     f'不引入另一套口径。</p></div>')

    ctr_rows = "".join(
        f'<tr><td>Z{i+1}</td><td>{_fmt(c.zd)}</td><td>{_fmt(c.zg)}</td>'
        f'<td>{c.count}</td><td>{"是" if c.upgraded else "否"}</td>'
        f'<td>{_e(c.start_date)} ~ {_e(c.end_date)}</td></tr>'
        for i, c in enumerate(r.centers)) or '<tr><td colspan="6">无中枢</td></tr>'
    sig_rows = "".join(
        f'<tr><td><b style="color:{UP if x.kind.startswith("B") else DOWN}">'
        f'{_e(x.kind)}</b></td><td>{_e(x.date)}</td><td>{_fmt(x.price)}</td>'
        f'<td>{x.lag_bars}</td><td>{"可近似实时" if x.realtime else "事后确认"}</td>'
        f'<td class="small">{_e(x.reason)}</td></tr>'
        for x in r.signals) or '<tr><td colspan="6">本次区间未出现合规买卖点</td></tr>'
    div_parts: list[str] = []
    for d in r.divergences:
        verdict = (f'<b style="color:{UP}">成立</b>' if d.result.divergent
                   else "不成立")
        div_parts.append(
            f'<tr><td>Z{d.center_index+1}</td>'
            f'<td>{"↑" if d.direction == 1 else "↓"}</td>'
            f'<td>{_e(d.front_date)}</td><td>{_e(d.back_date)}</td>'
            f'<td>{d.result.area_ratio:.2f}</td><td>{verdict}</td>'
            f'<td class="small">{_e(d.result.reason)}</td></tr>')
    div_rows = "".join(div_parts) or '<tr><td colspan="7">无可比较的进入/离开段</td></tr>'
    chk_rows = "".join(
        f'<tr><td>{"✔" if c["ok"] else "✘"}</td><td>{_e(c["name"])}</td>'
        f'<td class="small">{_e(c["detail"])}</td></tr>' for c in integ["checks"])

    last_c_txt = (f'ZD {_fmt(last_c.zd)} ~ ZG {_fmt(last_c.zg)}（{last_c.count} 段'
                  f'{"，已升级" if last_c.upgraded else ""}）' if last_c else "无")
    badge = "#2f9e6e" if integ["passed"] else "#d94a4a"

    doc = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(r.name)} · 缠论结构化分析 · ChanLunStudio</title>
<style>
:root{{--bg:#f7f5f3;--card:#fff;--ink:#2b2b2b;--muted:#8a8a8a;--line:#ece7e3}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);
 font-family:"Songti SC","SimSun",-apple-system,"Segoe UI",sans-serif;line-height:1.7}}
.wrap{{max-width:1300px;margin:0 auto;padding:22px}}
.head{{background:linear-gradient(135deg,#8c2f2f,#b8533f);color:#fff;border-radius:14px;
 padding:22px 26px;box-shadow:0 6px 20px rgba(120,50,40,.18)}}
.head h1{{margin:0 0 6px;font-size:24px}} .head p{{margin:2px 0;opacity:.92;font-size:13px}}
.card{{background:var(--card);border-radius:12px;padding:18px 22px;margin:16px 0;
 box-shadow:0 2px 10px rgba(80,60,50,.07)}}
.card h2{{font-size:17px;margin:0 0 12px;padding-left:10px;border-left:4px solid #b8533f}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}}
.kpi{{background:#fbf9f7;border:1px solid var(--line);border-radius:9px;padding:10px 12px}}
.kpi .v{{font-size:20px;font-weight:700}} .kpi .l{{font-size:11px;color:var(--muted)}}
.concl{{font-size:16px;background:#fff8f2;border-left:4px solid #e08b2c;
 padding:12px 16px;border-radius:6px;margin:10px 0}}
.toggles{{display:flex;flex-wrap:wrap;gap:12px;font-size:12px;margin-bottom:10px}}
.toggles label{{cursor:pointer;background:#fbf9f7;border:1px solid var(--line);
 padding:4px 10px;border-radius:20px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{padding:7px 9px;border-bottom:1px solid var(--line);text-align:left}}
th{{background:#faf7f4;font-weight:600;color:#5b5b5b}}
.small{{font-size:11.5px;color:var(--muted)}}
.muted{{color:var(--muted);font-size:12px}}
.badge{{display:inline-block;padding:2px 10px;border-radius:12px;color:#fff;
 background:{badge};font-size:12px}}
.foot{{font-size:11.5px;color:var(--muted);padding:16px 6px 30px}}
</style></head><body><div class="wrap">
<div class="head">
  <h1>{_e(r.name)}（{_e(r.code)}）· 缠论结构化分析面板</h1>
  <p>ChanLunStudio v1.0 ｜ 级别 {_e(r.level)} ｜ 数据 {_e(s["start"])} ~ {_e(s["end"])}，共 {s["bars"]} 根前复权 K 线</p>
  <p>参数指纹 <code>{_e(s["fingerprint"])}</code> ｜ 结构自检 <span class="badge">{'通过' if integ['passed'] else '未通过'} · {integ['passed_count']}/{integ['total']}</span></p>
</div>

<div class="card"><h2>核心结论（结构事实，非投资建议）</h2>
  <div class="concl">当前走势类型：<b>{_e(r.trend)}</b>。{_e(r.trend_detail)}。
  最近中枢：<b>{_e(last_c_txt)}</b>；本区间共识别 <b>{s["signals"]}</b> 个合规买卖点，
  其中第三类买卖点为结构破坏的确认点，第一类买卖点需事后确认（存在确认滞后）。</div>
  <div class="kpis">
    <div class="kpi"><div class="v">{s["merged_klines"]}</div><div class="l">合并K线（含包含处理）</div></div>
    <div class="kpi"><div class="v">{s["fractals"]}</div><div class="l">分型 顶{s["tops"]}/底{s["bottoms"]}</div></div>
    <div class="kpi"><div class="v">{s["strokes"]}</div><div class="l">笔</div></div>
    <div class="kpi"><div class="v">{s["segments"]}</div><div class="l">线段</div></div>
    <div class="kpi"><div class="v">{s["centers"]}</div><div class="l">中枢</div></div>
    <div class="kpi"><div class="v">{s["divergences"]}</div><div class="l">成立背驰</div></div>
    <div class="kpi"><div class="v">{s["signals"]}</div><div class="l">买卖点</div></div>
    <div class="kpi"><div class="v">{s["last_close"]}</div><div class="l">最新收盘</div></div>
  </div>
</div>

{multi_txt}

<div class="card"><h2>K 线 · 笔 · 线段 · 中枢 · 买卖点</h2>
  <div class="toggles">
    <label><input type="checkbox" checked onchange="tg('ly-candle',this.checked)">K线</label>
    <label><input type="checkbox" checked onchange="tg('ly-ma',this.checked)">均线 MA5/20/60</label>
    <label><input type="checkbox" checked onchange="tg('ly-fx',this.checked)">分型</label>
    <label><input type="checkbox" checked onchange="tg('ly-pen',this.checked)">笔</label>
    <label><input type="checkbox" checked onchange="tg('ly-seg',this.checked)">线段</label>
    <label><input type="checkbox" checked onchange="tg('ly-center',this.checked)">中枢</label>
    <label><input type="checkbox" checked onchange="tg('ly-sig',this.checked)">买卖点</label>
    <label><input type="checkbox" checked onchange="tg('ly-vol',this.checked)">成交量</label>
    <label><input type="checkbox" checked onchange="tg('ly-macd',this.checked)">MACD</label>
  </div>
  {svg}
  <p class="muted">图层说明：蓝色细线＝笔；紫色粗线＝线段（虚线框内的 Z1/Z2… 为中枢，
  橙色虚线框标出 ZD~ZG 区间）；红/绿三角＝顶/底分型；B 为买点、S 为卖点。
  所有标记位置均由算法给出，未做人工美化或后移。</p>
</div>

<div class="card"><h2>中枢明细</h2>
<table><thead><tr><th>编号</th><th>ZD</th><th>ZG</th><th>段数</th><th>9段升级</th><th>时间区间</th></tr></thead>
<tbody>{ctr_rows}</tbody></table></div>

<div class="card"><h2>买卖点明细（含确认滞后，杜绝把事后信号伪装成实时信号）</h2>
<table><thead><tr><th>类型</th><th>日期</th><th>价位</th><th>确认滞后(根)</th><th>实时性</th><th>结构依据</th></tr></thead>
<tbody>{sig_rows}</tbody></table></div>

<div class="card"><h2>背驰力度比较明细</h2>
<table><thead><tr><th>中枢</th><th>方向</th><th>进入段终点</th><th>离开段终点</th><th>面积比</th><th>结论</th><th>判定依据</th></tr></thead>
<tbody>{div_rows}</tbody></table>
<p class="muted">力度口径：优先比较段内同向 MACD 柱净面积；短段净面积为 0 时退化为区间内
|MACD柱| 总面积代理，并在依据中标注。背驰成立需同时满足价格创新高/低、面积比低于
{r.cfg.div_area_ratio}、DIF 未同步确认。</p></div>

<div class="card"><h2>结构完整性自检（{integ["passed_count"]}/{integ["total"]}）</h2>
<table><thead><tr><th>结果</th><th>校验项</th><th>说明</th></tr></thead>
<tbody>{chk_rows}</tbody></table></div>

<div class="foot">
⚠️ 本分析由 AI 基于公开信息生成，仅依据价格、成交量等公开市场行为数据进行技术面研判，
不涉及基本面、消息面、政策面因素，不构成任何投资建议，不构成个股推荐。
技术分析有其固有局限性，过去的表现不代表未来走势。投资有风险，决策需谨慎。<br>
缠论笔/线段划分存在多种口径，本面板使用参数指纹 <code>{_e(s["fingerprint"])}</code> 对应的固定口径；
更换参数会得到不同结构，请勿将结构标记直接等同于买卖依据。
</div>
</div>
<script>
function tg(id,on){{var e=document.getElementById(id);if(e)e.style.display=on?'':'none';}}
</script></body></html>'''

    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return path


def render_index(items: Sequence[dict], path: str, title: str = "缠论分析·批量结果") -> str:
    """批量结果导航页。items 每项含 name/code/file/trend/centers/signals/integrity。"""
    rows = "".join(
        f'<tr><td><a href="{_e(x["file"])}">{_e(x["name"])}</a></td>'
        f'<td>{_e(x["code"])}</td><td>{_e(x.get("tag",""))}</td>'
        f'<td>{_e(x["trend"])}</td><td>{x["centers"]}</td><td>{x["signals"]}</td>'
        f'<td>{"✔ 通过" if x["integrity"] else "✘ 未通过"}</td></tr>' for x in items)
    doc = f'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)}</title><style>
body{{margin:0;background:#f7f5f3;color:#2b2b2b;
 font-family:"Songti SC","SimSun",-apple-system,"Segoe UI",sans-serif}}
.wrap{{max-width:1100px;margin:0 auto;padding:24px}}
.head{{background:linear-gradient(135deg,#8c2f2f,#b8533f);color:#fff;
 border-radius:14px;padding:22px 26px}} .head h1{{margin:0 0 4px;font-size:23px}}
.card{{background:#fff;border-radius:12px;padding:18px 22px;margin:16px 0;
 box-shadow:0 2px 10px rgba(80,60,50,.07)}}
table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{padding:9px 10px;border-bottom:1px solid #ece7e3;text-align:left}}
th{{background:#faf7f4}} a{{color:#8c2f2f;text-decoration:none;font-weight:700}}
a:hover{{text-decoration:underline}} .foot{{font-size:12px;color:#8a8a8a;padding:14px 4px}}
</style></head><body><div class="wrap">
<div class="head"><h1>{_e(title)}</h1>
<p>ChanLunStudio v1.0 · 全部结果由同一套参数在真实前复权日线上计算，点击标的查看图文面板</p></div>
<div class="card"><table><thead><tr><th>标的</th><th>代码</th><th>形态标签</th>
<th>走势类型</th><th>中枢</th><th>买卖点</th><th>结构自检</th></tr></thead>
<tbody>{rows}</tbody></table></div>
<div class="foot">⚠️ 本分析由 AI 基于公开信息生成，仅依据价格、成交量等公开市场行为数据进行技术面研判，
不涉及基本面、消息面、政策面因素，不构成任何投资建议，不构成个股推荐。
技术分析有其固有局限性，过去的表现不代表未来走势。投资有风险，决策需谨慎。</div>
</div></body></html>'''
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return path
