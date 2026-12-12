"""``wbt.mock`` 的替身，只为满足 czsc.mock 的导入期依赖。"""

from __future__ import annotations


def mock_symbol_kline(*args, **kwargs):
    raise NotImplementedError("模拟行情（mock_symbol_kline）未包含在精简打包产物中")


def mock_weights(*args, **kwargs):
    raise NotImplementedError("模拟权重（mock_weights）未包含在精简打包产物中")


__all__ = ["mock_symbol_kline", "mock_weights"]
