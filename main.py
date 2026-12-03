# -*- coding: utf-8 -*-
"""ChanLunDesk Android 版 —— Kivy 原生界面，核心功能优先。

复用桌面版 v2.18 的 chanlun 核心引擎（零第三方依赖），
UI 用 Kivy 重做，支持平板横屏 / 竖屏自适应。

四大核心页：
  1. 缠论分析：输入代码 → 真实行情 → K线 + 缠论结构摘要
  2. 自选股：本地增删，点选跳转分析
  3. 持仓盈亏：手动录入买卖，移动加权平均计算
  4. 市场解读：依据真实分析数据 + 结构化规则生成

免责声明：本软件分析由 AI 时代的技术规则生成，仅供技术研究，不构成投资建议。
"""
from __future__ import annotations

import os
import sys
import threading
import traceback

# ---- Android 可写目录（必须在 import chanlun 之前设置）----
try:
    from kivy.utils import platform as _kv_platform
except Exception:
    _kv_platform = "win"

if _kv_platform == "android":
    try:
        from android.permissions import request_permissions, Permission
        request_permissions([Permission.INTERNET])
    except Exception:
        pass
    # 用 App 私有目录，稍后 buildozer 打包时此环境变量生效
    _root = os.environ.get("ANDROID_PRIVATE") or os.environ.get("HOME") or "/sdcard/ChanLunDesk"
else:
    _root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_android_data")
os.environ["CHANLUN_ROOT"] = _root
os.makedirs(_root, exist_ok=True)

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.properties import StringProperty, ListProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.stacklayout import StackLayout
from kivy.uix.textinput import TextInput
from kivy.uix.togglebutton import ToggleButton

from data_service import DataService
from kline_widget import KLineWidget
from drawmodel import annotation_key

# ---- 中文字体：Kivy 默认 Roboto 不含中文字形，必须显式注册 ----
# buildozer 会把 .ttf 打进 assets/private.tar，运行时解压到 __file__ 所在目录。
def _register_cjk_font():
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "DroidSansFallback.ttf"),
        os.path.join(os.getcwd(), "DroidSansFallback.ttf"),
        "DroidSansFallback.ttf",
    ]
    font_path = next((p for p in candidates if os.path.exists(p)), None)
    if font_path:
        try:
            # 覆盖 Kivy 内置默认字体名 Roboto / RobotoMono，使所有未指定
            # font_name 的控件（Label/Button/TextInput/Spinner 等）都显示中文。
            LabelBase.register(name="Roboto", fn_regular=font_path)
            LabelBase.register(name="RobotoMono", fn_regular=font_path)
        except Exception:
            pass


_register_cjk_font()

# A股红涨绿跌
CLR_UP = (0.86, 0.25, 0.29, 1)
CLR_DOWN = (0.13, 0.66, 0.38, 1)
CLR_PRIMARY = (0.12, 0.36, 0.68, 1)
CLR_CARD = (1, 1, 1, 1)
CLR_BG = (0.96, 0.97, 0.98, 1)
CLR_TEXT = (0.18, 0.20, 0.24, 1)
CLR_MUTED = (0.45, 0.48, 0.53, 1)

PERIODS = ("day", "week", "m60", "m30", "m15", "m5", "m1")
PERIOD_LABEL = {"day": "日线", "week": "周线", "m60": "60分", "m30": "30分",
                "m15": "15分", "m5": "5分", "m1": "1分"}
DISCLAIMER = ("本分析由软件依据公开行情与技术规则自动生成，仅供技术研究与参考，"
              "不构成任何投资建议，不构成个股推荐。投资有风险，决策需谨慎。")


def card_title(text, size="16sp"):
    return Label(text=text, size_hint_y=None, height=dp(34),
                 font_size=size, bold=True, color=CLR_PRIMARY,
                 halign="left", valign="middle")


def norm_code(code: str) -> str:
    """600503 -> sh600503；000001 -> sz000001；已有前缀原样返回。"""
    c = (code or "").strip().lower()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if c.startswith("6") or c.startswith("9"):
        return "sh" + c
    if c.startswith(("0", "3")):
        return "sz" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sh" + c if c else c


