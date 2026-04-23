from __future__ import annotations

import pandas as pd

from .data_fetcher import enrich_realtime_factors


def _has_factor_columns(df: pd.DataFrame) -> bool:
    needed = {"量比", "换手率", "流通市值_亿"}
    return needed.issubset(set(df.columns))


def apply_market_filters(df: pd.DataFrame, cfg: dict, logger) -> pd.DataFrame:
    out = df.copy()
    logger.info("进入硬筛前: %s只", len(out))

    market_cfg = cfg["market"]
    f = cfg["filters"]
    scan_cfg = cfg["scan"]

    if market_cfg.get("exclude_st", True) and "名称" in out.columns:
        out = out[~out["名称"].astype(str).str.upper().str.contains("ST", na=False)]
        logger.info("剔除 ST 后: %s只", len(out))

    if market_cfg.get("exclude_beijing", False) and "代码" in out.columns:
        out = out[~out["代码"].astype(str).str.startswith(("4", "8"))]
        logger.info("剔除北交所后: %s只", len(out))

    if market_cfg.get("exclude_kcb", False) and "代码" in out.columns:
        out = out[~out["代码"].astype(str).str.startswith(("688", "689"))]
        logger.info("剔除科创板后: %s只", len(out))

    if market_cfg.get("exclude_cyb", False) and "代码" in out.columns:
        out = out[~out["代码"].astype(str).str.startswith(("300", "301"))]
        logger.info("剔除创业板后: %s只", len(out))

    out = out[(out["最新价"] >= f["min_price"]) & (out["最新价"] <= f["max_price"])]
    logger.info("价格区间后: %s只", len(out))

    out = out[(out["涨跌幅"] >= f["pct_chg_min"]) & (out["涨跌幅"] <= f["pct_chg_max"])]
    logger.info("涨幅区间后: %s只", len(out))

    if out.empty:
        return out

    if _has_factor_columns(out):
        logger.info("检测到快照已包含量比/换手率/流通市值，跳过实时补因子")
    else:
        out = enrich_realtime_factors(out, scan_cfg["intraday_end_time"], logger)
        logger.info("补实时因子后: %s只", len(out))

    for col in ["量比", "换手率", "流通市值_亿"]:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["量比", "换手率", "流通市值_亿"])
    logger.info("因子去空值后: %s只", len(out))

    out = out[(out["换手率"] >= f["turnover_min"]) & (out["换手率"] <= f["turnover_max"])]
    logger.info("换手率区间后: %s只", len(out))

    out = out[out["量比"] >= f["volume_ratio_min"]]
    logger.info("量比过滤后: %s只", len(out))

    out = out[(out["流通市值_亿"] >= f["float_mv_min_yi"]) & (out["流通市值_亿"] <= f["float_mv_max_yi"])]
    logger.info("流通市值区间后: %s只", len(out))

    out = out.sort_values(["量比", "涨跌幅"], ascending=[False, False]).reset_index(drop=True)
    return out