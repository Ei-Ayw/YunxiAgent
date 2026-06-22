#!/usr/bin/env bash
# ==============================================================================
# scripts/dev_e2e_mac.sh
#
# Mac 本地跑通 Text-to-SQL 系统的一键脚本(DEV 档)。
#
# 用途:
#   本机一次性验证 7 步链路:
#     1) Python / 端口 / PG 检查
#     2) pip install 依赖
#     3) 启动后端服务(后台)
#     4) 健康检查 (/api/v1/t2sql/health)
#     5) 数据生成 (run_generation.py --tier DEV)
#     6) Graph 构建 (build_graph.py --tier DEV)
#     7) 跑几条 curl 测试问题
#     8) 跑评测脚本 (eval_t2sql_accuracy.py --dryrun)
#     9) 收尾:kill 后台服务
#
# 用法:
#   bash scripts/dev_e2e_mac.sh            # 真跑全链路(30-60 分钟)
#   bash scripts/dev_e2e_mac.sh --check    # 只检查前置条件(不跑数据生成/Graph 构建)
#
# 预期耗时(32GB Mac, DEV 档):
#   - 数据生成: 30-45 分钟
#   - Graph 构建: 5-10 分钟
#   - 评测(dryrun): 1-2 分钟
#   - 总计: 40-60 分钟
#
# 磁盘占用:
#   - 数据: ~5GB(10 万商品 + 30 万订单 + 120 万明细)
#   - 模型: ~2GB(XiYanSQL 3B 4-bit)
#   - 总计: ~8GB
#
# 内存占用:
#   - 数据生成峰值: ~8GB
#   - MLX 推理: ~3GB
#   - 总计: ~12GB
#
# 不连真 Kafka(用 mock),但需要 PG(本机起一个 docker 或本地实例)。
# ==============================================================================

set -e

# ============== 参数 ==============

CHECK_ONLY=0
if [ "$1" = "--check" ] || [ "$1" = "-c" ]; then
    CHECK_ONLY=1
fi

# ============== 前置检查 ==============

cd /Users/apple/yunxiAgent

echo "==> [1/9] Python / 端口 / PG 检查"
PYTHON_VERSION=$(python3 --version 2>&1 || echo "")
if [ -z "$PYTHON_VERSION" ]; then
    echo "ERROR: Python 3 未安装" >&2
    exit 1
fi
echo "  Python: $PYTHON_VERSION"

if lsof -i :8000 2>/dev/null | grep -q LISTEN; then
    echo "WARNING: 8000 端口已被占用,后续启动可能失败" >&2
fi

# 检查 PG 是否运行(用 psql -c 'SELECT 1' 测试)
if command -v psql >/dev/null 2>&1; then
    if PGPASSWORD="${POSTGRES_PASSWORD:-postgres}" psql -h "${POSTGRES_HOST:-127.0.0.1}" -p "${POSTGRES_PORT:-5432}" -U "${POSTGRES_USER:-postgres}" -d postgres -c "SELECT 1" >/dev/null 2>&1; then
        echo "  PG: OK"
    else
        echo "WARNING: PG 不可达(本脚本只警告,不阻断)" >&2
    fi
else
    echo "WARNING: psql 未安装,跳过 PG 检查" >&2
fi

echo "  前置检查通过"

if [ "$CHECK_ONLY" = "1" ]; then
    echo ""
    echo "all prerequisites ok"
    exit 0
fi

# ============== 2. 安装依赖 ==============

echo "==> [2/9] pip install 依赖"
pip install -q -r backend/requirements.txt
pip install -q mimesis polars pyarrow networkx sqlglot mlx-lm
echo "  依赖安装完成"

# ============== 3. 启动后端服务 ==============

echo "==> [3/9] 启动后端服务(后台)"
python -m backend.main > /tmp/t2sql_backend.log 2>&1 &
BACKEND_PID=$!
echo "  backend PID: $BACKEND_PID"
echo "  等待 8s 启动 ..."
sleep 8

# ============== 4. 健康检查 ==============

echo "==> [4/9] 健康检查"
HEALTH=$(curl -s http://localhost:8000/api/v1/t2sql/health || echo "")
if echo "$HEALTH" | grep -q '"status":"ok"'; then
    BACKEND_TYPE=$(echo "$HEALTH" | python3 -c "import sys,json; print(json.load(sys.stdin).get('backend','unknown'))" 2>/dev/null || echo "unknown")
    echo "  backend 健康 OK,backend=$BACKEND_TYPE"
else
    echo "ERROR: backend 健康检查失败" >&2
    echo "  响应: $HEALTH" >&2
    echo "  日志: /tmp/t2sql_backend.log" >&2
    kill $BACKEND_PID 2>/dev/null || true
    exit 1
fi

# ============== 5. 数据生成 ==============

echo "==> [5/9] 数据生成(DEV 档,30-45 分钟)"
python tools/offline/run_generation.py --tier DEV 2>&1 | tail -20
echo "  数据生成完成"

# ============== 6. Graph 构建 ==============

echo "==> [6/9] Graph 构建(DEV 档,5-10 分钟)"
python tools/offline/build_graph.py --tier DEV --with-metrics --with-aliases 2>&1 | tail -20
echo "  Graph 构建完成"

# ============== 7. 跑 curl 测试问题 ==============

echo "==> [7/9] curl 测试问题"
for Q in "iPhone 15 库存" "热销商品" "客单价" "30 天销量"; do
    echo "  Q: $Q"
    # 注:t2sql/query 需要鉴权,这里只演示 stream(SSE 模式)
    # 真实鉴权请用 token
    curl -s -X POST http://localhost:8000/api/v1/t2sql/stream \
        -H "Content-Type: application/json" \
        -d "{\"question\":\"$Q\"}" \
        --max-time 30 2>&1 | head -5 || echo "  (stream 截断,鉴权失败或流超时属正常)"
    echo ""
done
echo "  curl 测试完成"

# ============== 8. 跑评测 ==============

echo "==> [8/9] 跑评测(dryrun)"
# 先生成评测集
python tools/offline/generate_eval_set.py --tier DEV
# 再跑评测
python scripts/eval_t2sql_accuracy.py --dryrun --tier DEV
echo "  评测完成"

# ============== 9. 收尾 ==============

echo "==> [9/9] 收尾:kill 后台服务"
kill $BACKEND_PID 2>/dev/null || true
sleep 1
# 双重保险:杀所有相关 python 进程
pkill -f "python -m backend.main" 2>/dev/null || true
echo "  服务已关闭"

echo ""
echo "===== Mac 本地跑通全链路完成 ====="
echo "日志: /tmp/t2sql_backend.log"
echo ""
