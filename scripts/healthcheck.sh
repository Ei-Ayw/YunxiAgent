#!/usr/bin/env bash
# P2-AAA2: 健康检查脚本 — CI / pre-deploy 用。
# 同时检测后端 (/api/v1/) 和前端 (/)。

set -e

BE_URL="${BACKEND_URL:-http://localhost:8000/api/v1/}"
FE_URL="${FRONTEND_URL:-http://localhost:5173/}"

echo "🩺 YunxiAgent 健康检查"
echo "─────────────────────"

# 后端
echo -n "  后端 ($BE_URL) ... "
be_code=$(curl -s -o /dev/null -w "%{http_code}" "$BE_URL" || echo "000")
if [[ "$be_code" =~ ^(200|503)$ ]]; then
  echo "✅ HTTP $be_code"
else
  echo "❌ HTTP $be_code"
  exit 1
fi

# 前端
echo -n "  前端 ($FE_URL) ... "
fe_code=$(curl -s -o /dev/null -w "%{http_code}" "$FE_URL" || echo "000")
if [[ "$fe_code" == "200" ]]; then
  echo "✅ HTTP $fe_code"
else
  echo "❌ HTTP $fe_code"
  exit 1
fi

echo "─────────────────────"
echo "✅ 全绿"
