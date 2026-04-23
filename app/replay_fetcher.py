from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from threading import local
from typing import Any

import pandas as pd
from pytdx.hq import TdxHq_API

from .data_fetcher import get_daily_hist, get_finance_info, get_spot_snapshot

TDX_SERVERS = [
    ("180.153.18.172", 80),
    ("119.147.212.81", 7709),
    ("119.147.212.83", 7709),
    ("218.75.126.9", 7709),
    ("123.125.108.24", 7709),
]

_thread_local = local()


def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    for col in candidates:
        if col in df.columns:
            return col
    return None


def _normalize_trade_date(trade_date: str) -> str:
    return pd.to_datetime(trade_date).strftime("%Y-%m-%d")


def _trade_date_to_int(trade_date: str) -> int:
    return int(pd.to_datetime(trade_date).strftime("%Y%m%d"))


def _normalize_cutoff_time(cutoff_time: str) -> str:
    cutoff_time = str(cutoff_time).strip()
    if len(cutoff_time) == 5:
        return cutoff_time + ":00"
    return cutoff_time


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if pd.isna(value):
            return default
        return float(value)
    except Exception:
        return default


def _minutes_elapsed(cutoff_time: str) -> int:
    cutoff_time = _normalize_cutoff_time(cutoff_time)
    h, m, _ = [int(x) for x in cutoff_time.split(":")]
    total = h * 60 + m

    morning_start = 9 * 60 + 30
    morning_end = 11 * 60 + 30
    afternoon_start = 13 * 60
    afternoon_end = 15 * 60

    if total <= morning_start:
        return 1
    if total <= morning_end:
        return max(1, total - morning_start + 1)
    if total < afternoon_start:
        return 120
    if total <= afternoon_end:
        return 120 + (total - afternoon_start + 1)
    return 240


def _progress_ratio(cutoff_time: str) -> float:
    minutes = _minutes_elapsed(cutoff_time)
    return max(1.0 / 240.0, min(minutes / 240.0, 1.0))


def _market_from_stock_code(code: str) -> int:
    code = str(code).zfill(6)
    if code.startswith(("5", "6", "9")):
        return 1
    return 0


def _market_from_index_code(code: str) -> int:
    code = str(code).zfill(6)
    if code in {"000001", "000016", "000300", "000905", "000852", "000688"}:
        return 1
    if code.startswith("399"):
        return 0
    if code.startswith("000"):
        return 1
    return _market_from_stock_code(code)


def _get_thread_api() -> TdxHq_API:
    api = getattr(_thread_local, "api", None)
    if api is not None:
        return api

    last_error = None
    for ip, port in TDX_SERVERS:
        try:
            client = TdxHq_API()
            ok = client.connect(ip, port)
            if ok:
                _thread_local.api = client
                _thread_local.server = (ip, port)
                return client
        except Exception as e:  # noqa: BLE001
            last_error = e

    raise RuntimeError(f"无法连接任意 pytdx 行情服务器: {last_error}")


def _make_trading_time_labels(trade_date: str, n: int) -> pd.DatetimeIndex:
    """
    为历史分时补齐时间标签。

    常见情况：
    - 240 根：09:31-11:30, 13:01-15:00
    - 241 根：09:30-11:30, 13:01-15:00
    - 242 根：09:30-11:30, 13:00-15:00

    其余长度：
    - <240: 使用 240 标准序列前 n 根
    - >242: 截断到可映射部分
    """
    trade_date = _normalize_trade_date(trade_date)

    seq_240 = list(pd.date_range(f"{trade_date} 09:31:00", f"{trade_date} 11:30:00", freq="1min"))
    seq_240 += list(pd.date_range(f"{trade_date} 13:01:00", f"{trade_date} 15:00:00", freq="1min"))

    seq_241 = list(pd.date_range(f"{trade_date} 09:30:00", f"{trade_date} 11:30:00", freq="1min"))
    seq_241 += list(pd.date_range(f"{trade_date} 13:01:00", f"{trade_date} 15:00:00", freq="1min"))

    seq_242 = list(pd.date_range(f"{trade_date} 09:30:00", f"{trade_date} 11:30:00", freq="1min"))
    seq_242 += list(pd.date_range(f"{trade_date} 13:00:00", f"{trade_date} 15:00:00", freq="1min"))

    if n == 240:
        return pd.DatetimeIndex(seq_240)
    if n == 241:
        return pd.DatetimeIndex(seq_241)
    if n == 242:
        return pd.DatetimeIndex(seq_242)
    if n < 240:
        return pd.DatetimeIndex(seq_240[:n])

    full_seq = seq_242
    if n <= len(full_seq):
        return pd.DatetimeIndex(full_seq[:n])
    return pd.DatetimeIndex(full_seq)


