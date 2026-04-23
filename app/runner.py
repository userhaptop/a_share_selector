from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import load_config
from .data_fetcher import (
    get_daily_hist,
    get_index_minute,
    get_spot_snapshot,
    get_stock_minute,
)
from .filters import apply_market_filters
from .intraday_rules import analyze_intraday
from .kline_rules import analyze_kline
from .logging_utils import setup_logger
from .replay_fetcher import (
    build_historical_spot_snapshot,
    get_index_minute_on_date,
    get_stock_minute_on_date,
)
from .scorer import combine_scores
from .utils import trading_date_str


def _normalize_trade_date(trade_date: str | None, timezone_str: str) -> str:
    if trade_date and str(trade_date).strip():
        return str(trade_date).strip()
    return trading_date_str(timezone_str)


def _normalize_intraday_end_time(value: str | None, default_value: str) -> str:
    if not value:
        return default_value
    value = str(value).strip()
    if len(value) == 5:
        return f"{value}:00"
    return value


def _find_date_col(df: pd.DataFrame) -> str | None:
    for col in ["date", "datetime", "trade_date", "时间", "日期"]:
        if col in df.columns:
            return col
    return None


def _clip_hist_before_trade_date(hist_df: pd.DataFrame, trade_date: str) -> pd.DataFrame:
    if hist_df is None or hist_df.empty:
        return hist_df

    date_col = _find_date_col(hist_df)
    if date_col is None:
        return hist_df

    df = hist_df.copy()
    df[date_col] = pd.to_datetime(df[date_col]).dt.strftime("%Y-%m-%d")
    df = df[df[date_col] < trade_date].copy()
    df = df.reset_index(drop=True)
    return df