# ====================================================================== #
# 屏幕 1：缠论分析
# ====================================================================== #
class AnalyzeScreen(BoxLayout):
    def __init__(self, svc: DataService, **kw):
        super().__init__(orientation="vertical", spacing=dp(6), padding=dp(8), **kw)
        self.svc = svc
        self.current_result = None
        self.current_code = ""
        self.current_name = ""

        # 顶部输入
        top = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        self.code_input = TextInput(text=svc.settings().get("last_code", ""),
                                    hint_text="证券代码 如 600503", font_size=sp(15),
                                    multiline=False, size_hint_x=0.42)
        self.period_spin = Spinner(text="day", values=PERIODS, size_hint_x=0.28,
                                   font_size=sp(14))
        self.period_spin.bind(text=self._on_period)
        run_btn = Button(text="分析", size_hint_x=0.30, font_size=sp(15),
                         background_color=CLR_PRIMARY)
        run_btn.bind(on_press=self.on_analyze)
        top.add_widget(self.code_input)
        top.add_widget(self.period_spin)
        top.add_widget(run_btn)
        self.add_widget(top)

        # 状态条
        self.status = Label(text="输入证券代码，点「分析」拉取真实行情", size_hint_y=None,
                            height=dp(26), font_size=sp(12), color=CLR_MUTED,
                            halign="left")
        self.add_widget(self.status)

        # 主内容区（横竖屏切换的关键容器）
        self.content = BoxLayout(orientation="horizontal", spacing=dp(8))
        self.add_widget(self.content)

        # 左：K线图（含画线工具条）
        self.kline = KLineWidget(size_hint=(0.62, 1))
        self.kline.canvas_view.on_status = self._on_kline_status
        self.kline.canvas_view.on_hover = self._on_kline_hover
        self.content.add_widget(self.kline)

        # 右：结果摘要（可滚动）
        right = BoxLayout(orientation="vertical", size_hint=(0.38, 1), spacing=dp(4))
        self.summary_scroll = ScrollView()
        self.summary = Label(text="暂无分析结果", size_hint_y=None,
                             font_size=sp(13), color=CLR_TEXT, halign="left",
                             valign="top", markup=True)
        self.summary.bind(texture_size=self._set_summary_height)
        self.summary_scroll.add_widget(self.summary)
        right.add_widget(self.summary_scroll)

        # 加自选按钮
        watch_btn = Button(text="★ 加入自选", size_hint_y=None, height=dp(40),
                           font_size=sp(14), background_color=(0.95, 0.62, 0.16, 1))
        watch_btn.bind(on_press=self.on_add_watch)
        right.add_widget(watch_btn)
        self.content.add_widget(right)

        self._apply_orientation()

    def _on_period(self, spinner, text):
        pass  # 下次分析自动生效

    def _on_kline_status(self, msg):
        """K线交互提示（画线/视图操作），不覆盖取数状态太久。"""
        self.status.text = msg
        self.status.color = CLR_TEXT

    def _on_kline_hover(self, bar):
        """十字光标跟随：状态条显示该根 K 线的真实 OHLCV。"""
        if bar is None:
            return
        self.status.text = ("%s 开%.2f 高%.2f 低%.2f 收%.2f 量%d（十字光标）" %
                            (bar.date, bar.open, bar.high, bar.low, bar.close,
                             int(getattr(bar, "volume", 0) or 0)))
        self.status.color = CLR_TEXT

    def _set_summary_height(self, instance, size):
        instance.height = max(dp(200), size[1])

    def on_analyze(self, btn):
        raw = self.code_input.text.strip()
        if not raw:
            self.status.text = "请先输入证券代码"
            return
        code = norm_code(raw)
        period = self.period_spin.text
        self.status.text = "正在拉取 %s 真实行情（%s）…" % (code, PERIOD_LABEL.get(period, period))
        self.code_input.text = raw
        threading.Thread(target=self._analyze_worker, args=(code, period), daemon=True).start()

    def _analyze_worker(self, code, period):
        try:
            bars, meta = self.svc.fetch_bars(code, period=period)
            if not bars:
                Clock.schedule_once(lambda dt: self._fail(meta.get("error", "取数失败")), 0)
                return
            name = meta.get("name", "") or ""
            result = self.svc.analyze(bars, code=code, name=name, level=period)
            s = self.svc.settings()
            s["last_code"] = code
            s["period"] = period
            self.svc.save_settings(s)
            Clock.schedule_once(
                lambda dt: self._done(result, code, name, meta, period), 0)
        except Exception as e:
            Clock.schedule_once(lambda dt: self._fail("%s: %s" % (type(e).__name__, e)), 0)

    def _fail(self, msg):
        self.status.text = "取数失败：%s（未使用虚构数据）" % msg
        self.status.color = CLR_DOWN
        self.kline.clear()
        self.summary.text = "取不到真实数据，无法分析。请检查代码或网络。"

    def _done(self, result, code, name, meta, period):
        if not result:
            self._fail("分析引擎异常")
            return
        self.current_result = result
        self.current_code = code
        self.current_name = name or code
        self.kline.set_result(result, level=period)
        # 画线按「标的|周期」自动加载/保存，与 Windows 版分桶一致
        self.kline.set_context(self.svc, annotation_key(code, period))
        self.status.text = ("%s %s · %s · %s~%s 共%d根真实K线" %
                            (self.current_name, code, PERIOD_LABEL.get(period, period),
                             meta.get("start", ""), meta.get("end", ""), meta.get("count", 0)))
        self.status.color = CLR_TEXT
        s = result.summary()
        integ = "通过" if s.get("integrity_passed") else "未通过"
        kinds = s.get("signal_kinds") or {}
        lines = [
            "[b]%s（%s）[/b]" % (self.current_name, code),
            "周期：%s ｜ K线：%d 根" % (PERIOD_LABEL.get(period, period), s.get("bars", 0)),
            "数据区间：%s ~ %s" % (s.get("start", ""), s.get("end", "")),
            "最新收盘：[b]%.3f[/b]" % s.get("last_close", 0),
            "",
            "[b]缠论结构[/b]",
            "分型：顶%d / 底%d" % (s.get("tops", 0), s.get("bottoms", 0)),
            "笔：%d ｜ 线段：%d ｜ 中枢：%d" %
            (s.get("strokes", 0), s.get("segments", 0), s.get("centers", 0)),
            "趋势：%s" % s.get("trend", "—"),
            "趋势详情：%s" % s.get("trend_detail", "—"),
            "",
            "[b]买卖点信号[/b]",
            "B1:%d B2:%d B3:%d ｜ S1:%d S2:%d S3:%d" %
            (kinds.get("B1", 0), kinds.get("B2", 0), kinds.get("B3", 0),
             kinds.get("S1", 0), kinds.get("S2", 0), kinds.get("S3", 0)),
            "背驰：%d 处" % s.get("divergences", 0),
            "结构自检：%s" % integ,
        ]
        self.summary.text = "\n".join(lines)

    def on_add_watch(self, btn):
        if not self.current_code:
            self.status.text = "请先分析一只标的，再加入自选"
            return
        r = self.svc.watch_add(self.current_code, self.current_name)
        self.status.text = r["msg"]

    def apply_orientation(self, is_landscape):
        """横竖屏切换：横屏左右分栏，竖屏上下分栏。"""
        self.content.orientation = "horizontal" if is_landscape else "vertical"
        self.kline.size_hint = (0.62, 1) if is_landscape else (1, 0.55)
        self.content.remove_widget(self.kline)
        right = self.content.children[-1]
        self.content.remove_widget(right)
        self.content.add_widget(self.kline)
        right.size_hint = (0.38, 1) if is_landscape else (1, 0.45)
        self.content.add_widget(right)
        # 竖屏时右侧摘要区改横宽
        self.summary.height = max(dp(200), self.summary.texture_size[1])

    def _apply_orientation(self):
        pass  # App 启动后由 on_resize 调用 apply_orientation


