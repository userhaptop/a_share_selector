import argparse
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from app.runner import run_once, run_schedule


def main():
    parser = argparse.ArgumentParser(description="A 股 14:30 自动选股系统（pytdx 版）")
    sub = parser.add_subparsers(dest="command", required=True)

    p1 = sub.add_parser("run", help="立即运行一次")
    p1.add_argument("--config", default="config.yaml")
    p1.add_argument(
        "--date",
        default=None,
        help="指定回放交易日，格式 YYYY-MM-DD；不传则默认当天实时运行",
    )
    p1.add_argument(
        "--time",
        dest="run_time",
        default=None,
        help="指定分时截止时间，格式 HH:MM 或 HH:MM:SS；不传则使用 config 中的 intraday_end_time",
    )

    p2 = sub.add_parser("schedule", help="按配置时间定时运行")
    p2.add_argument("--config", default="config.yaml")

    p3 = sub.add_parser("ui", help="启动可视化交互界面")
    p3.add_argument("--config", default="config.yaml")
    p3.add_argument("--host", default="0.0.0.0")
    p3.add_argument("--port", type=int, default=8501)

    args = parser.parse_args()

    if args.command == "run":
        # 只要传了 date 或 time，就走“回放模式”
        force_replay = bool(args.date or args.run_time)
        run_once(
            args.config,
            trade_date=args.date,
            intraday_end_time=args.run_time,
            force_replay=force_replay,
        )
        return

    if args.command == "schedule":
        run_schedule(args.config)
        return

    if args.command == "ui":
        if importlib.util.find_spec("streamlit") is None:
            print("未检测到 streamlit，请先安装：")
            print("python -m pip install streamlit")
            print("或")
            print("python -m pip install -r requirements.txt")
            sys.exit(1)

        env = os.environ.copy()
        env["A_SHARE_SELECTOR_CONFIG"] = str(Path(args.config).resolve())
        env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"

        subprocess.run(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "ui_app.py",
                "--server.address",
                args.host,
                "--server.port",
                str(args.port),
            ],
            check=True,
            env=env,
        )
        return


if __name__ == "__main__":
    main()