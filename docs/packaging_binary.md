# 打包成免 Python 环境的可执行程序

目标：把「输入股票代码 → 生成缠论结构 HTML」做成一个二进制，别人拿到后
只需要自己的同花顺 API Key，不必安装 Python、不必编译 Rust。

相关文件：

| 文件 | 作用 |
|---|---|
| `scripts/analyze_stock.py` | 命令行入口（也是打包的入口脚本） |
| `scripts/hithink_fetch.py` | 取数 + 复权 + 转 czsc 标准 K 线 |
| `scripts/build_binary.sh` | 一键打包 |
| `packaging/wbt_shim/` | 打包期遮蔽 `wbt` 的替身包 |

## 构建

```bash
./scripts/build_binary.sh          # 目录模式，推荐
./scripts/build_binary.sh --onefile  # 单文件模式
```

产物在 `dist/czsc-analyze/`，压缩分发：

```bash
cd dist && zip -qr -1 czsc-analyze-macos-arm64.zip czsc-analyze
```

## 体积与性能（macOS 14 / Apple Silicon 实测）

| 方案 | 体积 | 冷启动 | 稳定态启动 | 单只股票全流程 |
|---|---|---|---|---|
| 全量依赖 | 451 MB | 19 s | 0.40 s | — |
| 去掉 wbt + polars | **259 MB** | 15 s | **0.40 s** | **0.67 s** |
| 单文件（onefile） | 197 MB | 24 s | **17 s** | 每次都要解压 |
| 压缩包 | 131 MB | — | — | — |

结论：**用目录模式，别用单文件**。单文件每次启动都要把 197MB 解压到临时目录，
17 秒的启动时间没法用。

冷启动的一次性 15 秒是 macOS 首次校验未签名二进制，之后就是 0.4 秒。

## 体积为什么下不去

| 组件 | 体积 | 能否去掉 |
|---|---|---|
| pyarrow | 124 MB | 不能，`czsc/research.py` 在导入期就 import |
| czsc/_native.abi3.so | 53 MB | 不能，缠论核心 |
| numpy + pandas | 39 MB | 不能 |
| 其余（python、plotly 等） | ~40 MB | 部分可议 |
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

# 也可以先 set 环境变量，之后就不用每次传
export HITHINK_FINANCE_API_KEY=你的key
./czsc-analyze 600519 --outdir ./out
```

Key 解析顺序：`--key` → 环境变量 → `~/Library/Application Support/hithink-finance/credentials.env`
→ 交互输入。都没提供时会打印申请地址并提示粘贴。

输出文件名自动带股票简称：`001230_劲旅环境_daily.html` 和 `.csv`。

## 分发时必须告知用户的两件事

1. **未签名会被系统拦截。** macOS 提示「无法验证开发者」：
   `xattr -d com.apple.quarantine czsc-analyze`，或在 Finder 里右键 → 打开。
   Windows 会弹 SmartScreen：更多信息 → 仍要运行。
   要彻底解决需要 Apple Developer 证书签名 + 公证，Windows 需要代码签名证书。
2. **不能跨平台。** PyInstaller 不打交叉编译，macOS（Intel / Apple Silicon）
   与 Windows 必须各自构建。脚本头部给了 Windows 的等价命令。

## 更轻的替代方案

如果用户能装 `uv`（一条命令），可以完全不打包：

```bash
uvx --from 你的包名 czsc-analyze 001230 --key 你的key
```

首次下载约 60MB，之后启动 1~2 秒，且随版本更新自动升级。
比 131MB 的压缩包更省事，适合有技术背景的用户。
