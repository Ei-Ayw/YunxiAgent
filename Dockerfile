# syntax=docker/dockerfile:1.7
# =================================================================
# YunxiAgent 应用镜像 (C-1)
#
# 多阶段构建：
#   builder : 装系统/Python 依赖到独立 venv
#   runtime : 精简运行时 + 非 root 用户 + healthcheck
#
# 同一镜像承载 App 与 ArchiveWorker，通过覆盖 CMD 区分:
#   App    : 默认 CMD (uvicorn)
#   Worker : docker run ... python -m workers.archive_worker
#
# 构建:
#   docker build -t yunxi-agent:latest .
# =================================================================

# -------- Stage 1: builder --------
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 编译依赖 (hiredis / asyncpg 等 C 扩展需要 gcc)
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

# 独立 venv，后续可整体拷贝到 runtime
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --upgrade pip \
    && pip install -r /tmp/requirements.txt

# -------- Stage 2: runtime --------
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    APP_HOME=/app

# 仅装运行时必需 (curl 用于 healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
    && rm -rf /var/lib/apt/lists/*

# 非 root 运行，降低容器逃逸风险
RUN groupadd --system yunxi && useradd --system --gid yunxi --home ${APP_HOME} yunxi

# 拷贝 venv
COPY --from=builder --chown=yunxi:yunxi /opt/venv /opt/venv

WORKDIR ${APP_HOME}

# 源代码：只拷必要目录
COPY --chown=yunxi:yunxi backend  ${APP_HOME}/backend
COPY --chown=yunxi:yunxi workers  ${APP_HOME}/workers

# 挂载点 (K8s PVC 或 docker volume 覆盖)
RUN mkdir -p ${APP_HOME}/data/logs ${APP_HOME}/data/user_memory ${APP_HOME}/data/avatars \
    && chown -R yunxi:yunxi ${APP_HOME}/data

USER yunxi

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://localhost:8000/ >/dev/null || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
