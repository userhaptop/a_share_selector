from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd


def now_shanghai(tz_name: str = "Asia/Shanghai") -> datetime:
    return datetime.now(ZoneInfo(tz_name))


def trading_date_str(tz_name: str = "Asia/Shanghai") -> str:
    return now_shanghai(tz_name).strftime("%Y-%m-%d")


def ymd_str(days_ago: int = 0, tz_name: str = "Asia/Shanghai") -> str:
    return (now_shanghai(tz_name) - pd.Timedelta(days=days_ago)).strftime("%Y%m%d")


def ensure_numeric(df: pd.DataFrame, columns: Iterable[str]) -> pd.DataFrame:
    for col in columns:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def safe_pct(numerator: float, denominator: float) -> float:
    if denominator in (0, None) or pd.isna(denominator):
        return np.nan
    return numerator / denominator


def slope_positive(series: pd.Series, window: int = 3) -> bool:
    clean = series.dropna()
    if len(clean) < window:
        return False
    recent = clean.iloc[-window:]
    return bool(recent.iloc[-1] > recent.iloc[0])


def is_st_name(name: str) -> bool:
    name = str(name).upper().replace(" ", "")
    return "ST" in name or "*ST" in name


def board_of(symbol: str) -> str:
    symbol = str(symbol)
    if symbol.startswith(("300", "301")):
        return "cyb"
    if symbol.startswith("688"):
        return "kcb"
    if symbol.startswith(("8", "4")):
        return "bj"
    return "main"


def approx_limit_up_pct(symbol: str, name: str = "") -> float:
    if is_st_name(name):
        return 4.8
    board = board_of(symbol)
    if board in {"cyb", "kcb"}:
        return 19.8
    if board == "bj":
        return 29.8
    return 9.8


def write_text(path: str | Path, content: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
