# A 股一夜持股自动选股器（pytdx 版）

这版项目使用 `pytdx` 作为实时行情与 K 线数据入口，适合在 WSL / Linux 环境运行。

## 运行前提

你当前项目里的 `app/data_fetcher.py` 需要已经是 pytdx 版，并且下面测试至少通过过一次：

- `python tdx_smoke_test.py`
- `python -c "from app.data_fetcher import get_spot_snapshot; print(get_spot_snapshot().head())"`

## 推荐运行环境

- Ubuntu / WSL
- Python 3.10+
- VS Code Remote - WSL

## 安装依赖

```bash
pip install -r requirements.txt