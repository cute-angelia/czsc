#!/usr/bin/env python3
"""从同花顺金融数据服务取日线 K 线，转换为 czsc 标准 K 线数据。

数据源：Financial-API 仓库（同花顺官方），接口契约见
``docs/api/a-share/prices.md`` 的「历史 K 线」：

    GET /api/a-share/prices/historical?thscode=600519.SH&interval=1d&start=..&end=..

接口硬约束（本脚本已处理）：
- 单次请求仅一个 thscode；
- ``[start, end]`` 跨度不超过 10 年，超出自动分片并按时序拼接；
- 业务成功需 HTTP 200 且响应体 ``code == 0``。

凭据解析顺序与同花顺 SDK 一致：
1. 环境变量 ``HITHINK_FINANCE_API_KEY``
2. ``~/Library/Application Support/hithink-finance/credentials.env``（macOS）
3. 兼容旧变量 ``FUYAO_TOKEN`` / ``API_KEY``

用法：

    export HITHINK_FINANCE_API_KEY=your-key

    # 输出到目录：文件名自动带标的简称 → 001230_劲旅环境_daily.csv / .html
    uv run --no-sync python scripts/hithink_fetch.py \
        --thscode 001230.SZ --sdt 20210101 --max-bi-num 500 \
        -o docs/examples/_output/ --plot docs/examples/_output/

    # 指定文件名：简称也会被补进去
    #   /tmp/600519_daily.csv → /tmp/600519_贵州茅台_daily.csv
    uv run --no-sync python scripts/hithink_fetch.py \
        --thscode 600519.SH --sdt 20200101 --edt 20260101 \
        -o /tmp/600519_daily.csv --plot /tmp/600519_daily.html

    # 只看缠论统计，不落盘
    uv run --no-sync python scripts/hithink_fetch.py \
        --thscode 600519.SH --sdt 20240101 --edt 20260101

拿到日线后，czsc 侧就是标准三步：``format_standard_kline(df, freq=Freq.D)`` →
``CZSC(bars)`` → 分型/笔/中枢。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pandas as pd
import requests

BASE_URL = "https://fuyao.aicubes.cn"
HISTORICAL_PATH = "/api/a-share/prices/historical"
TICKER_PATH = "/api/meta/tickers/search"
CANONICAL_API_KEY_ENV = "HITHINK_FINANCE_API_KEY"
LEGACY_API_KEY_ENVS = ("FUYAO_TOKEN", "API_KEY")
TEN_YEARS_DAYS = 3653

STD_COLUMNS = ["dt", "symbol", "open", "close", "high", "low", "vol", "amount"]


def credential_file_path() -> Path:
    """同花顺 SDK 的用户级凭据文件位置（按平台）。"""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "hithink-finance" / "credentials.env"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "hithink-finance" / "credentials.env"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "hithink-finance" / "credentials.env"


def resolve_api_key() -> str | None:
    """按 SDK 一致顺序解析 API Key；不打印、不落盘。"""
    key = os.environ.get(CANONICAL_API_KEY_ENV, "").strip()
    if key:
        return key

    path = credential_file_path()
    if path.exists():
        try:
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() == CANONICAL_API_KEY_ENV and value.strip():
                    return value.strip()
        except OSError:
            pass

    for name in LEGACY_API_KEY_ENVS:
        legacy = os.environ.get(name, "").strip()
        if legacy:
            return legacy
    return None


_ILLEGAL_FILENAME_CHARS = str.maketrans({c: "_" for c in '/\\:*?"<>|'})


def fetch_ticker_name(thscode: str, api_key: str) -> str | None:
    """查询标的简称（如 001230.SZ -> 劲旅环境）。失败返回 None，不影响取数。

    先按带后缀的完整代码查（裸代码会匹配到其它交易所的同号标的，
    如 000001 默认命中平安银行而非上证指数），查不到再退回裸代码。
    """
    code = thscode.split(".")[0]
    for query in (thscode, code):
        try:
            resp = requests.get(
                f"{BASE_URL}{TICKER_PATH}",
                params={"q": query},
                headers={"X-api-key": api_key},
                timeout=10,
            )
            if resp.status_code != 200:
                continue
            payload = resp.json()
            if payload.get("code") != 0:
                continue
            for item in (payload.get("data") or {}).get("item") or []:
                if str(item.get("thscode", "")).upper() == thscode.upper():
                    name = str(item.get("name") or "").strip()
                    return name.translate(_ILLEGAL_FILENAME_CHARS) or None
        except Exception:
            continue
    return None


def decorate_output(arg: str, code: str, name: str | None, default_stem: str, suffix: str) -> Path:
    """让输出文件名带上标的简称，便于区分。

    - 传目录（或以 ``/`` 结尾）→ 自动生成 ``{code}_{name}_{default_stem}.{suffix}``
    - 传文件路径 → 在文件名中补上简称，已有则不重复添加

    示例：``001230_daily.csv`` → ``001230_劲旅环境_daily.csv``
    """
    path = Path(arg)
    if arg.endswith(("/", os.sep)) or (path.exists() and path.is_dir()):
        stem = f"{code}_{name}_{default_stem}" if name else f"{code}_{default_stem}"
        return path / f"{stem}{suffix}"
    stem = path.stem
    if name and name not in stem:
        stem = stem.replace(code, f"{code}_{name}", 1) if code in stem else f"{code}_{name}_{stem}"
    return path.with_name(f"{stem}{path.suffix or suffix}")


def _fetch_window(thscode: str, start_ms: int, end_ms: int, adjust: str, api_key: str) -> list[dict]:
    """取单个不超过 10 年的窗口，返回原始 K 线列表。"""
    params = {
        "thscode": thscode,
        "interval": "1d",
        "start": start_ms,
        "end": end_ms,
        "adjust": adjust,
    }
    resp = requests.get(
        f"{BASE_URL}{HISTORICAL_PATH}",
        params=params,
        headers={"X-api-key": api_key},
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")

    payload = resp.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"业务错误 code={payload.get('code')}: {payload.get('message')}")

    data = payload.get("data") or {}
    return data.get("item") or []


def fetch_daily(thscode: str, sdt: str, edt: str, adjust: str = "forward", api_key: str | None = None) -> pd.DataFrame:
    """取日线并转换为 czsc 标准 8 列 DataFrame。

    参数:
        thscode: 带交易所后缀的代码，如 ``600519.SH``
        sdt / edt: ``YYYYMMDD`` 或 ISO 日期字符串
        adjust: ``forward``（前复权）/ ``backward`` / ``none``
        api_key: 缺省走 :func:`resolve_api_key`

    返回:
        DataFrame，列固定为 ``dt, symbol, open, close, high, low, vol, amount``
    """
    key = api_key or resolve_api_key()
    if not key:
        raise SystemExit(
            "缺少同花顺 API Key。请设置环境变量 HITHINK_FINANCE_API_KEY，"
            "或在 https://fuyao.aicubes.cn/admin/ 获取后写入\n"
            f"  {credential_file_path()}\n"
            f"  文件内容形如：{CANONICAL_API_KEY_ENV}=your-key"
        )

    start = pd.Timestamp(sdt)
    end = pd.Timestamp(edt)
    if end < start:
        raise ValueError(f"结束日期早于起始日期：{sdt} > {edt}")

    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)

    records: list[dict] = []
    cursor = start
    while cursor <= end:
        window_end = min(cursor + pd.Timedelta(days=TEN_YEARS_DAYS), end)
        records.extend(
            _fetch_window(thscode, int(cursor.timestamp() * 1000), int(window_end.timestamp() * 1000), adjust, key)
        )
        cursor = window_end + pd.Timedelta(days=1)

    if not records:
        raise RuntimeError(f"{thscode} 在 {sdt}~{edt} 区间无数据（检查代码后缀与权限）")

    raw = pd.DataFrame.from_records(records)
    df = pd.DataFrame(
        {
            # date_ms 是 Asia/Shanghai 当日 00:00 的毫秒时间戳，直接按 UTC 解析会整体
            # 前移一天并落到 16:00。czsc 的日线约定是「当日 00:00 的 naive 时间」，
            # 与 mock 数据一致，因此先转上海时区再取日期、去掉时区。
            "dt": pd.to_datetime(raw["date_ms"], unit="ms", utc=True)
            .dt.tz_convert("Asia/Shanghai")
            .dt.normalize()
            .dt.tz_localize(None),
            "symbol": thscode,
            "open": raw["open_price"],
            "close": raw["close_price"],
            "high": raw["high_price"],
            "low": raw["low_price"],
            "vol": raw["volume"],
            "amount": raw["turnover"],
        }
    )
    df = df[STD_COLUMNS].drop_duplicates(subset=["dt"]).sort_values("dt").reset_index(drop=True)
    return df


def main() -> int:
    parser = argparse.ArgumentParser(description="同花顺日线 → czsc 标准 K 线")
    parser.add_argument("--thscode", required=True, help="带后缀的代码，如 600519.SH / 000001.SZ")
    parser.add_argument("--sdt", default="20200101", help="起始日期，默认 20200101")
    parser.add_argument("--edt", default=None, help="结束日期，默认今天")
    parser.add_argument("--adjust", default="forward", choices=["forward", "backward", "none"], help="复权方式")
    parser.add_argument("-o", "--output", help="输出 CSV 路径或目录；文件名会自动带上标的简称。缺省不落盘")
    parser.add_argument("--plot", help="输出缠论结构 HTML 路径或目录；文件名会自动带上标的简称")
    parser.add_argument("--tail-bars", type=int, default=300, help="绘图只保留最后 N 根")
    parser.add_argument(
        "--max-bi-num",
        type=int,
        default=None,
        help="笔数量上限（对应 CZSC_MAX_BI_NUM，默认 50）。超过上限时 CZSC 会丢弃最旧的 K 线，长周期分析需调大",
    )
    args = parser.parse_args()

    if args.max_bi_num:
        os.environ["CZSC_MAX_BI_NUM"] = str(args.max_bi_num)

    edt = args.edt or pd.Timestamp.today().strftime("%Y%m%d")
    api_key = resolve_api_key()
    name = fetch_ticker_name(args.thscode, api_key) if api_key else None
    code = args.thscode.split(".")[0]
    label = f"{args.thscode} {name}".strip() if name else args.thscode
    df = fetch_daily(args.thscode, args.sdt, edt, adjust=args.adjust, api_key=api_key)

    span = f"{df['dt'].min().date()} ~ {df['dt'].max().date()}"
    print(f"[数据] {label}  日线 {len(df)} 根  {span}  复权={args.adjust}")

    if args.output:
        out = decorate_output(args.output, code, name, "daily", ".csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False)
        print(f"[导出] {out}")

    from czsc import CZSC, Freq, format_standard_kline

    bars = format_standard_kline(df, freq=Freq.D)
    c = CZSC(bars)
    print(f"[缠论] 原始K线={len(c.bars_raw)}  无包含K线={len(c.bars_ubi)}  分型={len(c.fx_list)}  笔={len(c.bi_list)}")

    if args.plot:
        from czsc.utils.plotting.lightweight import plot_czsc

        path = decorate_output(args.plot, code, name, "daily", ".html")
        path.parent.mkdir(parents=True, exist_ok=True)
        plot_czsc(c, output="html", path=path, title=f"{label} · 日线缠论结构", tail_bars=args.tail_bars)
        print(f"[绘图] {path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
