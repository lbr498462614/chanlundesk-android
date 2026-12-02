# -*- coding: utf-8 -*-
"""paths.py —— 统一运行时路径层（源码运行 / PyInstaller 冻结运行 双模式）

问题背景
--------
onefile 打包后，程序被解压到临时目录 ``sys._MEIPASS`` 运行，该目录
①随进程退出被清理，②通常不适合存放用户产物。若沿用源码版的
``ROOT = dirname(__file__)``，会出现"内置数据读不到 / 生成的报告找不到"。

本模块把两类路径彻底分开：

===================  ==========================================  ==========
                    源码运行                                    冻结运行(exe)
===================  ==========================================  ==========
工作根 root()        项目目录                                    exe 所在目录
资源根 bundle()      项目目录                                    sys._MEIPASS
data/                项目目录/data（原样）                       首次从 bundle 释放到 exe 目录/data
tests/               项目目录/tests                              首次从 bundle 释放到 exe 目录/tests
docs/                项目目录根下的 md                           首次从 bundle 释放到 exe 目录/docs
output/              项目目录/output                              exe 目录/output
报告                 项目目录/*.md、*.json                        exe 目录/*.md、*.json
===================  ==========================================  ==========

释放策略：**只补齐缺失文件，不覆盖已有文件**。因此用户可以：
  * 直接替换 data/ 下的 CSV 做自己的分析；
  * 保留上次生成的 output/ 与审核报告；
  * 把 exe 拷到任何目录使用，无需安装、无需管理员权限。

若 exe 所在目录不可写（例如 Program Files），自动回退到
``%LOCALAPPDATA%\\ChanLunStudio``，并在 banner 中打印实际工作目录。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

FROZEN: bool = bool(getattr(sys, "frozen", False))
_BUNDLE: str = str(getattr(sys, "_MEIPASS", "") or "")
_ROOT_CACHE: str = ""


def _writable(path: str) -> bool:
    """实际探测目录可写性，而不只看权限位（Windows ACL / 只读目录都可靠）。"""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".__chanlun_write_test__")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def _default_root() -> str:
    # Android(Kivy/p4a)：由 main.py 在 import 前设置，指向 App 可写私有目录。
    _env_root = os.environ.get("CHANLUN_ROOT") or ""
    if _env_root:
        os.makedirs(_env_root, exist_ok=True)
        return _env_root
    if not FROZEN:
        # chanlun/paths.py -> 项目根
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if _writable(exe_dir):
        return exe_dir
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    alt = os.path.join(base, "ChanLunStudio")
    os.makedirs(alt, exist_ok=True)
    return alt


def root() -> str:
    """可写的工作根目录：所有产物、报告、用户数据都落在这里。"""
    global _ROOT_CACHE
    if not _ROOT_CACHE:
        _ROOT_CACHE = _default_root()
    return _ROOT_CACHE


def bundle() -> str:
    """只读的内置资源根目录。"""
    return _BUNDLE or root()


def work_dir() -> str:
    """banner 展示用：当前工作目录的绝对路径。"""
    return os.path.abspath(root())


def _release(name: str) -> str:
    """把 bundle 内的目录释放到工作根，仅补齐缺失项，不覆盖用户文件。"""
    src = os.path.join(bundle(), name)
    dst = os.path.join(root(), name)
    os.makedirs(dst, exist_ok=True)
    if not os.path.isdir(src):
        return dst
    for fn in sorted(os.listdir(src)):
        s, d = os.path.join(src, fn), os.path.join(dst, fn)
        try:
            if os.path.isdir(s):
                shutil.copytree(s, d, dirs_exist_ok=True)
            elif not os.path.exists(d):
                shutil.copy2(s, d)
        except OSError:
            # 单个资源释放失败不应阻断主流程；后续按文件粒度报错更清晰
            pass
    return dst


def data_dir() -> str:
    """内置/用户行情数据集目录。"""
    if FROZEN:
        return _release("data")
    return os.path.join(root(), "data")


def tests_dir() -> str:
    """单元测试目录（冻结态从 bundle 释放为真实 .py，供 unittest discover）。"""
    if FROZEN:
        return _release("tests")
    return os.path.join(root(), "tests")


def docs_dir() -> str:
    """设计文档 / 使用说明（冻结态从 bundle 释放）。"""
    if FROZEN:
        return _release("docs")
    return root()


def out_dir() -> str:
    """HTML 面板与机器可读结果的统一输出目录。"""
    p = os.path.join(root(), "output")
    os.makedirs(p, exist_ok=True)
    return p


def queries_dir() -> str:
    """`query` 命令下载的池外标的缓存目录（与内置 data/ 隔离，互不污染）。"""
    p = os.path.join(root(), "queries")
    os.makedirs(p, exist_ok=True)
    return p


def ensure_layout() -> dict:
    """启动预热：确保 data / tests / docs / output 全部就位。

    返回布局摘要，供启动 banner 与自检展示。
    """
    d, t, dc, o, q = data_dir(), tests_dir(), docs_dir(), out_dir(), queries_dir()
    return {
        "frozen": FROZEN,
        "work_dir": work_dir(),
        "bundle": bundle(),
        "data": d,
        "tests": t,
        "docs": dc,
        "output": o,
        "queries": q,
        "data_files": len(os.listdir(d)) if os.path.isdir(d) else 0,
        "has_manifest": os.path.exists(os.path.join(d, "manifest.json")),
        "has_tests": os.path.exists(os.path.join(t, "test_engine.py")),
    }
