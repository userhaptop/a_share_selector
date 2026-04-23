from __future__ import annotations

import numpy as np
import pandas as pd

from .utils import approx_limit_up_pct, safe_pct, slope_positive


def analyze_kline(symbol: str, name: str, hist_df: pd.DataFrame, current_price: float, cfg: dict) -> dict:
    kcfg = cfg["kline"]
    w = cfg["weights"]
    scan_cfg = cfg["scan"]

    result = {
        "kline_score": 0,
        "reasons": [],
        "metrics": {},
    }

    if hist_df is None or hist_df.empty:
        result["reasons"].append("缺少历史日线")
        return result

    df = hist_df.copy().sort_values("date").reset_index(drop=True)
    if len(df) < max(120, kcfg["ma_trend"] + 5):
        result["reasons"].append("历史数据不足")
        return result

    df["ma5"] = df["close"].rolling(5).mean()
    df["ma10"] = df["close"].rolling(10).mean()
    df["ma20"] = df["close"].rolling(20).mean()
    df["ma60"] = df["close"].rolling(60).mean()

    score = 0
    reasons = []

    stepped_up_window = int(kcfg["stepped_up_window"])
    recent_close_mean = df["close"].iloc[-stepped_up_window:].mean()
    prev_close_mean = df["close"].iloc[-(stepped_up_window * 2):-stepped_up_window].mean()
    if recent_close_mean > prev_close_mean:
        score += w["stepped_up"]
        reasons.append(f"最近{stepped_up_window}日收盘重心抬高 +{w['stepped_up']}")

    last = df.iloc[-1]

    if last["ma5"] > last["ma10"] > last["ma20"]:
        score += w["ma_5_10_20"]
        reasons.append(f"MA5>MA10>MA20 +{w['ma_5_10_20']}")

    vol_recent_window = int(kcfg["vol_recent_window"])
    vol_prev_window = int(kcfg["vol_prev_window"])
    recent_vol = df["volume"].iloc[-vol_recent_window:].mean()
    prev_vol = df["volume"].iloc[-(vol_recent_window + vol_prev_window):-vol_recent_window].mean()
    if recent_vol > prev_vol:
        score += w["volume_expansion"]
        reasons.append(f"最近{vol_recent_window}日均量大于前{vol_prev_window}日 +{w['volume_expansion']}")

    vol_stability_window = int(kcfg["vol_stability_window"])
    vol_cv = safe_pct(df["volume"].iloc[-vol_stability_window:].std(), df["volume"].iloc[-vol_stability_window:].mean())
    if pd.notna(vol_cv) and vol_cv <= kcfg["vol_cv_max"]:
        score += w["volume_stability"]
        reasons.append(f"近{vol_stability_window}日量能稳定(CV={vol_cv:.2f}) +{w['volume_stability']}")
    else:
        reasons.append(f"近{vol_stability_window}日量能波动偏大")

    if last["ma5"] > last["ma10"] > last["ma20"] > last["ma60"]:
        score += w["ma_bullish_full"]
        reasons.append(f"MA5>MA10>MA20>MA60 +{w['ma_bullish_full']}")

    if slope_positive(df["ma5"], 3) and slope_positive(df["ma10"], 3) and slope_positive(df["ma20"], 3):
        score += w["ma_slopes_positive"]
        reasons.append(f"MA5/10/20 斜率均向上 +{w['ma_slopes_positive']}")

    close_to_ma10 = abs(current_price - last["ma10"]) / last["ma10"] if pd.notna(last["ma10"]) and last["ma10"] else np.nan
    close_to_ma20 = abs(current_price - last["ma20"]) / last["ma20"] if pd.notna(last["ma20"]) and last["ma20"] else np.nan
    if pd.notna(close_to_ma10) or pd.notna(close_to_ma20):
        min_dist = np.nanmin([close_to_ma10, close_to_ma20])
        if min_dist <= kcfg["close_to_ma_max_pct"]:
            score += w["close_to_ma"]
            reasons.append(f"股价贴近 MA10/MA20（偏离 {min_dist:.2%}） +{w['close_to_ma']}")

    recent_lows = df["low"].iloc[-5:]
    recent_ma20 = df["ma20"].iloc[-5:]
    tolerance = 1 - kcfg["ma20_break_tolerance_pct"]
    if ((recent_lows >= recent_ma20 * tolerance) | recent_ma20.isna()).all():
        score += w["ma20_not_broken"]
        reasons.append(f"最近5日未有效跌破 MA20 +{w['ma20_not_broken']}")
    else:
        reasons.append("最近5日出现跌破 MA20")

    near_high_window = int(kcfg["near_high_window"])
    recent_high = df["high"].iloc[-near_high_window:].max()
    distance_to_high = (recent_high - current_price) / recent_high if recent_high else np.nan
    if pd.notna(distance_to_high) and 0 <= distance_to_high <= kcfg["near_high_max_pct"]:
        score += w["near_60d_high"]
        reasons.append(f"距离{near_high_window}日高点 {distance_to_high:.2%} +{w['near_60d_high']}")
    else:
        reasons.append(f"距离{near_high_window}日高点偏远")

    overhead_window = int(kcfg["overhead_window"])
    upper_range = current_price * (1 + kcfg["overhead_range_pct"])
    overhead_days = int(
        df["close"].iloc[-overhead_window:].between(current_price, upper_range, inclusive="both").sum()
    )
    if overhead_days <= kcfg["overhead_days_max"]:
        score += w["overhead_light"]
        reasons.append(f"上方10%区间历史密集天数较少({overhead_days}天) +{w['overhead_light']}")
    else:
        reasons.append(f"上方10%区间历史密集天数较多({overhead_days}天)")

    lookback_days = int(scan_cfg["limitup_lookback_days"])
    threshold = approx_limit_up_pct(symbol, name)
    recent_df = df.iloc[-lookback_days:].copy()
    limitups = recent_df[recent_df["pct_chg"] >= threshold]

    recent_limitup_low = np.nan
    current_low = float(df.iloc[-1]["low"]) if "low" in df.columns else np.nan

    if not limitups.empty:
        recent_limitup_low = float(limitups.iloc[-1]["low"])
        if pd.notna(current_low) and current_low > recent_limitup_low:
            score += w["above_recent_limitup_low"]
            reasons.append(
                f"当前低点未跌破最近涨停日最低价({recent_limitup_low:.2f}) +{w['above_recent_limitup_low']}"
            )
        else:
            reasons.append(f"当前低点已触及/跌破最近涨停日最低价({recent_limitup_low:.2f})")
    else:
        reasons.append("最近未找到涨停日，涨停保护位记为中性")

    result["kline_score"] = int(score)
    result["reasons"] = reasons
    result["metrics"] = {
        "recent_limitup_low": recent_limitup_low,
        "vol_cv_10": float(vol_cv) if pd.notna(vol_cv) else np.nan,
        "distance_to_60d_high": float(distance_to_high) if pd.notna(distance_to_high) else np.nan,
        "overhead_days": overhead_days,
    }
    return result