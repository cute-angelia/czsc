"""czsc 缠论计算 HTTP 服务。

为后台系统提供无状态缠论结构分析接口：
- GET  /health       健康检查
- POST /api/analyze  输入日线标准 OHLCV 序列，返回指定周期的缠论结构（K线/均线/分型/笔/中枢/买点/MACD/默认一买波段）
"""

from __future__ import annotations

import math
import os
from typing import Any, Literal

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import czsc
from czsc import CZSC, Freq, format_standard_kline, get_zs_seq, resample_bars
from czsc._native import signals
from czsc._native.ta import sma as _sma_rust
from czsc.utils.plotting._macd import compute_macd

app = FastAPI(title="CZSC Analysis Service", version="1.0.0")

_FREQ_MAP: dict[str, Freq] = {
    "1d": Freq.D,
    "1w": Freq.W,
    "1mo": Freq.M,
}


class BarInput(BaseModel):
    dt: str = Field(..., description="交易日期，格式 YYYY-MM-DD")
    open: float
    high: float
    low: float
    close: float
    vol: float = 0.0
    amount: float = 0.0


class AnalyzeRequest(BaseModel):
    symbol: str = Field(..., description="股票代码，如 600519.SH")
    name: str = ""
    freq: Literal["1d", "1w", "1mo"] = "1d"
    max_bi_num: int = Field(default=500, ge=20, le=5000)
    bars: list[BarInput]


def _fmt_date(dt: Any) -> str:
    return pd.Timestamp(dt).strftime("%Y-%m-%d")


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, 4)


def _build_sma_series(times: list[str], close_arr: np.ndarray, period: int) -> list[dict[str, Any]]:
    if close_arr.size < period:
        return []
    arr = np.asarray(_sma_rust(close_arr, n=period), dtype=float)
    if arr.shape[0] != close_arr.shape[0]:
        padded = np.full_like(close_arr, np.nan, dtype=float)
        padded[-arr.shape[0] :] = arr
        arr = padded

    out: list[dict[str, Any]] = []
    for t, v in zip(times, arr):
        sv = _safe_float(v)
        if sv is not None:
            out.append({"time": t, "value": sv})
    return out


