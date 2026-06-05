#!/usr/bin/env bash
# 注册/更新 Langfuse 自定义模型定义。
# 用法: source .env && ./scripts/register_langfuse_models.sh
#
# 价格单位: USD/token。汇率换算公式: 元/1M / 7.2 / 1,000,000
set -euo pipefail

: "${LANGFUSE_BASE_URL:?需要先 source .env 设置 LANGFUSE_BASE_URL}"
: "${LANGFUSE_PUBLIC_KEY:?需要先 source .env 设置 LANGFUSE_PUBLIC_KEY}"
: "${LANGFUSE_SECRET_KEY:?需要先 source .env 设置 LANGFUSE_SECRET_KEY}"

API="${LANGFUSE_BASE_URL}/api/public/models"
AUTH=(-u "${LANGFUSE_PUBLIC_KEY}:${LANGFUSE_SECRET_KEY}")

post_model() {
  local name="$1" pattern="$2" in_price="$3" out_price="$4"
  echo "=== ${name} (in=${in_price} out=${out_price}) ==="
  curl -sS -X POST "$API" "${AUTH[@]}" \
    -H "Content-Type: application/json" \
    -d "{\"modelName\":\"${name}\",\"matchPattern\":\"${pattern}\",\"unit\":\"TOKENS\",\"inputPrice\":${in_price},\"outputPrice\":${out_price}}" \
    | head -c 220
  echo ""
}

# 已注册(2026-06-05)
post_model "glm-4.7-flash" '(?i)^glm-4\.7-flash$' 0 0
post_model "glm-4.7"       '(?i)^glm-4\.7$'       0.0000002778 0.0000011111
post_model "embedding-3"   '(?i)^embedding-3$'   0.0000000694 0
post_model "glm-4-flash"   '(?i)^glm-4-flash$'   0 0
post_model "glm-4-air"     '(?i)^glm-4-air$'     0.0000000694 0.0000000694
post_model "glm-4-plus"    '(?i)^glm-4-plus$'    0.000000694  0.000000694
post_model "glm-4-long"    '(?i)^glm-4-long$'    0.000000139  0.000000139

echo ""
echo "✅ 全部注册完成。Langfuse UI → Settings → Models 可查看/编辑。"
