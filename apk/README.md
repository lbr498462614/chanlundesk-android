# apk/ · ChanLunPad 发布目录

这个目录是**软件更新的唯一来源**。App 里「界面设置 → 软件更新」填的 `owner/repo`，就是从这里读 `update.json`，再去同目录找 APK。

## 目录约定

```
apk/
├── update.json               # 更新清单（App 读它）
├── ChanLunPad-v1.0.5.apk     # 安装包（文件名与清单 apk 字段一致）
└── README.md
```

## 发版流程（三种任选）

### A. 自动（推荐，已配好 GitHub Actions）

把新 APK 拖进本目录并提交，`.github/workflows/publish-apk.yml` 会自动：

1. 用 `aapt2 dump badging` 读 APK 里真实的 `versionCode` / `versionName`
2. 计算 SHA-256 与大小
3. 重写 `update.json`
4. 建 `v版本号` 的 Release 并挂上 APK

### B. 手动

1. 算摘要：`certutil -hashfile ChanLunPad-v1.0.6.apk SHA256`（或 PowerShell `Get-FileHash .\ChanLunPad-v1.0.6.apk -Algorithm SHA256`）
2. 改 `update.json`：`versionCode`（必须等于 APK 内的值）、`versionName`、`apk`（相对文件名）、`sha256`、`size`
3. 把 APK 传到本目录

### C. 用 App 生成

App「界面设置 → 软件更新 → 清单模板」按当前版本 +1 生成清单，复制出来改 sha256 即可。

## 校验规则（App 侧，不可绕过）

| 关卡 | 规则 |
|---|---|
| 清单 | `versionCode` ≥1 整数、`versionName` 形如 1.0.6、`apk` 为 http(s) 直链或相对文件名、**`sha256` 必填 64 位十六进制** |
| 下载后 ① | 全文件 SHA-256 必须与清单一致 |
| 下载后 ② | APK 内包名必须是 `com.chanlun.pad` |
| 下载后 ③ | APK 内 `versionCode` 必须等于清单 `versionCode` |
| 二次 | JS 再核对摘要与大小 |

任一项不符 → **立即删除下载文件，不进入安装**。

## 下载通道

App 自动按顺序尝试：

1. `https://cdn.jsdelivr.net/gh/lbr498462614/chanlundesk-android@main/apk/…`（国内通常最快）
2. `https://raw.githubusercontent.com/lbr498462614/chanlundesk-android/main/apk/…`
3. 自定义代理前缀（设置里填，如 `https://ghproxy.net/`）

仓库必须是 **public**。

## 常见问题

- **App 提示「安装包还没上传到仓库（404）」**：`update.json` 已生效，但同名 APK 不在本目录。
- **jsDelivr 读到旧清单**：CDN 有缓存，App 已带 `_t` 参数破缓存；浏览器直接打开可能仍是旧的。
- **提示版本号不一致**：`update.json` 的 `versionCode` 必须与 APK 内一致（构建时改 `build.sh` 里的 `--version-code`）。