# ====================================================================== #
# 屏幕 2：自选股
# ====================================================================== #
class WatchScreen(BoxLayout):
    def __init__(self, svc: DataService, app, **kw):
        super().__init__(orientation="vertical", spacing=dp(6), padding=dp(8), **kw)
        self.svc = svc
        self.app = app

        top = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        self.code_in = TextInput(hint_text="代码 如 600503", font_size=sp(15),
                                 multiline=False, size_hint_x=0.5)
        add_btn = Button(text="+ 添加", size_hint_x=0.25, background_color=CLR_PRIMARY)
        add_btn.bind(on_press=self.on_add)
        refresh_btn = Button(text="刷新", size_hint_x=0.25)
        refresh_btn.bind(on_press=self.on_refresh)
        top.add_widget(self.code_in)
        top.add_widget(add_btn)
        top.add_widget(refresh_btn)
        self.add_widget(top)

        self.status = Label(text="", size_hint_y=None, height=dp(24),
                            font_size=sp(12), color=CLR_MUTED)
        self.add_widget(self.status)

        self.scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4))
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        self.scroll.add_widget(self.list_box)
        self.add_widget(self.scroll)
        self.render()

    def render(self):
        self.list_box.clear_widgets()
        d = self.svc.watchlist()
        items = d.get("groups", {}).get("全部", [])
        if not items:
            self.list_box.add_widget(Label(text="暂无自选股，顶部输入代码添加",
                                           size_hint_y=None, height=dp(50),
                                           color=CLR_MUTED, font_size=sp(14)))
            return
        for it in items:
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
            item = it
            info = Button(text="%s  %s" % (item.get("code", ""), item.get("name", "")),
                          size_hint_x=0.7, font_size=sp(14), halign="left")
            info.bind(on_press=lambda b, c=item.get("code", ""): self.on_open(c))
            row.add_widget(info)
            rm = Button(text="删除", size_hint_x=0.3, background_color=(0.6, 0.6, 0.6, 1))
            rm.bind(on_press=lambda b, c=item.get("code", ""): self.on_remove(c))
            row.add_widget(rm)
            self.list_box.add_widget(row)

    def on_add(self, btn):
        code = self.code_in.text.strip()
        r = self.svc.watch_add(code)
        self.status.text = r["msg"]
        self.code_in.text = ""
        self.render()

    def on_remove(self, code):
        self.svc.watch_remove(code)
        self.status.text = "已移除 %s" % code
        self.render()

    def on_open(self, code):
        self.app.switch_to_analyze(code)

    def on_refresh(self, btn):
        self.status.text = "自选股列表为本地真实记录；逐只行情请在「缠论分析」页查看实时数据"
        self.render()


