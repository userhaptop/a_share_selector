from __future__ import annotations

from datetime import datetime, time
from typing import Optional

import pandas as pd
from pytdx.config.hosts import hq_hosts
from pytdx.hq import TdxHq_API

# 优先使用更容易穿透网络环境的 80 端口，再回退到 7709
PREFERRED_SERVERS = [
    ("上海电信主站Z80", "180.153.18.172", 80),
    ("北京联通主站Z80", "202.108.253.139", 80),
    ("上海电信主站Z1", "180.153.18.170", 7709),
    ("北京联通主站Z1", "202.108.253.130", 7709),
    ("深圳电信主站Z1", "14.17.75.71", 7709),
]

LIST_STEP = 1000
QUOTE_BATCH = 80

_UNIVERSE_CACHE: Optional[pd.DataFrame] = None


def _all_servers():
    seen = set()
    for item in PREFERRED_SERVERS + list(hq_hosts):
        key = (item[1], item[2])
        if key in seen:
            continue
        seen.add(key)
        yield item


def _connect_api() -> TdxHq_API:
    api = TdxHq_API(heartbeat=True, auto_retry=True, raise_exception=False)
    last_error = None

    for name, ip, port in _all_servers():
        try:
            if api.connect(ip, port):
                return api
        except Exception as e:  # noqa: BLE001
            last_error = e
            try:
                api.disconnect()
            except Exception:
                pass

    raise RuntimeError(f"所有 TDX 服务器都连接失败: {last_error!r}")


def _market_from_stock(code: str) -> int:
    code = str(code).zfill(6)
    return 1 if code.startswith(("5", "6", "9")) else 0


def _market_from_index(code: str) -> int:
    code = str(code).zfill(6)
    return 0 if code.startswith("399") else 1


