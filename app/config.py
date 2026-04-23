from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

import yaml


DEFAULT_CONFIG: Dict[str, Any] = {
    "market": {
        "benchmark_index": "000001",
        "exclude_st": True,
        "exclude_beijing": False,
        "exclude_kcb": False,
        "exclude_cyb": False,
    },
    "scan": {
        "scan_time": "14:30",
        "intraday_end_time": "14:30:00",
        "timezone": "Asia/Shanghai",
        "hard_filter_candidate_limit": 40,
        "intraday_candidate_limit": 15,
        "final_top_n": 5,
        "history_lookback_days": 160,
        "limitup_lookback_days": 60,
    },
    "filters": {
        "pct_chg_min": 3.0,
        "pct_chg_max": 5.0,
        "turnover_min": 5.0,
        "turnover_max": 10.0,
        "volume_ratio_min": 1.0,
        "float_mv_min_yi": 50.0,
        "float_mv_max_yi": 200.0,
        "min_price": 2.0,
        "max_price": 120.0,
    },
    "kline": {
        "stepped_up_window": 5,
        "ma_short": 5,
        "ma_mid": 10,
        "ma_long": 20,
        "ma_trend": 60,
        "vol_recent_window": 3,
        "vol_prev_window": 3,
        "vol_stability_window": 10,
        "vol_cv_max": 0.60,
        "close_to_ma_max_pct": 0.05,
        "ma20_break_tolerance_pct": 0.01,
        "near_high_window": 60,
        "near_high_max_pct": 0.08,
        "overhead_window": 120,
        "overhead_range_pct": 0.10,
        "overhead_days_max": 15,
    },
    "intraday": {
        "vwap_above_ratio_min": 0.75,
        "last_30min_below_vwap_max": 8,
        "relative_strength_min_pct": 0.50,
        "afternoon_min_return_pct": -0.80,
        "use_avg_price_as_vwap": True,
    },
    "weights": {
        "stepped_up": 6,
        "ma_5_10_20": 6,
        "volume_expansion": 8,
        "volume_stability": 6,
        "ma_bullish_full": 12,
        "ma_slopes_positive": 8,
        "close_to_ma": 6,
        "ma20_not_broken": 6,
        "near_60d_high": 6,
        "overhead_light": 8,
        "above_recent_limitup_low": 8,
        "vwap_above_ratio": 10,
        "afternoon_not_weak": 5,
        "last30_below_vwap": 5,
        "relative_strength": 5,
        "index_down_stock_flat_or_up_bonus": 5,
    },
    "output": {
        "results_dir": "./data/results",
        "cache_dir": "./data/cache",
        "logs_dir": "./logs",
        "save_json": True,
        "save_csv": True,
    },
    "notify": {
        "enabled": False,
        "mode": "console",
        "webhook_url": "",
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def ensure_output_dirs(cfg: Dict[str, Any]) -> Dict[str, Any]:
    for key in ("results_dir", "cache_dir", "logs_dir"):
        Path(cfg["output"][key]).mkdir(parents=True, exist_ok=True)
    return cfg


def merge_config(base_cfg: Dict[str, Any], override_cfg: Dict[str, Any] | None = None) -> Dict[str, Any]:
    cfg = deepcopy(base_cfg)
    if override_cfg:
        _deep_merge(cfg, deepcopy(override_cfg))
    return ensure_output_dirs(cfg)


def load_config(config_path: str | Path) -> Dict[str, Any]:
    cfg = deepcopy(DEFAULT_CONFIG)
    path = Path(config_path)
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            user_cfg = yaml.safe_load(f) or {}
        _deep_merge(cfg, user_cfg)

    return ensure_output_dirs(cfg)