# ====================================================================== #
# 屏幕 3：持仓盈亏
# ====================================================================== #
class PortfolioScreen(BoxLayout):
    def __init__(self, svc: DataService, **kw):
        super().__init__(orientation="vertical", spacing=dp(6), padding=dp(8), **kw)
        self.svc = svc

        form = GridLayout(cols=2, size_hint_y=None, height=dp(150), spacing=dp(4))
        self.code_in = TextInput(hint_text="代码", font_size=sp(14), multiline=False)
        self.name_in = TextInput(hint_text="名称(可空)", font_size=sp(14), multiline=False)
        self.side_spin = Spinner(text="买入", values=("买入", "卖出"), font_size=sp(14))
        self.qty_in = TextInput(hint_text="数量", font_size=sp(14), multiline=False)
        self.price_in = TextInput(hint_text="价格", font_size=sp(14), multiline=False)
        self.fee_in = TextInput(hint_text="手续费", font_size=sp(14), multiline=False)
        form.add_widget(self.code_in)
        form.add_widget(self.name_in)
        form.add_widget(self.side_spin)
        form.add_widget(self.qty_in)
        form.add_widget(self.price_in)
        form.add_widget(self.fee_in)
        self.add_widget(form)

        add_btn = Button(text="录入交易", size_hint_y=None, height=dp(42),
                         background_color=CLR_PRIMARY, font_size=sp(15))
        add_btn.bind(on_press=self.on_add)
        self.add_widget(add_btn)

        self.summary_lbl = Label(text="", size_hint_y=None, height=dp(110),
                                 font_size=sp(13), color=CLR_TEXT, halign="left",
                                 markup=True)
        self.add_widget(self.summary_lbl)

        self.status = Label(text="", size_hint_y=None, height=dp(24),
                            font_size=sp(12), color=CLR_MUTED)
        self.add_widget(self.status)

        self.scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4))
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        self.scroll.add_widget(self.list_box)
        self.add_widget(self.scroll)
        self.render()

    def _num(self, s):
        try:
            return float(str(s).strip())
        except Exception:
            return 0.0

    def on_add(self, btn):
        code = norm_code(self.code_in.text.strip())
        side = "buy" if self.side_spin.text == "买入" else "sell"
        qty = self._num(self.qty_in.text)
        price = self._num(self.price_in.text)
        fee = self._num(self.fee_in.text)
        if not code or qty <= 0 or price <= 0:
            self.status.text = "请填写有效代码、数量、价格"
            return
        import uuid, datetime
        d = self.svc.portfolio()
        d.setdefault("trades", []).append({
            "id": uuid.uuid4().hex[:12], "code": code,
            "name": self.name_in.text.strip() or code,
            "side": side, "qty": qty, "price": price, "fee": fee,
            "date": datetime.date.today().isoformat(), "note": "",
        })
        self.svc.save_portfolio(d)
        self.status.text = "已录入，持仓已重算"
        self.code_in.text = ""
        self.qty_in.text = ""
        self.price_in.text = ""
        self.fee_in.text = ""
        self.render()

    def render(self):
        self.list_box.clear_widgets()
        d = self.svc.portfolio()
        trades = d.get("trades", [])
        if not trades:
            self.list_box.add_widget(Label(text="暂无交易记录", size_hint_y=None,
                                           height=dp(44), color=CLR_MUTED, font_size=sp(14)))
            self.summary_lbl.text = "暂无持仓"
            return
        # 移动加权平均口径（与桌面版 v2.18 一致，内联实现避免依赖 gui 层）
        positions = {}
        for t in trades:
            code = t.get("code", "")
            if not code:
                continue
            p = positions.setdefault(code, {"name": t.get("name", code), "qty": 0.0,
                                            "cost": 0.0, "realized": 0.0})
            qty, price, fee = self._num(t.get("qty")), self._num(t.get("price")), self._num(t.get("fee"))
            if t.get("side") == "buy" and qty > 0:
                new_qty = p["qty"] + qty
                p["cost"] = p["cost"] + qty * price + fee
                p["qty"] = new_qty
            elif t.get("side") == "sell" and qty > 0 and p["qty"] > 0:
                avg = p["cost"] / p["qty"] if p["qty"] else 0
                p["realized"] += qty * price - fee - avg * qty
                p["qty"] -= qty
                p["cost"] = avg * p["qty"] if p["qty"] > 0 else 0.0
        lines = ["[b]持仓汇总（真实录入 · 移动加权平均）[/b]"]
        any_pos = False
        for code, p in positions.items():
            if p.get("qty", 0) <= 0:
                continue
            any_pos = True
            avg = p["cost"] / p["qty"] if p["qty"] else 0
            lines.append("%s %s：%g股 均价%.3f 已实现%.2f" %
                         (p.get("name", code), code, p["qty"], avg, p["realized"]))
        if not any_pos:
            lines.append("当前无持仓（交易记录已保存）")
        self.summary_lbl.text = "\n".join(lines)
        # 逐笔记录
        for t in reversed(trades[-30:]):
            side_cn = "买入" if t.get("side") == "buy" else "卖出"
            row = Label(text="%s %s %s %g股 @%.3f 费%.2f" %
                        (t.get("date", ""), side_cn, t.get("name", t.get("code", "")),
                         t.get("qty", 0), t.get("price", 0), t.get("fee", 0)),
                        size_hint_y=None, height=dp(30), font_size=sp(12),
                        color=CLR_UP if t.get("side") == "buy" else CLR_DOWN)
            self.list_box.add_widget(row)


