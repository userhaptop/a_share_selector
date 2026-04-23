@echo off
cd /d %~dp0
set A_SHARE_SELECTOR_CONFIG=%cd%\config.yaml
python -m streamlit run ui_app.py --server.address 0.0.0.0 --server.port 8501