def _ensure_datetime_and_time(df: pd.DataFrame, trade_date: str) -> pd.DataFrame:
    """
    兼容多种分钟数据字段格式：
    1) datetime
    2) time
    3) hour + minute
    4) minute / trade_time（文本时间）
    5) 仅有 price + vol（按交易时段分钟顺序自动补时间）
    """
    out = df.copy()

    if "datetime" in out.columns:
        dt_series = pd.to_datetime(out["datetime"])

    elif "time" in out.columns:
        time_text = out["time"].astype(str).str.strip()
        time_text = time_text.where(time_text.str.len() != 5, time_text + ":00")
        dt_series = pd.to_datetime(trade_date + " " + time_text)

    elif "hour" in out.columns and "minute" in out.columns:
        hh = pd.to_numeric(out["hour"], errors="coerce").fillna(0).astype(int)
        mm = pd.to_numeric(out["minute"], errors="coerce").fillna(0).astype(int)
        time_text = hh.map(lambda x: f"{x:02d}") + ":" + mm.map(lambda x: f"{x:02d}") + ":00"
        dt_series = pd.to_datetime(trade_date + " " + time_text)

    else:
        time_col = _find_col(out, ["minute", "trade_time"])
        if time_col is not None:
            time_text = out[time_col].astype(str).str.strip()
            has_colon = time_text.str.contains(":")
            if has_colon.any():
                time_text = time_text.where(time_text.str.len() != 5, time_text + ":00")
                dt_series = pd.to_datetime(trade_date + " " + time_text)
            else:
                dt_series = _make_trading_time_labels(trade_date, len(out))
        else:
            dt_series = _make_trading_time_labels(trade_date, len(out))

    out["datetime"] = dt_series
    out["time"] = out["datetime"].dt.strftime("%H:%M:%S")
    return out