# ====================================================================== #
# 屏幕 4：市场解读（基于真实分析结构）
# ====================================================================== #
class InterpretScreen(BoxLayout):
    def __init__(self, svc: DataService, **kw):
        super().__init__(orientation="vertical", spacing=dp(6), padding=dp(8), **kw)
        self.svc = svc

        hint = Label(text="基于当前「缠论分析」页的真实分析结构生成解读；未分析时提示先分析。",
                     size_hint_y=None, height=dp(40), font_size=sp(12), color=CLR_MUTED)
        self.add_widget(hint)
        gen_btn = Button(text="生成市场解读", size_hint_y=None, height=dp(44),
                         background_color=CLR_PRIMARY, font_size=sp(15))
        gen_btn.bind(on_press=self.on_generate)
        self.add_widget(gen_btn)
        self.scroll = ScrollView()
        self.out = Label(text="尚未生成解读", size_hint_y=None, font_size=sp(14),
                         color=CLR_TEXT, halign="left", valign="top", markup=True)
        self.out.bind(texture_size=self._set_h)
        self.scroll.add_widget(self.out)
        self.add_widget(self.scroll)

    def _set_h(self, i, s):
        i.height = max(dp(200), s[1] + dp(20))

    def on_generate(self, btn):
        app = App.get_running_app()
        analyze_screen = app.screens.get("analyze")
        r = analyze_screen.current_result if analyze_screen else None
        if not r:
            self.out.text = "请先在「缠论分析」页输入代码并分析，解读必须基于真实分析数据。"
            return
        s = r.summary()
        kinds = s.get("signal_kinds") or {}
        buy_sig = sum(kinds.get(k, 0) for k in ("B1", "B2", "B3"))
        sell_sig = sum(kinds.get(k, 0) for k in ("S1", "S2", "S3"))
        lines = [
            "[b]%s（%s）· 市场解读[/b]" % (s.get("name", ""), s.get("code", "")),
            "",
            "[b]一、依据（软件内真实分析数据）[/b]",
            "· 数据来源：%s ~ %s 共 %d 根真实K线，结构自检%s。" %
            (s.get("start", ""), s.get("end", ""), s.get("bars", 0),
             "通过" if s.get("integrity_passed") else "未通过"),
            "· 缠论结构：笔 %d、线段 %d、中枢 %d；趋势判定为「%s」。" %
            (s.get("strokes", 0), s.get("segments", 0), s.get("centers", 0),
             s.get("trend", "—")),
            "· 买卖点：买入类信号 %d 个、卖出类信号 %d 个、背驰 %d 处。" %
            (buy_sig, sell_sig, s.get("divergences", 0)),
            "",
            "[b]二、通俗解释[/b]",
            "趋势代表当前价格运行的主要方向；中枢是多空反复争夺的价格区间；"
            "买卖点与背驰是结构上的转折观察信号，不代表必然涨跌。",
            "",
            "[b]三、风险与不确定性[/b]",
            "· 技术分析基于历史价格行为，不能预测未来；信号可能失效。",
            "· 数据源偶尔不可达时本软件显示「—」，不会补造数据。",
            "· 中枢与买卖点随新K线变化可能重绘，需动态跟踪。",
            "",
            "[b]四、条件化观察（非操作建议）[/b]",
            "· 若价格站稳最新中枢上沿且结构自检通过，可继续观察趋势延续性；",
            "· 若跌破中枢下沿或出现卖出类信号，需留意结构转弱风险。",
            "",
            "[i]" + DISCLAIMER + "[/i]",
        ]
        self.out.text = "\n".join(lines)


