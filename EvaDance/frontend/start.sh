#!/bin/bash
# 启动 EvaDance 前端
cd "$(dirname "$0")"
if [ ! -d node_modules ]; then
  npm install
fi
npm run dev