def _ensure_numeric(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def _to_datetime_from_tdx(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()

    if "datetime" in out.columns:
        out["datetime"] = pd.to_datetime(out["datetime"])
        return out

    if set(["year", "month", "day"]).issubset(out.columns):
        hour = out["hour"] if "hour" in out.columns else 0
        minute = out["minute"] if "minute" in out.columns else 0
        out["datetime"] = pd.to_datetime(
            dict(
                year=out["year"],
                month=out["month"],
                day=out["day"],
                hour=hour,
                minute=minute,
            )
        )
    return out


def _get_universe(api: TdxHq_API) -> pd.DataFrame:
    global _UNIVERSE_CACHE

    if _UNIVERSE_CACHE is not None:
        return _UNIVERSE_CACHE.copy()

    parts = []
    for market in [0, 1]:
        count = int(api.get_security_count(market))
        for start in range(0, count, LIST_STEP):
            rows = api.get_security_list(market, start)
            if not rows:
                continue

            df = api.to_df(rows)
            if df is None or df.empty:
                continue

            df["market"] = market
            parts.append(df[["market", "code", "name"]].copy())

    universe = pd.concat(parts, ignore_index=True)
    universe["code"] = universe["code"].astype(str).str.zfill(6)

    # 只保留常见 A 股代码段
    sz_mask = (universe["market"] == 0) & universe["code"].str.startswith(
        ("000", "001", "002", "003", "300", "301")
    )
    sh_mask = (universe["market"] == 1) & universe["code"].str.startswith(
        ("600", "601", "603", "605", "688", "689")
    )

    universe = universe[sz_mask | sh_mask].drop_duplicates(
        subset=["market", "code"]
    ).reset_index(drop=True)

    _UNIVERSE_CACHE = universe.copy()
    return universe


def _trading_progress(end_time: str) -> float:
    # 9:30-11:30 + 13:00-15:00，总 240 分钟
    hh, mm, *_ = [int(x) for x in end_time.split(":")]
    end_dt = time(hh, mm)

    def minutes_between(t1: time, t2: time) -> int:
        return (t2.hour * 60 + t2.minute) - (t1.hour * 60 + t1.minute)

    progress = 0
    if end_dt > time(9, 30):
        progress += max(0, min(minutes_between(time(9, 30), end_dt), 120))
    if end_dt > time(13, 0):
        progress += max(0, min(minutes_between(time(13, 0), end_dt), 120))

    return max(min(progress / 240.0, 1.0), 0.01)


def _extract_float_shares(finance: dict) -> Optional[float]:
    # 你的环境里已经验证过 liutongguben 存在
    candidate_keys = {
        "liutongguben",
        "liutonggu",
        "flowcapital",
        "free_float_shares",
        "liutong_a_guben",
    }

    lowered = {str(k).lower(): v for k, v in finance.items()}
    for key in candidate_keys:
        if key in lowered:
            try:
                v = float(lowered[key])
                # 某些环境下可能是“万股”口径，做保守归一化
                if v < 1e7:
                    v = v * 10000
                return v
            except Exception:
                return None
    return None


def get_spot_snapshot() -> pd.DataFrame:
    api = _connect_api()
    try:
        universe = _get_universe(api)
        stock_tuples = list(
            universe[["market", "code"]].itertuples(index=False, name=None)
        )

        frames = []
        for i in range(0, len(stock_tuples), QUOTE_BATCH):
            batch = stock_tuples[i : i + QUOTE_BATCH]
            rows = api.get_security_quotes(batch)
            if not rows:
                continue

            df = api.to_df(rows)
            if df is None or df.empty:
                continue

            frames.append(df)

        quotes = pd.concat(frames, ignore_index=True)
        quotes["code"] = quotes["code"].astype(str).str.zfill(6)
        quotes = _ensure_numeric(
            quotes,
            ["price", "last_close", "open", "high", "low", "vol", "amount"],
        )

        merged = universe.merge(
            quotes,
            left_on=["market", "code"],
            right_on=["market", "code"],
            how="inner",
        )

        merged["pct_chg"] = (
            (merged["price"] - merged["last_close"]) / merged["last_close"] * 100.0
        )

        out = pd.DataFrame(
            {
                "代码": merged["code"],
                "名称": merged["name"],
                "最新价": merged["price"],
                "涨跌幅": merged["pct_chg"],
                "成交量": merged["vol"],
                "成交额": merged["amount"],
            }
        ).dropna(subset=["最新价", "涨跌幅"])

        return out.reset_index(drop=True)
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


def _get_daily_hist_with_api(
    api: TdxHq_API, symbol: str, lookback_days: int = 120
) -> pd.DataFrame:
    market = _market_from_stock(symbol)

    # 9 = 日线
    raw = api.get_security_bars(
        9, market, str(symbol).zfill(6), 0, min(lookback_days + 10, 800)
    )
    if not raw:
        return pd.DataFrame()

    df = api.to_df(raw)
    df = _to_datetime_from_tdx(df)
    df = _ensure_numeric(df, ["open", "close", "high", "low", "vol", "amount"])
    df = df.rename(columns={"vol": "volume"})

    df["date"] = pd.to_datetime(df["datetime"]).dt.normalize()
    df = (
        df.sort_values("datetime")
        .drop_duplicates(subset=["date"], keep="last")
        .reset_index(drop=True)
    )

    df["pct_chg"] = df["close"].pct_change() * 100.0

    return df[
        ["date", "open", "close", "high", "low", "volume", "amount", "pct_chg"]
    ].tail(lookback_days)


def get_daily_hist(symbol: str, lookback_days: int = 120) -> pd.DataFrame:
    api = _connect_api()
    try:
        return _get_daily_hist_with_api(api, symbol, lookback_days)
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


def get_stock_minute(symbol: str, end_time: str, period: str = "1") -> pd.DataFrame:
    category_map = {"1": 8, "5": 0, "15": 1, "30": 2, "60": 3}
    category = category_map.get(str(period), 8)

    api = _connect_api()
    try:
        market = _market_from_stock(symbol)
        raw = api.get_security_bars(category, market, str(symbol).zfill(6), 0, 240)
        if not raw:
            return pd.DataFrame()

        df = api.to_df(raw)
        df = _to_datetime_from_tdx(df)
        df = _ensure_numeric(df, ["open", "close", "high", "low", "vol", "amount"])
        df = df.rename(columns={"vol": "volume"})
        df["time"] = pd.to_datetime(df["datetime"])
        df = df.sort_values("time").reset_index(drop=True)

        today = datetime.now().date()
        hh, mm, ss = [int(x) for x in end_time.split(":")]
        cutoff = time(hh, mm, ss)

        df = df[df["time"].dt.date == today]
        df = df[df["time"].dt.time <= cutoff]

        return df[
            ["time", "open", "close", "high", "low", "volume", "amount"]
        ].reset_index(drop=True)
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


def get_index_minute(symbol: str, end_time: str, period: str = "1") -> pd.DataFrame:
    category_map = {"1": 8, "5": 0, "15": 1, "30": 2, "60": 3}
    category = category_map.get(str(period), 8)

    api = _connect_api()
    try:
        market = _market_from_index(symbol)
        raw = api.get_index_bars(category, market, str(symbol).zfill(6), 0, 240)
        if not raw:
            return pd.DataFrame()

        df = api.to_df(raw)
        df = _to_datetime_from_tdx(df)
        df = _ensure_numeric(df, ["open", "close", "high", "low", "vol", "amount"])
        df = df.rename(columns={"vol": "volume"})
        df["time"] = pd.to_datetime(df["datetime"])
        df = df.sort_values("time").reset_index(drop=True)

        today = datetime.now().date()
        hh, mm, ss = [int(x) for x in end_time.split(":")]
        cutoff = time(hh, mm, ss)

        df = df[df["time"].dt.date == today]
        df = df[df["time"].dt.time <= cutoff]

        return df[
            ["time", "open", "close", "high", "low", "volume", "amount"]
        ].reset_index(drop=True)
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


def _get_finance_info_with_api(api: TdxHq_API, symbol: str) -> dict:
    market = _market_from_stock(symbol)
    data = api.get_finance_info(market, str(symbol).zfill(6))
    return data or {}


def get_finance_info(symbol: str) -> dict:
    api = _connect_api()
    try:
        return _get_finance_info_with_api(api, symbol)
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


def enrich_realtime_factors(
    df: pd.DataFrame, intraday_end_time: str, logger=None
) -> pd.DataFrame:
    out = df.copy()
    progress = _trading_progress(intraday_end_time)
    today = datetime.now().date()

    volume_ratios = []
    turnovers = []
    float_mvs = []

    api = _connect_api()
    try:
        for _, row in out.iterrows():
            code = str(row["代码"]).zfill(6)
            price = float(row.get("最新价", 0) or 0)
            current_vol = float(row.get("成交量", 0) or 0)
            current_amount = float(row.get("成交额", 0) or 0)

            daily = _get_daily_hist_with_api(api, code, 10)
            finance = _get_finance_info_with_api(api, code)

            hist_prev = daily[daily["date"].dt.date < today].tail(5)
            avg_prev_vol = hist_prev["volume"].mean() if not hist_prev.empty else None

            volume_ratio = None
            if avg_prev_vol and avg_prev_vol > 0:
                volume_ratio = current_vol / (avg_prev_vol * progress)

            float_shares = _extract_float_shares(finance)

            float_mv_yi = None
            turnover = None
            if float_shares and price > 0:
                float_mv_yi = price * float_shares / 1e8
                # 使用 成交量 / 流通股本 近似盘中换手率
                turnover = current_vol * 10000.0 / float_shares

            volume_ratios.append(volume_ratio)
            turnovers.append(turnover)
            float_mvs.append(float_mv_yi)

        out["量比"] = volume_ratios
        out["换手率"] = turnovers
        out["流通市值_亿"] = float_mvs
        return out
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


class DataFetcher:
    """
    兼容旧代码风格的封装。
    外部如果还在 import DataFetcher，也能继续工作。
    """

    def __init__(self, config: dict | None = None):
        self.config = config or {}

    def _default_end_time(self) -> str:
        try:
            return self.config.get("scan", {}).get("intraday_end_time", "14:30:00")
        except Exception:
            return "14:30:00"

    def fetch_spot(self):
        return get_spot_snapshot()

    def fetch_spot_snapshot(self):
        return get_spot_snapshot()

    def fetch_daily(self, symbol: str, lookback_days: int = 120):
        return get_daily_hist(symbol, lookback_days)

    def fetch_daily_hist(self, symbol: str, lookback_days: int = 120):
        return get_daily_hist(symbol, lookback_days)

    def fetch_intraday(self, symbol: str, end_time: str | None = None, period: str = "1"):
        return get_stock_minute(symbol, end_time or self._default_end_time(), period)

    def fetch_stock_minute(self, symbol: str, end_time: str | None = None, period: str = "1"):
        return get_stock_minute(symbol, end_time or self._default_end_time(), period)

    def fetch_index_intraday(self, symbol: str, end_time: str | None = None, period: str = "1"):
        return get_index_minute(symbol, end_time or self._default_end_time(), period)

    def fetch_index_minute(self, symbol: str, end_time: str | None = None, period: str = "1"):
        return get_index_minute(symbol, end_time or self._default_end_time(), period)

    def fetch_finance_info(self, symbol: str):
        return get_finance_info(symbol)

    def enrich_realtime_factors(self, df, intraday_end_time: str | None = None, logger=None):
        return enrich_realtime_factors(df, intraday_end_time or self._default_end_time(), logger)