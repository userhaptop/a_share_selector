from __future__ import annotations


def combine_scores(kline_score: int, intraday_score: int, volume_ratio: float) -> int:
    bonus = 0
    if volume_ratio >= 2.0:
        bonus += 3
    elif volume_ratio >= 1.5:
        bonus += 1
    return int(kline_score + intraday_score + bonus)