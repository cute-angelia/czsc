#!/usr/bin/env bash
# 把 analyze_stock.py 打包成免 Python 环境的可执行程序。
#
# 用法：
#   ./scripts/build_binary.sh            # 目录模式（推荐，启动 <1 秒）
#   ./scripts/build_binary.sh --onefile  # 单文件模式（方便传，但每次启动解压 200MB+）
#
# 产物：
#   dist/czsc-analyze/                  目录模式，压缩后分发（macOS arm64 实测 131MB）
#   dist/czsc-analyze                   单文件模式
#
# 体积控制（实测 macOS arm64）：
#   全量依赖（含 wbt → polars + pyarrow 原生库）  451MB
#   + wbt 替身、排除 polars、保留 pyarrow         259MB
# pyarrow 无法去掉：czsc/research.py 在导入期就 import 它。
#
# 注意：PyInstaller 不能跨平台交叉编译。
#   - 给 macOS 用户 → 在 macOS 上跑（Intel 与 Apple Silicon 需分别构建）
#   - 给 Windows 用户 → 必须在 Windows 上执行等价命令：
#       py -3 -m venv .packenv
#       .packenv\Scripts\pip install pandas numpy requests urllib3 requests_toolbelt ^
#           dill tenacity loguru tqdm pyarrow pyinstaller
#       .packenv\Scripts\pyinstaller --noconfirm --onedir --name czsc-analyze ^
#           --paths packaging\wbt_shim --paths . --collect-all czsc ^
#           --exclude-module polars scripts\analyze_stock.py

set -euo pipefail

cd "$(dirname "$0")/.."

MODE="--onedir"
if [[ "${1:-}" == "--onefile" ]]; then
  MODE="--onefile"
fi

NAME="czsc-analyze"

echo "== 1/3 准备精简环境（不含 dev 依赖，避免把 ipython/jupyter 打进包里）=="
if [[ ! -x .packenv/bin/python ]]; then
  uv venv .packenv --python 3.13
fi
# 刻意不装 wbt / polars：wbt 只被 czsc 用到 5 个符号，
# 由 packaging/wbt_shim 提供替身，能省下 180MB 左右。
uv pip install --python .packenv/bin/python \
  pandas numpy pyarrow requests urllib3 requests_toolbelt \
  dill tenacity loguru tqdm pyinstaller >/dev/null

echo "== 2/3 打包 $MODE =="
# PYINSTALLER_CONFIG_DIR 指向临时目录：默认缓存位于
# ~/Library/Application Support/pyinstaller，清理时容易触发批量删除保护
export PYINSTALLER_CONFIG_DIR="${TMPDIR:-/tmp}/pyi-cfg"
mkdir -p build/pyi
.packenv/bin/pyinstaller --noconfirm "$MODE" \
  --name "$NAME" \
  --paths packaging/wbt_shim \
  --paths . \
  --collect-all czsc \
  --exclude-module polars \
  --workpath build/pyi \
  --specpath build/pyi \
  scripts/analyze_stock.py

echo "== 3/3 完成 =="
du -sh "dist/$NAME"
if [[ "$MODE" == "--onedir" ]]; then
  echo "分发：cd dist && zip -qr -1 $NAME-$(uname -s | tr 'A-Z' 'a-z')-$(uname -m).zip $NAME"
fi
echo
echo "自检："
echo "  dist/$NAME/$NAME --help"
