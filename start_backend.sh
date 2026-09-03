#!/bin/bash
cd "$(dirname "$0")"
source .venv/bin/activate
pip install -q fastapi uvicorn pydantic 2>/dev/null
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
