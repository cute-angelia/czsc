"""打包用的 wbt 替身（仅覆盖 czsc 导入期用到的符号）。

为什么需要它
------------
``czsc/__init__.py`` 和 ``czsc/traders``、``czsc/mock`` 在导入期就从 ``wbt``
导入 ``WeightBacktest`` / ``daily_performance`` / ``top_drawdowns`` /
``mock_symbol_kline`` / ``mock_weights``。而 ``wbt`` 依赖 ``polars`` +
``pyarrow``，两者在打包产物里占 260MB 以上。

本工具只做「取数 → 缠论结构 → HTML」，不涉及回测或造数。因此打包时用本替身
遮蔽真实的 ``wbt``，让产物从 ~450MB 降到 ~140MB。

限制：产物中**回测与模拟数据功能不可用**，调用会抛 NotImplementedError。
仅用于 ``scripts/build_binary.sh`` 通过 ``--paths`` 前置遮蔽，不影响开发环境。
"""

from __future__ import annotations

import pandas as pd


class _Unavailable:
    """占位对象：任何实际的属性访问或调用都明确报错。"""

    def __init__(self, name: str) -> None:
        self._name = name

    def __call__(self, *args, **kwargs):
        raise NotImplementedError(f"{self._name} 未包含在精简打包产物中，请使用完整环境运行")

    def __getattr__(self, item):
        raise NotImplementedError(f"{self._name} 未包含在精简打包产物中，请使用完整环境运行")


class WeightBacktest(_Unavailable):
    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError("回测功能（WeightBacktest）未包含在精简打包产物中")


def daily_performance(*args, **kwargs):
    raise NotImplementedError("daily_performance 未包含在精简打包产物中")


def top_drawdowns(*args, **kwargs):
    raise NotImplementedError("top_drawdowns 未包含在精简打包产物中")


def log_strategy_info(*args, **kwargs):
    raise NotImplementedError("log_strategy_info 未包含在精简打包产物中")


def generate_backtest_report(*args, **kwargs):
    raise NotImplementedError("generate_backtest_report 未包含在精简打包产物中")


class BacktestResult(_Unavailable):
    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError("BacktestResult 未包含在精简打包产物中")


__all__ = [
    "WeightBacktest",
    "daily_performance",
    "top_drawdowns",
    "log_strategy_info",
    "generate_backtest_report",
    "BacktestResult",
]