def _save_results(df: pd.DataFrame, cfg: dict, logger, scan_date: str) -> None:
    out = cfg.get("output", {})
    results_dir = Path(out.get("results_dir", "./data/results"))
    results_dir.mkdir(parents=True, exist_ok=True)

    if out.get("save_csv", True):
        csv_path = results_dir / f"{scan_date}_candidates.csv"
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        logger.info("已保存 CSV: %s", csv_path)

    if out.get("save_json", True):
        json_path = results_dir / f"{scan_date}_candidates.json"
        json_path.write_text(
            json.dumps(df.to_dict(orient="records"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info("已保存 JSON: %s", json_path)


def _run(
    cfg: dict,
    logger,
    trade_date: str | None = None,
    intraday_end_time: str | None = None,
    force_replay: bool = False,
) -> tuple[pd.DataFrame, str]:
    scan_cfg = cfg["scan"]
    market_cfg = cfg["market"]

    actual_trade_date = _normalize_trade_date(trade_date, scan_cfg["timezone"])
    actual_end_time = _normalize_intraday_end_time(
        intraday_end_time,
        scan_cfg["intraday_end_time"],
    )

    run_mode = "历史回放" if force_replay else "实时"
    logger.info(
        "开始执行自动选股, 模式=%s, 交易日=%s, 截止时间=%s",
        run_mode,
        actual_trade_date,
        actual_end_time,
    )

    if force_replay:
        spot = build_historical_spot_snapshot(
            trade_date=actual_trade_date,
            cutoff_time=actual_end_time,
            logger=logger,
        )
    else:
        spot = get_spot_snapshot()

    logger.info("载入候选快照: %s只", len(spot))

    filtered = apply_market_filters(spot, cfg, logger)
    if filtered.empty:
        logger.info("初筛后无股票")
        return pd.DataFrame(), actual_trade_date

    hard_limit = int(scan_cfg.get("hard_filter_candidate_limit", 40))
    filtered = filtered.head(hard_limit).copy()
    logger.info("进入 K 线评分池: %s只", len(filtered))

    history_lookback_days = int(scan_cfg.get("history_lookback_days", 160))
    kline_rows = []

    for _, row in filtered.iterrows():
        symbol = str(row["代码"]).zfill(6)
        name = str(row["名称"])
        current_price = float(row["最新价"])

        try:
            hist_df = get_daily_hist(symbol, history_lookback_days + 20)
            if force_replay:
                hist_df = _clip_hist_before_trade_date(hist_df, actual_trade_date)

            kline_result = analyze_kline(symbol, name, hist_df, current_price, cfg)

            item = row.to_dict()
            item.update(kline_result.get("metrics", {}))
            item["kline_score"] = int(kline_result.get("kline_score", 0))
            item["kline_reasons"] = " | ".join(kline_result.get("reasons", []))
            kline_rows.append(item)
        except Exception as e:  # noqa: BLE001
            logger.exception("K线分析失败 %s %s: %s", symbol, name, e)

        time.sleep(0.02)

    kline_df = pd.DataFrame(kline_rows)
    if kline_df.empty:
        logger.info("K线评分后无股票")
        return pd.DataFrame(), actual_trade_date

    kline_df = kline_df.sort_values(
        ["kline_score", "量比"],
        ascending=[False, False],
    ).reset_index(drop=True)
    logger.info("K线评分完成: %s只", len(kline_df))

    intraday_limit = int(scan_cfg.get("intraday_candidate_limit", 15))
    candidates = kline_df.head(intraday_limit).copy()

    benchmark = str(market_cfg.get("benchmark_index", "000001"))

    if force_replay:
        idx_df = get_index_minute_on_date(
            code=benchmark,
            trade_date=actual_trade_date,
            cutoff_time=actual_end_time,
        )
    else:
        idx_df = get_index_minute(benchmark, actual_end_time, "1")

    rows = []
    for _, row in candidates.iterrows():
        symbol = str(row["代码"]).zfill(6)
        name = str(row["名称"])

        try:
            if force_replay:
                stock_df = get_stock_minute_on_date(
                    code=symbol,
                    trade_date=actual_trade_date,
                    cutoff_time=actual_end_time,
                )
            else:
                stock_df = get_stock_minute(symbol, actual_end_time, "1")

            intraday_result = analyze_intraday(stock_df, idx_df, cfg)

            item = row.to_dict()
            item.update(intraday_result.get("metrics", {}))
            item["intraday_score"] = int(intraday_result.get("intraday_score", 0))
            item["intraday_reasons"] = " | ".join(intraday_result.get("reasons", []))
            item["total_score"] = combine_scores(
                kline_score=int(item.get("kline_score", 0)),
                intraday_score=int(item.get("intraday_score", 0)),
                volume_ratio=float(item.get("量比", 0) or 0),
            )
            item["why_selected"] = " | ".join(
                [x for x in [item.get("kline_reasons", ""), item.get("intraday_reasons", "")] if x]
            )
            rows.append(item)
        except Exception as e:  # noqa: BLE001
            logger.exception("分时分析失败 %s %s: %s", symbol, name, e)

        time.sleep(0.02)

    result = pd.DataFrame(rows)
    if result.empty:
        logger.info("分时评分后无股票")
        return pd.DataFrame(), actual_trade_date

    result = result.sort_values(
        ["total_score", "量比", "涨跌幅"],
        ascending=[False, False, False],
    ).reset_index(drop=True)

    top_n = int(scan_cfg.get("final_top_n", 5))
    result = result.head(top_n).copy()

    logger.info("输出最终候选: %s只", len(result))
    return result, actual_trade_date


def run_with_config(
    cfg: dict,
    save_results: bool = True,
    logger=None,
    trade_date: str | None = None,
    intraday_end_time: str | None = None,
    force_replay: bool = False,
) -> pd.DataFrame:
    active_logger = logger or setup_logger(cfg["output"]["logs_dir"])
    result, actual_trade_date = _run(
        cfg,
        active_logger,
        trade_date=trade_date,
        intraday_end_time=intraday_end_time,
        force_replay=force_replay,
    )
    if save_results and not result.empty:
        _save_results(result, cfg, active_logger, actual_trade_date)
    return result


def run_once(
    config_path: str = "config.yaml",
    trade_date: str | None = None,
    intraday_end_time: str | None = None,
    force_replay: bool = False,
) -> None:
    cfg = load_config(config_path)
    result = run_with_config(
        cfg,
        save_results=True,
        trade_date=trade_date,
        intraday_end_time=intraday_end_time,
        force_replay=force_replay,
    )

    if result.empty:
        print("本次没有符合条件的股票。")
        return

    display_cols = [
        c for c in [
            "代码",
            "名称",
            "最新价",
            "涨跌幅",
            "换手率",
            "量比",
            "流通市值_亿",
            "kline_score",
            "intraday_score",
            "total_score",
            "why_selected",
        ]
        if c in result.columns
    ]

    print(result[display_cols].to_string(index=False))


def run_schedule(config_path: str = "config.yaml") -> None:
    cfg = load_config(config_path)
    logger = setup_logger(cfg["output"]["logs_dir"])
    scan_time = cfg["scan"]["scan_time"]
    hour, minute = scan_time.split(":")

    scheduler = BlockingScheduler(timezone=cfg["scan"]["timezone"])
    trigger = CronTrigger(day_of_week="mon-fri", hour=int(hour), minute=int(minute))
    scheduler.add_job(run_once, trigger=trigger, args=[config_path], max_instances=1, coalesce=True)

    logger.info("定时任务已启动，每周一到周五 %s 运行", scan_time)
    scheduler.start()