#!/bin/bash
cd "$(dirname "$0")"
chmod +x start_backend.sh start_web.sh 2>/dev/null

echo "启动后端 API (端口 8000)..."
source .venv/bin/activate
pip install -q fastapi uvicorn pydantic 2>/dev/null
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000 &
BACKEND_PID=$!

sleep 2

echo "启动 React 前端 (端口 5173)..."
cd web && npm install && npm run dev &
WEB_PID=$!

echo ""
echo "=========================================="
echo "  后端 API:  http://localhost:8000"
echo "  前端界面:  http://localhost:5173"
echo "  API 文档:  http://localhost:8000/docs"
echo "=========================================="
echo ""
echo "按 Ctrl+C 停止所有服务"

trap "kill $BACKEND_PID $WEB_PID 2>/dev/null" EXIT
wait
