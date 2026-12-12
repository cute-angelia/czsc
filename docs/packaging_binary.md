# 打包成免 Python 环境的可执行程序

目标：把「输入股票代码 → 生成缠论结构 HTML」做成一个二进制，别人拿到后
只需要自己的同花顺 API Key，不必安装 Python、不必编译 Rust。

相关文件：

| 文件 | 作用 |
|---|---|
| `scripts/analyze_stock.py` | 命令行入口（也是打包的入口脚本） |
| `scripts/hithink_fetch.py` | 取数 + 复权 + 转 czsc 标准 K 线 |
| `scripts/build_binary.sh` | macOS / Linux 一键打包 |
| `scripts/build_binary.ps1` | Windows 本机一键打包 |
| `packaging/wbt_shim/` | 打包期遮蔽 `wbt` 的替身包 |
| `.github/workflows/build-standalone.yml` | CI 构建（Windows 产物走这里） |

## 构建

**Windows**：PyInstaller 不能交叉编译，`.exe` 只能在 Windows 上产出。
两条路，任选：

```powershell
# A. 本机 Windows 构建
powershell -ExecutionPolicy Bypass -File scripts\build_binary.ps1
```

```bash
# B. 走 GitHub Actions（不需要本地有 Windows）
gh workflow run build-standalone            # 手动触发
gh run download <run-id> -n czsc-analyze-windows-x64
```

CI 的 Windows 构建约 2 分钟：不编译 Rust，直接复用 PyPI 上
`czsc-1.0.2-cp310-abi3-win_amd64.whl` 里的 `_native.pyd`。
仓库源码与该轮子逐字节一致（忽略 CRLF），所以不是两套实现。

**macOS / Linux**：

```bash
./scripts/build_binary.sh            # 目录模式，推荐
./scripts/build_binary.sh --onefile  # 单文件模式
cd dist && zip -qr -1 czsc-analyze-macos-arm64.zip czsc-analyze
```

## 体积与性能

| 平台 | 解压后 | 压缩包 | 稳定态启动 | 单只股票全流程 |
|---|---|---|---|---|
| macOS arm64（全量依赖） | 451 MB | — | 0.40 s | — |
| **macOS arm64（裁剪后）** | **259 MB** | **131 MB** | **0.40 s** | **0.67 s** |
| **Windows x64（裁剪后）** | **232 MB** | **81 MB** | — | 约 1 s |
| 单文件 onefile（macOS） | 197 MB | — | **17 s** | 每次都要解压 |

结论：**用目录模式，别用单文件**。单文件每次启动都要把 200MB 解压到临时目录，
17 秒的启动时间没法用。

## 体积为什么下不去

| 组件 | 体积 | 能否去掉 |
|---|---|---|
| czsc/_native（Rust 缠论核心） | 53 MB（mac）/ 68 MB（win） | 不能 |
| pyarrow | 124 MB | 不能，`czsc/research.py` 在导入期就 import |
| numpy + pandas | 39 MB | 不能 |
| 其余（python、tzdata 等） | ~40 MB | 部分可议 |
| polars + wbt | 184 MB | **已去掉**（`packaging/wbt_shim`） |

`wbt` 只被 czsc 用到 5 个符号（`WeightBacktest`、`daily_performance`、
`top_drawdowns`、`mock_symbol_kline`、`mock_weights`），却拖着 polars 和 pyarrow
原生库。替身包用 `--paths packaging/wbt_shim` 前置遮蔽真实 `wbt`。

**代价**：产物里回测与造数功能不可用，调用会抛 `NotImplementedError`。
本工具不涉及这两块，所以可接受。

## 用户侧用法

```bash
# 解压后直接运行，Key 用 --key 传入
./czsc-analyze 001230 --key 你的key --outdir ./out --open
czsc-analyze.exe 001230 --key 你的key --outdir .\out --open
```

```powershell
# Windows 也可以先设环境变量，之后不用每次传
setx HITHINK_FINANCE_API_KEY 你的key
```

```bash
# 离线分析：已有 CSV 时不联网、不需要 Key
./czsc-analyze --csv 001230_daily.csv --outdir ./out
```

Key 解析顺序：`--key` → 环境变量 → 用户级凭据文件 → 交互输入。
凭据文件按平台：

| 平台 | 路径 |
|---|---|
| Windows | `%APPDATA%\hithink-finance\credentials.env` |
| macOS | `~/Library/Application Support/hithink-finance/credentials.env` |
| Linux | `~/.config/hithink-finance/credentials.env` |

文件内容一行：`HITHINK_FINANCE_API_KEY=你的key`。
都没提供时会打印申请地址并提示粘贴。

输出文件名自动带股票简称：`001230_劲旅环境_daily.html` 和 `.csv`。

## 分发时必须告知用户的两件事

1. **未签名会被系统拦截。** macOS 提示「无法验证开发者」：
   `xattr -d com.apple.quarantine czsc-analyze`，或在 Finder 里右键 → 打开。
   Windows 会弹 SmartScreen：「更多信息」→「仍要运行」。
   要彻底解决需要 Apple Developer 证书 + 公证，Windows 需要代码签名证书。
2. **不能跨平台。** 每个平台各自构建。Windows 版用 CI 或 `build_binary.ps1`，
   macOS 版用 `build_binary.sh`，Intel 与 Apple Silicon 也要分开构建。

## CI 构建的两个坑（已在工作流里处理）

1. **仓库的 `czsc/` 是源码树，没有 `_native.pyd`。** 从仓库根目录运行
   `python` 时会优先加载源码树而不是 site-packages，导致原生模块缺失。
   工作流显式把轮子里的 `_native.pyd` 复制进 `czsc/`，与本地开发机布局一致。
2. **Windows runner 是 en-US 区域（cp1252）。** 中文输出到管道会
   `UnicodeEncodeError`。工作流设 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`，
   且冒烟测试会断言输出里能读到「根日线」，防止编码回退。

## 更轻的替代方案

如果用户能装 `uv`（一条命令），可以完全不打包：

```bash
uvx --from 你的包名 czsc-analyze 001230 --key 你的key
```

首次下载约 60MB，之后启动 1~2 秒，且随版本更新自动升级。
比 131MB 的压缩包更省事，适合有技术背景的用户。