def _normalize_minute_df(df: pd.DataFrame, trade_date: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(
            columns=["datetime", "time", "price", "close", "vol", "volume", "amount", "avg_price"]
        )

    out = df.copy()
    out = _ensure_datetime_and_time(out, trade_date)

    price_col = _find_col(out, ["price", "close", "last", "latest"])
    if price_col is None:
        raise ValueError(f"分钟数据缺少价格字段，现有列: {list(out.columns)}")

    vol_col = _find_col(out, ["vol", "volume"])
    amount_col = _find_col(out, ["amount", "amt", "turnover"])

    out["price"] = pd.to_numeric(out[price_col], errors="coerce")
    out["close"] = out["price"]

    if vol_col is not None:
        out["vol"] = pd.to_numeric(out[vol_col], errors="coerce").fillna(0.0)
    else:
        out["vol"] = 0.0
    out["volume"] = out["vol"]

    if amount_col is not None:
        out["amount"] = pd.to_numeric(out[amount_col], errors="coerce").fillna(0.0)
    else:
        out["amount"] = 0.0

    if "avg_price" in out.columns:
        out["avg_price"] = pd.to_numeric(out["avg_price"], errors="coerce")
    else:
        # 历史接口很多情况下没有 amount/avg_price，直接回退到当前分钟价，避免 pd.NA -> float 异常
        out["avg_price"] = out["price"]

    out["avg_price"] = pd.to_numeric(out["avg_price"], errors="coerce")
    out["avg_price"] = out["avg_price"].fillna(out["price"]).ffill().bfill()

    out = out.dropna(subset=["datetime", "price"]).copy()
    out = out.sort_values("datetime").reset_index(drop=True)
    return out[["datetime", "time", "price", "close", "vol", "volume", "amount", "avg_price"]]


def _slice_to_cutoff(df: pd.DataFrame, cutoff_time: str) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    cutoff_time = _normalize_cutoff_time(cutoff_time)
    out = df[df["time"] <= cutoff_time].copy()
    out = out.reset_index(drop=True)
    return out


def _get_history_minute_df(code: str, trade_date: str, is_index: bool = False) -> pd.DataFrame:
    api = _get_thread_api()
    code = str(code).zfill(6)
    market = _market_from_index_code(code) if is_index else _market_from_stock_code(code)
    date_int = _trade_date_to_int(trade_date)

    raw = api.get_history_minute_time_data(market, code, date_int)
    if raw is None:
        return pd.DataFrame()

    df = api.to_df(raw)
    if df is None or df.empty:
        return pd.DataFrame()

    return _normalize_minute_df(df, trade_date)


def get_stock_minute_on_date(code: str, trade_date: str, cutoff_time: str = "14:30:00") -> pd.DataFrame:
    trade_date = _normalize_trade_date(trade_date)
    cutoff_time = _normalize_cutoff_time(cutoff_time)
    df = _get_history_minute_df(code=code, trade_date=trade_date, is_index=False)
    return _slice_to_cutoff(df, cutoff_time)


def get_index_minute_on_date(code: str, trade_date: str, cutoff_time: str = "14:30:00") -> pd.DataFrame:
    trade_date = _normalize_trade_date(trade_date)
    cutoff_time = _normalize_cutoff_time(cutoff_time)
    df = _get_history_minute_df(code=code, trade_date=trade_date, is_index=True)
    return _slice_to_cutoff(df, cutoff_time)


def _find_daily_date_col(df: pd.DataFrame) -> str | None:
    return _find_col(df, ["date", "datetime", "trade_date", "时间", "日期"])


def _find_daily_close_col(df: pd.DataFrame) -> str | None:
    return _find_col(df, ["close", "收盘", "close_price"])


def _find_daily_vol_col(df: pd.DataFrame) -> str | None:
    return _find_col(df, ["vol", "volume", "成交量"])


def _prepare_daily_context(hist_df: pd.DataFrame, trade_date: str) -> dict[str, Any] | None:
    if hist_df is None or hist_df.empty:
        return None

    date_col = _find_daily_date_col(hist_df)
    close_col = _find_daily_close_col(hist_df)
    vol_col = _find_daily_vol_col(hist_df)
    if date_col is None or close_col is None or vol_col is None:
        return None

    df = hist_df.copy()
    df[date_col] = pd.to_datetime(df[date_col]).dt.strftime("%Y-%m-%d")
    df = df.sort_values(date_col).reset_index(drop=True)

    prev_df = df[df[date_col] < trade_date].copy()
    if prev_df.empty:
        return None

    prev_close = _safe_float(pd.to_numeric(prev_df.iloc[-1][close_col], errors="coerce"), default=0.0)
    recent_vol = pd.to_numeric(prev_df[vol_col].tail(5), errors="coerce").dropna()
    avg_vol_5 = _safe_float(recent_vol.mean(), default=0.0) if not recent_vol.empty else 0.0

    if prev_close <= 0:
        return None

    return {
        "prev_close": prev_close,
        "avg_vol_5": avg_vol_5,
    }


@lru_cache(maxsize=10000)
def _get_finance_info_cached(code: str) -> dict:
    info = get_finance_info(str(code).zfill(6))
    return info or {}


def _extract_float_shares(finance_info: dict) -> float:
    candidate_keys = {
        "liutongguben",
        "liutonggu",
        "flowcapital",
        "free_float_shares",
        "liutong_a_guben",
    }
    lowered = {str(k).lower(): v for k, v in (finance_info or {}).items()}
    for key in candidate_keys:
        if key in lowered:
            value = _safe_float(lowered[key], default=0.0)
            if value <= 0:
                continue
            if value < 1e7:
                value = value * 10000.0
            return value
    return 0.0


def _build_one_snapshot_row(code: str, name: str, trade_date: str, cutoff_time: str) -> dict[str, Any] | None:
    code = str(code).zfill(6)
    trade_date = _normalize_trade_date(trade_date)
    cutoff_time = _normalize_cutoff_time(cutoff_time)

    minute_df = get_stock_minute_on_date(code, trade_date, cutoff_time)
    if minute_df.empty:
        return None

    hist_df = get_daily_hist(code, 40)
    daily_ctx = _prepare_daily_context(hist_df, trade_date)
    if not daily_ctx:
        return None

    finance_info = _get_finance_info_cached(code)
    float_shares = _extract_float_shares(finance_info)
    if float_shares <= 0:
        return None

    last_row = minute_df.iloc[-1]
    last_price = _safe_float(last_row.get("price"), default=0.0)
    if last_price <= 0:
        return None

    cum_vol_hand = _safe_float(pd.to_numeric(minute_df["vol"], errors="coerce").fillna(0.0).sum(), default=0.0)
    prev_close = _safe_float(daily_ctx["prev_close"], default=0.0)
    avg_vol_5 = _safe_float(daily_ctx["avg_vol_5"], default=0.0)
    progress_ratio = _progress_ratio(cutoff_time)

    if prev_close <= 0:
        return None

    pct_chg = ((last_price / prev_close) - 1.0) * 100.0
    turnover = cum_vol_hand * 10000.0 / float_shares if float_shares > 0 else 0.0

    base_vol = avg_vol_5 * progress_ratio
    volume_ratio = cum_vol_hand / base_vol if base_vol > 0 else 0.0

    float_mv_yi = last_price * float_shares / 1e8

    return {
        "代码": code,
        "名称": name,
        "最新价": round(last_price, 4),
        "涨跌幅": round(pct_chg, 4),
        "换手率": round(turnover, 4),
        "量比": round(volume_ratio, 4),
        "流通市值_亿": round(float_mv_yi, 4),
        "昨收": round(prev_close, 4),
        "trade_date": trade_date,
        "cutoff_time": cutoff_time,
    }


def build_historical_spot_snapshot(
    trade_date: str,
    cutoff_time: str = "14:30:00",
    logger=None,
    max_workers: int = 8,
) -> pd.DataFrame:
    trade_date = _normalize_trade_date(trade_date)
    cutoff_time = _normalize_cutoff_time(cutoff_time)

    universe = get_spot_snapshot()
    if universe is None or universe.empty:
        return pd.DataFrame(columns=["代码", "名称", "最新价", "涨跌幅", "换手率", "量比", "流通市值_亿"])

    if "代码" not in universe.columns or "名称" not in universe.columns:
        raise ValueError(f"当前实时快照缺少 代码/名称 列，现有列: {list(universe.columns)}")

    base = universe[["代码", "名称"]].copy()
    base["代码"] = base["代码"].astype(str).str.zfill(6)
    base = base.drop_duplicates(subset=["代码"]).reset_index(drop=True)

    total = len(base)
    rows: list[dict[str, Any]] = []

    if logger:
        logger.info(
            "开始构建历史回放快照, 交易日=%s, 截止时间=%s, 股票数=%s, max_workers=%s",
            trade_date,
            cutoff_time,
            total,
            max_workers,
        )

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(_build_one_snapshot_row, row["代码"], row["名称"], trade_date, cutoff_time): row["代码"]
            for _, row in base.iterrows()
        }

        for idx, future in enumerate(as_completed(future_map), start=1):
            try:
                row = future.result()
                if row:
                    rows.append(row)
            except Exception as e:  # noqa: BLE001
                if logger:
                    code = future_map[future]
                    logger.warning("历史快照构建失败 %s: %s", code, e)

            if logger and (idx % 200 == 0 or idx == total):
                logger.info("历史快照构建进度: %s/%s", idx, total)

    if not rows:
        return pd.DataFrame(columns=["代码", "名称", "最新价", "涨跌幅", "换手率", "量比", "流通市值_亿"])

    df = pd.DataFrame(rows)
    df = df.dropna(subset=["最新价", "涨跌幅", "换手率", "量比", "流通市值_亿"]).copy()
    df = df.sort_values(["涨跌幅", "量比"], ascending=[False, False]).reset_index(drop=True)

    if logger:
        logger.info("历史回放快照构建完成: %s只", len(df))

    return df