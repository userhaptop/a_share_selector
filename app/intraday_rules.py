from __future__ import annotations

import numpy as np
import pandas as pd


def _normalize_time_col(df: pd.DataFrame) -> pd.DataFrame:
    x = df.copy()

    if "datetime" in x.columns and "time" not in x.columns:
        x["time"] = x["datetime"]

    if "time" not in x.columns:
        return x

    if pd.api.types.is_datetime64_any_dtype(x["time"]):
        return x

    s = x["time"].astype(str).str.strip()

    # 优先按纯时间解析，避免 pandas 猜格式导致 warning
    hhmmss_mask = s.str.match(r"^\d{2}:\d{2}:\d{2}$")
    hhmm_mask = s.str.match(r"^\d{2}:\d{2}$")

    if (hhmmss_mask | hhmm_mask).all():
        s = s.where(~hhmm_mask, s + ":00")
        x["time"] = pd.to_datetime(s, format="%H:%M:%S", errors="coerce")
    else:
        x["time"] = pd.to_datetime(s, errors="coerce")

    x = x.dropna(subset=["time"]).copy()
    return x


def _choose_price_col(x: pd.DataFrame) -> str:
    for col in ["close", "price", "latest", "last"]:
        if col in x.columns:
            return col
    raise ValueError(f"分时数据缺少价格列，现有列: {list(x.columns)}")


def _choose_volume_col(x: pd.DataFrame) -> str | None:
    for col in ["volume", "vol"]:
        if col in x.columns:
            return col
    return None


def _prepare(df: pd.DataFrame, use_avg_price_as_vwap: bool = True) -> pd.DataFrame:
    x = _normalize_time_col(df)
    if x.empty:
        return x

    x = x.sort_values("time").reset_index(drop=True)

    price_col = _choose_price_col(x)
    x["close"] = pd.to_numeric(x[price_col], errors="coerce")
    x = x.dropna(subset=["close"]).copy()
    if x.empty:
        return x

    vol_col = _choose_volume_col(x)
    if vol_col is not None:
        x["volume"] = pd.to_numeric(x[vol_col], errors="coerce").fillna(0.0)
    else:
        x["volume"] = 0.0

    if "amount" in x.columns:
        x["amount"] = pd.to_numeric(x["amount"], errors="coerce").fillna(0.0)
    else:
        x["amount"] = 0.0

    used_avg_price = False

    # 只有在 avg_price 和 close 不“几乎完全相同”时，才把 avg_price 当成真实 VWAP
    if use_avg_price_as_vwap and "avg_price" in x.columns:
        avg_price = pd.to_numeric(x["avg_price"], errors="coerce")
        if avg_price.notna().any():
            compare = pd.DataFrame({"avg": avg_price, "close": x["close"]}).dropna()
            if not compare.empty:
                diff_ratio = (compare["avg"] - compare["close"]).abs()
                meaningful_ratio = float((diff_ratio > 1e-8).mean())
                if meaningful_ratio > 0.05:
                    x["vwap"] = avg_price.ffill().bfill().fillna(x["close"])
                    used_avg_price = True

    if not used_avg_price:
        # 有真实成交额时，优先按 amount / volume 求累计 VWAP
        if (x["amount"] > 0).any() and (x["volume"] > 0).any():
            cum_amt = x["amount"].cumsum()
            cum_vol = x["volume"].replace(0, np.nan).cumsum()
            x["vwap"] = (cum_amt / cum_vol).ffill().bfill().fillna(x["close"])
        # 历史回放常见只有 close + volume，没有 amount
        # 用累计 close*volume / 累计 volume 近似 VWAP
        elif (x["volume"] > 0).any():
            cum_pv = (x["close"] * x["volume"]).cumsum()
            cum_vol = x["volume"].replace(0, np.nan).cumsum()
            x["vwap"] = (cum_pv / cum_vol).ffill().bfill().fillna(x["close"])
        else:
            x["vwap"] = x["close"]

    return x


def analyze_intraday(stock_df: pd.DataFrame, index_df: pd.DataFrame, cfg: dict) -> dict:
    icfg = cfg["intraday"]
    w = cfg["weights"]

    result = {
        "intraday_score": 0,
        "reasons": [],
        "metrics": {},
    }

    stock = _prepare(stock_df, icfg.get("use_avg_price_as_vwap", True))
    index_ = _prepare(index_df, icfg.get("use_avg_price_as_vwap", True))

    if stock.empty or index_.empty or len(stock) < 30 or len(index_) < 30:
        result["reasons"].append("分时数据不足")
        return result

    score = 0
    reasons = []

    stock["above_vwap"] = stock["close"] > stock["vwap"]
    above_ratio = float(stock["above_vwap"].mean())

    if above_ratio >= icfg["vwap_above_ratio_min"]:
        score += w["vwap_above_ratio"]
        reasons.append(f"14:30前站上VWAP占比 {above_ratio:.1%} +{w['vwap_above_ratio']}")
    else:
        reasons.append(f"14:30前站上VWAP占比不足 {above_ratio:.1%}")

    last30 = stock.tail(30)
    below_count = int((last30["close"] <= last30["vwap"]).sum())
    if below_count <= icfg["last_30min_below_vwap_max"]:
        score += w["last30_below_vwap"]
        reasons.append(f"最后30分钟弱于VWAP次数 {below_count} +{w['last30_below_vwap']}")
    else:
        reasons.append(f"最后30分钟弱于VWAP次数偏多 {below_count}")

    pm = stock[stock["time"].dt.strftime("%H:%M:%S") >= "13:00:00"]

    def ret(df: pd.DataFrame) -> float:
        if df.empty:
            return 0.0
        first = float(df.iloc[0]["close"])
        last = float(df.iloc[-1]["close"])
        if first == 0:
            return 0.0
        return (last / first - 1) * 100

    stock_ret = ret(stock)
    index_ret = ret(index_)
    relative_strength = stock_ret - index_ret
    pm_ret = ret(pm)

    if relative_strength >= icfg["relative_strength_min_pct"]:
        score += w["relative_strength"]
        reasons.append(f"强于大盘 {relative_strength:.2f}% +{w['relative_strength']}")
    else:
        reasons.append(f"相对大盘偏弱 {relative_strength:.2f}%")

    if pm_ret >= icfg["afternoon_min_return_pct"]:
        score += w["afternoon_not_weak"]
        reasons.append(f"午后收益 {pm_ret:.2f}% +{w['afternoon_not_weak']}")
    else:
        reasons.append(f"午后走弱明显 {pm_ret:.2f}%")

    if index_ret < 0 <= stock_ret:
        score += w["index_down_stock_flat_or_up_bonus"]
        reasons.append(f"大盘下跌时个股仍不弱 +{w['index_down_stock_flat_or_up_bonus']}")

    result["intraday_score"] = int(score)
    result["reasons"] = reasons
    result["metrics"] = {
        "above_vwap_ratio": round(above_ratio, 4),
        "last30_below_vwap_count": below_count,
        "stock_intraday_return_pct": round(stock_ret, 4),
        "index_intraday_return_pct": round(index_ret, 4),
        "relative_strength_pct": round(relative_strength, 4),
        "afternoon_return_pct": round(pm_ret, 4),
    }
    return result