# ====================================================================== #
# 主 App
# ====================================================================== #
class ChanLunAndroidApp(App):
    title = "缠论分析 · 平板版"
    screens = {}

    def build(self):
        Window.bind(on_resize=self._on_resize)
        svc = DataService(os.environ["CHANLUN_ROOT"])

        root = BoxLayout(orientation="vertical")
        # 顶部标题栏
        bar = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(4), padding=[dp(4), dp(2)])
        bar.add_widget(Label(text="缠论分析 · 平板版", font_size=sp(16), bold=True,
                             color=CLR_PRIMARY, size_hint_x=0.4))
        self.nav = BoxLayout(size_hint_x=0.6, spacing=dp(2))
        self.tab_btns = {}
        for key, label in (("analyze", "分析"), ("watch", "自选"),
                           ("portfolio", "持仓"), ("interpret", "解读")):
            b = ToggleButton(text=label, font_size=sp(13), group="nav")
            b.bind(on_press=lambda inst, k=key: self.switch_to(k))
            self.tab_btns[key] = b
            self.nav.add_widget(b)
        bar.add_widget(self.nav)
        root.add_widget(bar)

        self.container = BoxLayout()
        self.screens = {
            "analyze": AnalyzeScreen(svc),
            "watch": WatchScreen(svc, self),
            "portfolio": PortfolioScreen(svc),
            "interpret": InterpretScreen(svc),
        }
        self.container.add_widget(self.screens["analyze"])
        self.current = "analyze"
        self.tab_btns["analyze"].state = "down"
        root.add_widget(self.container)

        # 底部免责声明
        root.add_widget(Label(text=DISCLAIMER, size_hint_y=None, height=dp(30),
                              font_size=sp(10), color=CLR_MUTED))

        Clock.schedule_once(lambda dt: self._apply_orientation(), 0.1)
        return root

    def switch_to(self, key):
        if key not in self.screens:
            return
        self.container.clear_widgets()
        self.container.add_widget(self.screens[key])
        self.current = key
        for k, b in self.tab_btns.items():
            b.state = "down" if k == key else "normal"

    def switch_to_analyze(self, code):
        scr = self.screens.get("analyze")
        if scr:
            scr.code_input.text = code
            scr.on_analyze(None)
        self.switch_to("analyze")

    def _on_resize(self, window, width, height):
        Clock.schedule_once(lambda dt: self._apply_orientation(), 0.2)

    def _apply_orientation(self):
        landscape = Window.width >= Window.height
        scr = self.screens.get("analyze")
        if scr and hasattr(scr, "apply_orientation"):
            scr.apply_orientation(landscape)


if __name__ == "__main__":
    ChanLunAndroidApp().run()
