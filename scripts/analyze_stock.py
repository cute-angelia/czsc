#!/usr/bin/env python3
"""一只股票 → 缠论结构 HTML 的独立入口。

设计目标：给「不想装 Python 环境」的人使用，打包成单文件二进制后
只需提供自己的 API Key 即可运行。

    czsc-analyze 001230 --outdir ./out
    czsc-analyze 600519 --sdt 20240101 --outdir ./out --open

Key 解析顺序：``--key`` > ``HITHINK_FINANCE_API_KEY`` > 用户级凭据文件 > 交互输入。
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# 输出编码兜底：
# - Windows 控制台由 Python 用 UTF-16 走控制台 API，中文本来就正常；
# - 但重定向到管道/文件时会退回区域编码（西文系统是 cp1252），中文会变成
#   「?」甚至直接 UnicodeEncodeError。这里统一改成 UTF-8 并用 replace 兜底。
for _stream in (sys.stdout, sys.stderr):
    if not hasattr(_stream, "reconfigure"):
        continue
    try:
        if _stream.isatty():
            _stream.reconfigure(errors="replace")
        else:
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from hithink_fetch import (  # noqa: E402
    credential_file_path,
    decorate_output,
    fetch_daily,
    fetch_ticker_name,
    resolve_api_key,
)


def normalize_ticker(raw: str) -> str:
    """把 001230 / 001230.SZ / sz001230 统一成 001230.SZ。

    注意：纯数字按个股规则补后缀，``000001`` 会补成 ``000001.SZ``（平安银行）。
    若要看上证指数这类同号指数，请显式写 ``000001.SH``。
    """
    text = raw.strip().upper().replace(" ", "")
    if "." in text:
        code, suffix = text.split(".", 1)
        return f"{code}.{suffix}"
    for prefix in ("SH", "SZ", "BJ"):
        if text.startswith(prefix) and text[2:].isdigit():
            return f"{text[2:]}.{prefix}"
    if not text.isdigit():
        raise SystemExit(f"无法识别的代码：{raw}（示例：600519 或 600519.SH）")
    if text.startswith("6") or text.startswith("9"):
        return f"{text}.SH"
    if text.startswith(("0", "2", "3")):
        return f"{text}.SZ"
    if text.startswith(("4", "8")):
        return f"{text}.BJ"
    raise SystemExit(f"无法推断交易所，请显式加后缀：{raw}")


def ask_key() -> str:
    """交互获取 Key（打包后给最终用户用）。"""
    print("未检测到 API Key。", file=sys.stderr)
    print("  Key 申请地址：https://fuyao.aicubes.cn/admin/", file=sys.stderr)
    print(f"  也可以写入：{credential_file_path()}", file=sys.stderr)
    print("  文件内容：HITHINK_FINANCE_API_KEY=your-key", file=sys.stderr)
    try:
        key = input("请粘贴你的 API Key（输入不回显的终端可直接回车跳过）：").strip()
    except (EOFError, KeyboardInterrupt):
        key = ""
    if not key:
        raise SystemExit("未提供 API Key，退出。")
    return key


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="czsc-analyze",
        description="输入股票代码，生成缠论结构 HTML 报告",
    )
    parser.add_argument("ticker", nargs="?", help="股票代码，如 001230 / 001230.SZ / 600519")
    parser.add_argument("--key", help="同花顺 API Key（也可用环境变量 HITHINK_FINANCE_API_KEY）")
    parser.add_argument(
        "--csv",
        help="离线模式：读取本地 CSV（列 dt,symbol,open,close,high,low,vol,amount），不联网、不需要 Key",
    )
    parser.add_argument("--sdt", default="20190101", help="起始日期，默认 20190101")
    parser.add_argument("--edt", default=None, help="结束日期，默认今天")
    parser.add_argument("--adjust", default="forward", choices=["forward", "backward", "none"])
    parser.add_argument("--outdir", default=".", help="输出目录，默认当前目录")
    parser.add_argument("--max-bi-num", type=int, default=500, help="笔数上限，默认 500")
    parser.add_argument("--tail-bars", type=int, default=500, help="图上显示最后 N 根，默认 500")
    parser.add_argument("--open", action="store_true", help="生成后自动打开浏览器")
    args = parser.parse_args()

    import os

    os.environ["CZSC_MAX_BI_NUM"] = str(args.max_bi_num)

    import pandas as pd

    if args.csv:
        df = pd.read_csv(args.csv, parse_dates=["dt"]).sort_values("dt").reset_index(drop=True)
        if "symbol" in df.columns and df["symbol"].notna().any():
            thscode = args.ticker or str(df["symbol"].dropna().iloc[0])
        else:
            thscode = args.ticker or "LOCAL"
        name = None
        print(f"[1/3] 读取本地数据 {args.csv} ...")
        print(f"      {len(df)} 根日线  {df['dt'].min().date()} ~ {df['dt'].max().date()}")
    else:
        if not args.ticker:
            parser.error("需要股票代码，或用 --csv 指定本地数据文件")
        thscode = normalize_ticker(args.ticker)
        api_key = args.key or resolve_api_key() or ask_key()
        name = fetch_ticker_name(thscode, api_key)
        edt = args.edt or pd.Timestamp.today().strftime("%Y%m%d")
        label = f"{thscode} {name}".strip() if name else thscode
        print(f"[1/3] 取数 {label} {args.sdt} ~ {edt} ...")
        df = fetch_daily(thscode, args.sdt, edt, adjust=args.adjust, api_key=api_key)
        print(f"      {len(df)} 根日线  {df['dt'].min().date()} ~ {df['dt'].max().date()}")

    label = f"{thscode} {name}".strip() if name else thscode

    from czsc import CZSC, Freq, format_standard_kline, get_zs_seq

    print("[2/3] 计算缠论结构 ...")
    bars = format_standard_kline(df, freq=Freq.D)
    c = CZSC(bars)
    print(f"      K线 {len(c.bars_raw)}  分型 {len(c.fx_list)}  笔 {len(c.bi_list)}")

    zs = get_zs_seq(c.bi_list)
    if zs:
        last = zs[-1]
        print(f"      最近中枢 {last.sdt.date()} ~ {last.edt.date()}  [{last.zd:.2f}, {last.zg:.2f}]")

    print("[3/3] 生成 HTML ...")
    from czsc.utils.plotting.lightweight import plot_czsc

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    html_path = decorate_output(str(outdir), thscode.split(".")[0], name, "daily", ".html")
    plot_czsc(c, output="html", path=html_path, title=f"{label} · 日线缠论结构", tail_bars=args.tail_bars)

    csv_path = decorate_output(str(outdir), thscode.split(".")[0], name, "daily", ".csv")
    df.to_csv(csv_path, index=False)

    print()
    print(f"完成：{html_path}")
    print(f"数据：{csv_path}")
    if args.open:
        webbrowser.open(html_path.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
