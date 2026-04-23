from __future__ import annotations

import logging
from typing import Dict

import requests


def build_message(df) -> str:
    if df is None or df.empty:
        return "自动选股结果：本次无符合条件的股票。"
    lines = ["自动选股结果："]
    for idx, row in df.iterrows():
        lines.append(
            f"{idx + 1}. {row['symbol']} {row['name']} | 总分 {row['total_score']:.1f} | 涨幅 {row['pct_chg']:.2f}% | 换手 {row['turnover']:.2f}% | 量比 {row['volume_ratio']:.2f}"
        )
    return "\n".join(lines)


def send_notification(df, cfg: Dict, logger: logging.Logger) -> None:
    notify_cfg = cfg["notify"]
    if not notify_cfg.get("enabled", False):
        return

    message = build_message(df)
    mode = notify_cfg.get("mode", "console")
    webhook_url = notify_cfg.get("webhook_url", "")

    if mode == "console":
        logger.info("通知内容:\n%s", message)
        return

    if not webhook_url:
        logger.warning("通知已启用，但 webhook_url 为空，跳过发送")
        return

    try:
        if mode == "dingtalk":
            payload = {"msgtype": "text", "text": {"content": message}}
        elif mode == "feishu":
            payload = {"msg_type": "text", "content": {"text": message}}
        else:
            logger.warning("未知通知模式: %s", mode)
            return

        resp = requests.post(webhook_url, json=payload, timeout=10)
        resp.raise_for_status()
        logger.info("通知发送成功: %s", mode)
    except Exception as exc:  # noqa: BLE001
        logger.warning("通知发送失败: %s", exc)
