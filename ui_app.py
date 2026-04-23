from __future__ import annotations

import os
from datetime import time
from pathlib import Path

import pandas as pd
import streamlit as st

from app.config import load_config, merge_config
from app.runner import run_with_config
from app.utils import now_shanghai

CONFIG_PATH = os.getenv("A_SHARE_SELECTOR_CONFIG", "config.yaml")
DISPLAY_COLUMNS = ["代码", "名称"]


@st.cache_data(show_spinner=False)
def load_base_config(config_path: str) -> dict:
    return load_config(config_path)


@st.cache_data(show_spinner=False)
def load_latest_preview(results_dir: str) -> tuple[pd.DataFrame, str | None]:
    results_path = Path(results_dir)
    if not results_path.exists():
        return pd.DataFrame(columns=DISPLAY_COLUMNS), None

    files = sorted(results_path.glob("*_candidates.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return pd.DataFrame(columns=DISPLAY_COLUMNS), None

    latest = files[0]
    df = pd.read_csv(latest)
    visible = df[[c for c in DISPLAY_COLUMNS if c in df.columns]].copy()
    return visible, latest.name


def _time_from_config(text: str) -> time:
    hh, mm, *_ = [int(x) for x in str(text).split(":")]
    return time(hour=hh, minute=mm)


def _time_to_str(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}:00"


def render_number_range(
    label_left: str,
    label_right: str,
    key_prefix: str,
    left_value,
    right_value,
    step=0.1,
    fmt="%.2f",
):
    col1, col2 = st.columns(2)
    with col1:
        left = st.number_input(
            label_left,
            value=left_value,
            step=step,
            format=fmt,
            key=f"{key_prefix}_left",
        )
    with col2:
        right = st.number_input(
            label_right,
            value=right_value,
            step=step,
            format=fmt,
            key=f"{key_prefix}_right",
        )
    return left, right


base_cfg = load_base_config(CONFIG_PATH)
default_preview, preview_name = load_latest_preview(base_cfg["output"]["results_dir"])

st.set_page_config(page_title="A 股盘中选股界面", page_icon="📈", layout="wide")

if "results_df" not in st.session_state:
    st.session_state["results_df"] = default_preview.copy()
if "status_message" not in st.session_state:
    st.session_state["status_message"] = ""

sh_now = now_shanghai(base_cfg["scan"]["timezone"])

st.title("A 股 14:30 盘中自动选股界面")
st.caption(f"配置文件：{Path(CONFIG_PATH).resolve()}  |  上海时间：{sh_now.strftime('%Y-%m-%d %H:%M:%S')}")

info_col1, info_col2, info_col3 = st.columns([1.2, 1, 1])
with info_col1:
    st.info("界面默认加载当前 config.yaml 参数。运行后只展示股票代码和名称，完整明细仍会保存到 data/results。")
with info_col2:
    st.metric("默认 TopN", int(base_cfg["scan"]["final_top_n"]))
with info_col3:
    st.metric("最近结果预览", preview_name or "暂无")

with st.form("selector_form"):
    st.subheader("运行设置")
    use_system_time = st.checkbox("使用系统当前时间作为分时截止时间", value=True)

    time_col1, time_col2, time_col3 = st.columns(3)
    with time_col1:
        benchmark_index = st.text_input("基准指数代码", value=str(base_cfg["market"]["benchmark_index"]))
    with time_col2:
        selected_time = st.time_input(
            "手动截止时间",
            value=_time_from_config(base_cfg["scan"]["intraday_end_time"]),
            disabled=use_system_time,
        )
    with time_col3:
        final_top_n = st.number_input(
            "最终保留数量 TopN",
            min_value=1,
            value=int(base_cfg["scan"]["final_top_n"]),
            step=1,
        )

    flag_col1, flag_col2, flag_col3, flag_col4 = st.columns(4)
    with flag_col1:
        exclude_st = st.checkbox("剔除 ST", value=bool(base_cfg["market"].get("exclude_st", True)))
    with flag_col2:
        exclude_beijing = st.checkbox("剔除北交所", value=bool(base_cfg["market"].get("exclude_beijing", False)))
    with flag_col3:
        exclude_kcb = st.checkbox("剔除科创板", value=bool(base_cfg["market"].get("exclude_kcb", False)))
    with flag_col4:
        exclude_cyb = st.checkbox("剔除创业板", value=bool(base_cfg["market"].get("exclude_cyb", False)))

    with st.expander("硬筛参数", expanded=True):
        pct_min, pct_max = render_number_range(
            "涨跌幅下限(%)",
            "涨跌幅上限(%)",
            "pct_chg",
            float(base_cfg["filters"]["pct_chg_min"]),
            float(base_cfg["filters"]["pct_chg_max"]),
        )
        turnover_min, turnover_max = render_number_range(
            "换手率下限(%)",
            "换手率上限(%)",
            "turnover",
            float(base_cfg["filters"]["turnover_min"]),
            float(base_cfg["filters"]["turnover_max"]),
        )
        price_min, price_max = render_number_range(
            "价格下限(元)",
            "价格上限(元)",
            "price",
            float(base_cfg["filters"]["min_price"]),
            float(base_cfg["filters"]["max_price"]),
        )
        mv_min, mv_max = render_number_range(
            "流通市值下限(亿)",
            "流通市值上限(亿)",
            "float_mv",
            float(base_cfg["filters"]["float_mv_min_yi"]),
            float(base_cfg["filters"]["float_mv_max_yi"]),
        )

        hard_col1, hard_col2, hard_col3 = st.columns(3)
        with hard_col1:
            volume_ratio_min = st.number_input(
                "量比下限",
                value=float(base_cfg["filters"]["volume_ratio_min"]),
                step=0.1,
                format="%.2f",
            )
        with hard_col2:
            hard_limit = st.number_input(
                "硬筛后进入 K 线池数量",
                min_value=1,
                value=int(base_cfg["scan"]["hard_filter_candidate_limit"]),
                step=1,
            )
        with hard_col3:
            intraday_limit = st.number_input(
                "进入分时评分数量",
                min_value=1,
                value=int(base_cfg["scan"]["intraday_candidate_limit"]),
                step=1,
            )

    with st.expander("K 线参数", expanded=False):
        k1, k2, k3 = st.columns(3)
        with k1:
            stepped_up_window = st.number_input(
                "收盘重心窗口(天)",
                min_value=2,
                value=int(base_cfg["kline"]["stepped_up_window"]),
                step=1,
            )
            vol_recent_window = st.number_input(
                "近期均量窗口(天)",
                min_value=1,
                value=int(base_cfg["kline"]["vol_recent_window"]),
                step=1,
            )
            vol_prev_window = st.number_input(
                "前期均量窗口(天)",
                min_value=1,
                value=int(base_cfg["kline"]["vol_prev_window"]),
                step=1,
            )
            vol_stability_window = st.number_input(
                "量能稳定窗口(天)",
                min_value=2,
                value=int(base_cfg["kline"]["vol_stability_window"]),
                step=1,
            )
        with k2:
            history_lookback_days = st.number_input(
                "日线回看天数",
                min_value=80,
                value=int(base_cfg["scan"]["history_lookback_days"]),
                step=5,
            )
            limitup_lookback_days = st.number_input(
                "涨停保护回看天数",
                min_value=10,
                value=int(base_cfg["scan"]["limitup_lookback_days"]),
                step=5,
            )
            near_high_window = st.number_input(
                "近高点窗口(天)",
                min_value=10,
                value=int(base_cfg["kline"]["near_high_window"]),
                step=5,
            )
            overhead_window = st.number_input(
                "上方套牢盘窗口(天)",
                min_value=20,
                value=int(base_cfg["kline"]["overhead_window"]),
                step=5,
            )
        with k3:
            vol_cv_max = st.number_input(
                "量能波动 CV 上限",
                min_value=0.01,
                value=float(base_cfg["kline"]["vol_cv_max"]),
                step=0.01,
                format="%.2f",
            )
            close_to_ma_max_pct = st.number_input(
                "贴近 MA 最大偏离",
                min_value=0.001,
                value=float(base_cfg["kline"]["close_to_ma_max_pct"]),
                step=0.005,
                format="%.3f",
            )
            ma20_break_tolerance_pct = st.number_input(
                "MA20 跌破容忍",
                min_value=0.0,
                value=float(base_cfg["kline"]["ma20_break_tolerance_pct"]),
                step=0.005,
                format="%.3f",
            )
            near_high_max_pct = st.number_input(
                "距离近高最大偏离",
                min_value=0.01,
                value=float(base_cfg["kline"]["near_high_max_pct"]),
                step=0.01,
                format="%.2f",
            )
            overhead_range_pct = st.number_input(
                "上方筹码区间比例",
                min_value=0.01,
                value=float(base_cfg["kline"]["overhead_range_pct"]),
                step=0.01,
                format="%.2f",
            )
            overhead_days_max = st.number_input(
                "上方密集天数上限",
                min_value=0,
                value=int(base_cfg["kline"]["overhead_days_max"]),
                step=1,
            )

    with st.expander("分时参数", expanded=False):
        i1, i2 = st.columns(2)
        with i1:
            vwap_above_ratio_min = st.number_input(
                "站上 VWAP 比例下限",
                min_value=0.0,
                max_value=1.0,
                value=float(base_cfg["intraday"]["vwap_above_ratio_min"]),
                step=0.01,
                format="%.2f",
            )
            last_30min_below_vwap_max = st.number_input(
                "最后30分钟弱于 VWAP 最大次数",
                min_value=0,
                value=int(base_cfg["intraday"]["last_30min_below_vwap_max"]),
                step=1,
            )
        with i2:
            relative_strength_min_pct = st.number_input(
                "相对大盘最小强度(%)",
                value=float(base_cfg["intraday"]["relative_strength_min_pct"]),
                step=0.1,
                format="%.2f",
            )
            afternoon_min_return_pct = st.number_input(
                "午后最小收益(%)",
                value=float(base_cfg["intraday"]["afternoon_min_return_pct"]),
                step=0.1,
                format="%.2f",
            )
            use_avg_price_as_vwap = st.checkbox(
                "优先使用 avg_price 作为 VWAP",
                value=bool(base_cfg["intraday"]["use_avg_price_as_vwap"]),
            )

    with st.expander("评分权重", expanded=False):
        weight_cols = st.columns(4)
        weight_defs = [
            ("stepped_up", "收盘重心抬高"),
            ("ma_5_10_20", "MA5>10>20"),
            ("volume_expansion", "均量放大"),
            ("volume_stability", "量能稳定"),
            ("ma_bullish_full", "MA5>10>20>60"),
            ("ma_slopes_positive", "均线斜率向上"),
            ("close_to_ma", "贴近 MA"),
            ("ma20_not_broken", "MA20 未破"),
            ("near_60d_high", "靠近 60 日高"),
            ("overhead_light", "上方筹码轻"),
            ("above_recent_limitup_low", "涨停保护位"),
            ("vwap_above_ratio", "VWAP 占比"),
            ("afternoon_not_weak", "午后不弱"),
            ("last30_below_vwap", "尾盘弱于 VWAP 次数"),
            ("relative_strength", "强于大盘"),
            ("index_down_stock_flat_or_up_bonus", "大盘弱个股强加分"),
        ]
        weight_values = {}
        for idx, (key, label) in enumerate(weight_defs):
            with weight_cols[idx % 4]:
                weight_values[key] = st.number_input(
                    label,
                    min_value=0,
                    value=int(base_cfg["weights"][key]),
                    step=1,
                    key=f"weight_{key}",
                )

    btn_col1, btn_col2 = st.columns([1, 1])
    with btn_col1:
        submit_query = st.form_submit_button("查询", use_container_width=True, type="primary")
    with btn_col2:
        submit_cancel = st.form_submit_button("取消", use_container_width=True)

if submit_cancel:
    st.session_state["results_df"] = default_preview.copy()
    st.session_state["status_message"] = "已取消当前展示，恢复为最近一次结果预览。"
    st.rerun()

if submit_query:
    run_end_time = (
        _time_to_str(sh_now.time().replace(second=0, microsecond=0))
        if use_system_time
        else _time_to_str(selected_time)
    )
    scan_time = run_end_time[:5]

    override_cfg = {
        "market": {
            "benchmark_index": benchmark_index.strip() or str(base_cfg["market"]["benchmark_index"]),
            "exclude_st": exclude_st,
            "exclude_beijing": exclude_beijing,
            "exclude_kcb": exclude_kcb,
            "exclude_cyb": exclude_cyb,
        },
        "scan": {
            "scan_time": scan_time,
            "intraday_end_time": run_end_time,
            "hard_filter_candidate_limit": int(hard_limit),
            "intraday_candidate_limit": int(intraday_limit),
            "final_top_n": int(final_top_n),
            "history_lookback_days": int(history_lookback_days),
            "limitup_lookback_days": int(limitup_lookback_days),
        },
        "filters": {
            "pct_chg_min": float(pct_min),
            "pct_chg_max": float(pct_max),
            "turnover_min": float(turnover_min),
            "turnover_max": float(turnover_max),
            "volume_ratio_min": float(volume_ratio_min),
            "float_mv_min_yi": float(mv_min),
            "float_mv_max_yi": float(mv_max),
            "min_price": float(price_min),
            "max_price": float(price_max),
        },
        "kline": {
            "stepped_up_window": int(stepped_up_window),
            "vol_recent_window": int(vol_recent_window),
            "vol_prev_window": int(vol_prev_window),
            "vol_stability_window": int(vol_stability_window),
            "vol_cv_max": float(vol_cv_max),
            "close_to_ma_max_pct": float(close_to_ma_max_pct),
            "ma20_break_tolerance_pct": float(ma20_break_tolerance_pct),
            "near_high_window": int(near_high_window),
            "near_high_max_pct": float(near_high_max_pct),
            "overhead_window": int(overhead_window),
            "overhead_range_pct": float(overhead_range_pct),
            "overhead_days_max": int(overhead_days_max),
        },
        "intraday": {
            "vwap_above_ratio_min": float(vwap_above_ratio_min),
            "last_30min_below_vwap_max": int(last_30min_below_vwap_max),
            "relative_strength_min_pct": float(relative_strength_min_pct),
            "afternoon_min_return_pct": float(afternoon_min_return_pct),
            "use_avg_price_as_vwap": use_avg_price_as_vwap,
        },
        "weights": {key: int(value) for key, value in weight_values.items()},
    }

    runtime_cfg = merge_config(base_cfg, override_cfg)

    try:
        with st.spinner("正在执行实时筛选，请稍候..."):
            result_df = run_with_config(runtime_cfg, save_results=True)

        if result_df.empty:
            st.session_state["results_df"] = pd.DataFrame(columns=DISPLAY_COLUMNS)
            st.session_state["status_message"] = f"执行完成：{run_end_time} 无符合条件股票。"
        else:
            visible = result_df[[c for c in DISPLAY_COLUMNS if c in result_df.columns]].copy()
            st.session_state["results_df"] = visible
            st.session_state["status_message"] = f"执行完成：{run_end_time} 共筛出 {len(visible)} 只候选股。"

    except Exception as exc:  # noqa: BLE001
        st.session_state["status_message"] = f"执行失败：{exc}"

status_message = st.session_state.get("status_message", "")
if status_message:
    if status_message.startswith("执行失败"):
        st.error(status_message)
    else:
        st.success(status_message)

st.subheader("筛选结果")
current_results = st.session_state.get("results_df", pd.DataFrame(columns=DISPLAY_COLUMNS))
if current_results is not None and not current_results.empty:
    st.dataframe(current_results, hide_index=True, use_container_width=True)
    st.caption(f"当前仅展示股票代码与名称，共 {len(current_results)} 条。")
else:
    st.warning("当前没有可展示的候选股。")

with st.expander("说明", expanded=False):
    st.markdown(
        """
- 查询：按当前界面参数直接调用现有 pytdx 选股主流程。
- 取消：不回滚代码与配置，只清空当前展示并恢复到最近一次保存结果预览。
- 完整评分、why_selected、CSV/JSON 结果仍会保存到 `data/results/`。
- 如果在 WSL 中启动，浏览器访问 `http://localhost:8501` 即可。
        """
    )