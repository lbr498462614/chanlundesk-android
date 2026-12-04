[app]

# 应用元信息
title = ChanLunDesk Tablet
package.name = chanlundesk
package.domain = com.chanlunstudio
source.dir = .
# 加入 ttf：中文字体 DroidSansFallback.ttf 必须随包打进 APK，否则界面全是方块乱码
source.include_exts = py,png,jpg,kv,atlas,json,csv,txt,md,ttf,otf
source.exclude_exts = spec
source.include_patterns = chanlun/*.py

# 主程序
source.main = main.py

# 版本（v2.20.0：修复 K线工具条 ScrollView bar_height 参数导致的启动闪退）
version = 2.20.0

# 方向：支持横屏 + 竖屏（平板自适应）
orientation = all
# Android 端不锁定方向，由 Kivy 的 Window.on_resize 动态切换布局

# 权限：联网取真实行情 + 写外部存储
android.permissions = INTERNET,ACCESS_NETWORK_STATE,WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE

# 屏幕方向特性
android.screen_orientation = unspecified

# Python / Kivy 版本（p4a 对 3.10 支持最稳定）
# 注意：hostpython3 必须与 python3 版本完全一致，否则 p4a 直接报版本冲突。
# cython 是构建期工具，在 workflow 里 pip 安装即可，不放进 requirements。
# Kivy 2.3.x 依赖 libthorvg，p4a develop 分支的 libthorvg recipe 在 NDK25c 下
# 因 glob(...)[0] 找不到 clang 库而 IndexError；2.2.1 不依赖 thorvg，稳定可编译。
requirements = hostpython3==3.10.13,python3==3.10.13,kivy==2.2.1,sdl2_ttf,openssl

# 构建选项（稳定组合：API34 + NDK25c + minapi21/Android5.0+）
# 锁定 p4a 到 v2024.01.21：develop 分支 2026-05 新加的 libthorvg recipe
# 在 NDK25c 下 glob(clang_lib)[0] 会 IndexError，稳定 tag 无此依赖。
p4a.branch = v2024.01.21
android.api = 34
android.minapi = 21
android.ndk = 25c
android.sdk = 34
android.accept_sdk_license = True
# gradle_dependencies 留空会让 p4a 生成 implementation ''，Gradle 报
# "Supplied String module notation '' is invalid"，故不写此配置项。
# API 34 需启用 AndroidX。
android.enable_androidx = True

# 日志与调试
log_level = 2
android.logcat_filters = *:S python:D

# 图标/资源（可选，缺省用默认）
icon.filename =

# 全屏
fullscreen = 0

[buildozer]

log_level = 2
warn_on_root = 0
