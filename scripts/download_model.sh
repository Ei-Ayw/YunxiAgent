#!/usr/bin/env bash
# ==============================================================================
# scripts/download_model.sh
#
# 下载 XiYanSQL-QwenCoder-3B-2504 的 4-bit MLX 量化版,落到:
#   data/models/xiyansql-3b-4bit/
#
# 4-bit 量化后大小约 2GB(Mac Apple Silicon MLX 格式)
#
# 用法:
#   bash scripts/download_model.sh            # 真下
#   bash scripts/download_model.sh --dry-run  # 只打印提示,不下载
#
# 国内镜像:
#   HF_ENDPOINT=https://hf-mirror.com bash scripts/download_model.sh
#
# 依赖:
#   pip install huggingface_hub mlx_lm
# ==============================================================================

set -e

# ============== 参数 ==============
DRY_RUN=0
if [ "$1" = "--dry-run" ] || [ "$1" = "-n" ]; then
    DRY_RUN=1
fi

REPO_ID="XGenerationLab/XiYanSQL-QwenCoder-3B-2504"
# MLX 4-bit 量化子目录(社区版 — mlx-community 已转好)
MLX_REPO="mlx-community/XiYanSQL-QwenCoder-3B-2504-4bit"
TARGET_DIR="data/models/xiyansql-3b-4bit"

# ============== 工具检查 ==============
if [ $DRY_RUN -eq 0 ]; then
    if ! command -v huggingface-cli >/dev/null 2>&1; then
        echo "[ERROR] huggingface-cli 未找到。请先安装: pip install huggingface_hub"
        exit 1
    fi
fi

# ============== Dry run ==============
if [ $DRY_RUN -eq 1 ]; then
    echo "================================================================"
    echo "[DRY-RUN] would download:"
    echo "  source  : ${MLX_REPO}"
    echo "  dest    : $(pwd)/${TARGET_DIR}"
    echo "  size    : ~2GB (4-bit 量化)"
    echo "  mirror  : ${HF_ENDPOINT:-https://huggingface.co}"
    echo "================================================================"
    echo "下载命令(真下时执行):"
    echo "  HF_ENDPOINT=\${HF_ENDPOINT:-https://huggingface.co} \\"
    echo "    huggingface-cli download ${MLX_REPO} \\"
    echo "    --local-dir ${TARGET_DIR} \\"
    echo "    --local-dir-use-symlinks False"
    echo "================================================================"
    exit 0
fi

# ============== 真下 ==============
echo "================================================================"
echo "下载 MLX 4-bit 量化模型"
echo "  repo    : ${MLX_REPO}"
echo "  dest    : ${TARGET_DIR}"
echo "  mirror  : ${HF_ENDPOINT:-https://huggingface.co}"
echo "================================================================"

mkdir -p "$(dirname "${TARGET_DIR}")"

# 下载(用 symlinks 避免重复占用)
HF_ENDPOINT="${HF_ENDPOINT:-https://huggingface.co}" \
    huggingface-cli download "${MLX_REPO}" \
    --local-dir "${TARGET_DIR}" \
    --local-dir-use-symlinks False

echo "================================================================"
echo "下载完成 → ${TARGET_DIR}"
echo "下一步:在 .env 设置"
echo "  T2SQL_BACKEND=mlx"
echo "  T2SQL_MODEL_PATH=$(pwd)/${TARGET_DIR}"
echo "================================================================"