def _scan_signals(
    c: CZSC,
    candles: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """扫描历史笔买点：一买（供黄金分割波段选择）及二买/三买标记。"""
    first_buys: list[dict[str, Any]] = []
    buy_signals: list[dict[str, Any]] = []
    seen_b1_dates: set[str] = set()
    seen_sig_keys: set[tuple[str, str]] = set()

    total_bis = len(c.bi_list)
    if total_bis < 5:
        return first_buys, buy_signals

    for di in range(1, max(1, total_bis - 3)):
        bi = c.bi_list[-di]
        bi_date = _fmt_date(bi.edt)
        bi_dir = str(bi.direction)

        # 一买判定：cxt_first_buy_V221126 检查从倒数第 di 笔往前 5~21 笔的底背驰结构
        res1 = signals.call_signal("cxt_first_buy_V221126", c, {"di": di})
        if res1 and res1[0].v1 == "一买" and bi_date not in seen_b1_dates:
            seen_b1_dates.add(bi_date)
            low_price = float(bi.low)
            after_bars = [b for b in candles if b["time"] >= bi_date]
            peak_bar = max(after_bars, key=lambda x: x["high"]) if after_bars else None
            peak_high = float(peak_bar["high"]) if peak_bar else float(bi.high)
            peak_date = str(peak_bar["time"]) if peak_bar else bi_date
            rise_pct = round((peak_high - low_price) / low_price * 100, 2) if low_price > 0 else 0.0
            first_buys.append(
                {
                    "id": f"1B-{bi_date}",
                    "date": bi_date,
                    "price": round(low_price, 4),
                    "bi_count_label": str(res1[0].v2),
                    "peak_date": peak_date,
                    "peak_high": round(peak_high, 4),
                    "rise_pct": rise_pct,
                }
            )
            if (bi_date, "1B") not in seen_sig_keys:
                seen_sig_keys.add((bi_date, "1B"))
                buy_signals.append(
                    {
                        "time": bi_date,
                        "kind": "1B",
                        "label": f"一买({res1[0].v2})",
                        "price": round(low_price, 4),
                    }
                )

        # 二买判定（向下笔末端）
        if "向下" in bi_dir:
            res2 = signals.call_signal(
                "cxt_second_bs_V230320",
                c,
                {"di": di, "ma_type": "SMA", "timeperiod": 21},
            )
            if res2 and res2[0].v1 == "二买" and (bi_date, "2B") not in seen_sig_keys:
                seen_sig_keys.add((bi_date, "2B"))
                buy_signals.append(
                    {
                        "time": bi_date,
                        "kind": "2B",
                        "label": "二买",
                        "price": round(float(bi.low), 4),
                    }
                )

        # 三买判定
        res3 = signals.call_signal("cxt_third_buy_V230228", c, {"di": di})
        if res3 and res3[0].v1 == "三买" and (bi_date, "3B") not in seen_sig_keys:
            seen_sig_keys.add((bi_date, "3B"))
            buy_signals.append(
                {
                    "time": bi_date,
                    "kind": "3B",
                    "label": "三买",
                    "price": round(float(bi.low), 4),
                }
            )

    first_buys.sort(key=lambda x: x["date"], reverse=True)
    buy_signals.sort(key=lambda x: x["time"])
    return first_buys, buy_signals


def _resolve_default_wave(
    first_buys: list[dict[str, Any]],
    c: CZSC,
    candles: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not candles:
        return None

    if first_buys:
        latest_fb = first_buys[0]
        return {
            "source": "first_buy",
            "id": latest_fb["id"],
            "label": f"一买 ({latest_fb['date']} · {latest_fb['bi_count_label']})",
            "low_date": latest_fb["date"],
            "low_price": latest_fb["price"],
            "high_date": latest_fb["peak_date"],
            "high_price": latest_fb["peak_high"],
        }

    # 兜底：取区间最低底分型（若无底分型取全部 K 线最低点）及该日之后最高点
    bottom_fxs = [fx for fx in c.fx_list if "底" in str(fx.mark)]
    if bottom_fxs:
        min_fx = min(bottom_fxs, key=lambda x: float(x.low))
        low_date = _fmt_date(min_fx.dt)
        low_price = float(min_fx.low)
        source_label = f"区间最低底分型 ({low_date} · 未识别到标准一买)"
    else:
        min_bar = min(candles, key=lambda x: x["low"])
        low_date = str(min_bar["time"])
        low_price = float(min_bar["low"])
        source_label = f"区间最低价 ({low_date} · 未识别到标准一买)"

    after_bars = [b for b in candles if b["time"] >= low_date]
    peak_bar = max(after_bars, key=lambda x: x["high"]) if after_bars else max(candles, key=lambda x: x["high"])
    high_date = str(peak_bar["time"])
    high_price = float(peak_bar["high"])

    if high_price <= low_price:
        min_bar = min(candles, key=lambda x: x["low"])
        max_bar = max(candles, key=lambda x: x["high"])
        low_date, low_price = str(min_bar["time"]), float(min_bar["low"])
        high_date, high_price = str(max_bar["time"]), float(max_bar["high"])
        source_label = f"区间高低点 ({low_date} → {high_date})"

    return {
        "source": "fallback_low",
        "id": f"fallback-{low_date}",
        "label": source_label,
        "low_date": low_date,
        "low_price": round(low_price, 4),
        "high_date": high_date,
        "high_price": round(high_price, 4),
    }


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": getattr(czsc, "__version__", "unknown")}


@app.post("/api/analyze")
def analyze(req: AnalyzeRequest) -> dict[str, Any]:
    if len(req.bars) < 10:
        raise HTTPException(status_code=400, detail=f"K线数量不足（当前 {len(req.bars)} 根，至少需要 10 根）")

    records = [
        {
            "dt": pd.Timestamp(b.dt),
            "symbol": req.symbol,
            "open": float(b.open),
            "close": float(b.close),
            "high": float(b.high),
            "low": float(b.low),
            "vol": float(b.vol),
            "amount": float(b.amount),
        }
        for b in req.bars
    ]
    df = (
        pd.DataFrame.from_records(records)
        .drop_duplicates(subset=["dt"])
        .sort_values("dt")
        .reset_index(drop=True)
    )

    target_freq = _FREQ_MAP[req.freq]
    os.environ["CZSC_MAX_BI_NUM"] = str(req.max_bi_num)

    daily_bars = format_standard_kline(df, freq=Freq.D)
    if target_freq == Freq.D:
        raw_bars = daily_bars
    else:
        raw_bars = resample_bars(daily_bars, target_freq)

    if len(raw_bars) < 5:
        raise HTTPException(status_code=400, detail=f"重采样为 {req.freq} 后 K 线不足（{len(raw_bars)} 根）")

    c = CZSC(raw_bars)

    candles: list[dict[str, Any]] = []
    volume: list[dict[str, Any]] = []
    times: list[str] = []
    closes: list[float] = []

    for b in c.bars_raw:
        t = _fmt_date(b.dt)
        o, h, l, cl, vol = float(b.open), float(b.high), float(b.low), float(b.close), float(b.vol)
        times.append(t)
        closes.append(cl)
        candles.append(
            {
                "time": t,
                "open": round(o, 4),
                "high": round(h, 4),
                "low": round(l, 4),
                "close": round(cl, 4),
                "volume": round(vol, 2),
            }
        )
        volume.append({"time": t, "value": round(vol, 2), "up": cl >= o})

    close_arr = np.asarray(closes, dtype=float)
    sma5 = _build_sma_series(times, close_arr, 5)
    sma20 = _build_sma_series(times, close_arr, 20)

    diff, dea, macd_hist = compute_macd(close_arr)
    macd = {
        "diff": [{"time": t, "value": float(v)} for t, v in zip(times, diff) if not math.isnan(float(v))],
        "dea": [{"time": t, "value": float(v)} for t, v in zip(times, dea) if not math.isnan(float(v))],
        "hist": [{"time": t, "value": float(v)} for t, v in zip(times, macd_hist) if not math.isnan(float(v))],
    }

    # 分型连线（同日去重保留首次出现）
    fx_seen: set[str] = set()
    fx_line: list[dict[str, Any]] = []
    for fx in sorted(c.fx_list, key=lambda x: x.dt):
        t = _fmt_date(fx.dt)
        if t in fx_seen:
            continue
        fx_seen.add(t)
        fx_line.append({"time": t, "value": round(float(fx.fx), 4), "mark": str(fx.mark)})

    # 笔端点连线（同日去重保留后者）
    bi_dedup: dict[str, dict[str, Any]] = {}
    bis = list(c.bi_list)
    if bis:
        for bi in bis:
            t_a = _fmt_date(bi.fx_a.dt)
            bi_dedup[t_a] = {"time": t_a, "value": round(float(bi.fx_a.fx), 4)}
        last_t = _fmt_date(bis[-1].fx_b.dt)
        bi_dedup[last_t] = {"time": last_t, "value": round(float(bis[-1].fx_b.fx), 4)}
    bi_line = sorted(bi_dedup.values(), key=lambda x: x["time"])

    # 中枢序列
    zs_seq = [z for z in get_zs_seq(bis) if z.is_valid() and len(z.bis) >= 3]
    zs_list = [
        {
            "sdt": _fmt_date(z.sdt),
            "edt": _fmt_date(z.edt),
            "zd": round(float(z.zd), 4),
            "zg": round(float(z.zg), 4),
            "dd": round(float(z.dd), 4),
            "gg": round(float(z.gg), 4),
            "zz": round(float(z.zz), 4),
            "bi_count": len(z.bis),
            "sdir": str(z.sdir),
            "edir": str(z.edir),
        }
        for z in zs_seq
    ]

    first_buys, buy_signals = _scan_signals(c, candles)
    default_wave = _resolve_default_wave(first_buys, c, candles)

    return {
        "symbol": req.symbol,
        "name": req.name,
        "freq": req.freq,
        "stats": {
            "bars_raw": len(c.bars_raw),
            "bars_ubi": len(c.bars_ubi),
            "fx_count": len(c.fx_list),
            "bi_count": len(c.bi_list),
            "zs_count": len(zs_list),
            "first_buy_count": len(first_buys),
        },
        "candles": candles,
        "sma5": sma5,
        "sma20": sma20,
        "fx_line": fx_line,
        "bi_line": bi_line,
        "zs_list": zs_list,
        "volume": volume,
        "macd": macd,
        "first_buys": first_buys,
        "buy_signals": buy_signals,
        "default_wave": default_wave,
    }
