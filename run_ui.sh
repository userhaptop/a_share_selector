#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"
export A_SHARE_SELECTOR_CONFIG="${A_SHARE_SELECTOR_CONFIG:-$(pwd)/config.yaml}"
python -m streamlit run ui_app.py --server.address 0.0.0.0 --server.port 8501