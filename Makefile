# P1-AA1: YunxiAgent Makefile
# 用法: make <target>
# 列出所有: make help

SHELL := /bin/bash

# ---------- 基础路径 ----------
BACKEND_DIR := backend
FRONTEND_DIR := frontend
VENV := $(BACKEND_DIR)/.venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
UVICORN := $(VENV)/bin/uvicorn

# ---------- 帮助 ----------
.PHONY: help
help:
	@echo "YunxiAgent 常用命令:"
	@echo "  make install   - 装后端 venv + 前端 npm + 创建 .env"
	@echo "  make dev       - 启后端 + 前端 (两个独立进程)"
	@echo "  make dev-be    - 只启后端 (uvicorn --reload :8000)"
	@echo "  make dev-fe    - 只启前端 (vite :5173)"
	@echo "  make test      - 跑 pytest"
	@echo "  make test-cov  - 跑 pytest + 覆盖率"
	@echo "  make lint      - ruff + 前端 lint"
	@echo "  make fmt       - 格式化"
	@echo "  make health    - curl 健康检查"
	@echo "  make clean     - 清缓存 / venv / node_modules"

# ---------- 安装 ----------
.PHONY: install
install:
	@if [ ! -f .env ]; then cp .env.example .env && echo "已创建 .env (请填入真实 Key)"; fi
	@python3 -m venv $(VENV)
	$(PIP) install -U pip
	$(PIP) install -r $(BACKEND_DIR)/requirements.txt
	cd $(FRONTEND_DIR) && npm install

# ---------- 开发 ----------
.PHONY: dev
dev:
	@echo "启动后端 + 前端 (Ctrl-C 两次退出)"
	@$(MAKE) -j 2 dev-be dev-fe

.PHONY: dev-be
dev-be:
	$(UVICORN) backend.main:app --reload --host 0.0.0.0 --port 8000

.PHONY: dev-fe
dev-fe:
	cd $(FRONTEND_DIR) && npm run dev

# ---------- 测试 ----------
.PHONY: test
test:
	cd $(BACKEND_DIR) && $(PY) -m pytest -v

.PHONY: test-cov
test-cov:
	cd $(BACKEND_DIR) && $(PY) -m pytest --cov=backend --cov-report=term-missing --cov-report=html

# ---------- Lint / Format ----------
.PHONY: lint
lint:
	cd $(BACKEND_DIR) && $(PY) -m ruff check .
	cd $(FRONTEND_DIR) && npm run lint 2>/dev/null || echo "(前端 lint 跳过)"

.PHONY: fmt
fmt:
	cd $(BACKEND_DIR) && $(PY) -m ruff format .
	cd $(FRONTEND_DIR) && npx prettier --write . 2>/dev/null || echo "(前端 prettier 跳过)"

# ---------- 健康检查 ----------
.PHONY: health
health:
	@curl -s http://localhost:8000/ | head -c 200 || echo "后端未启动"
	@echo ""
	@curl -s -o /dev/null -w "前端 HTTP %{http_code}\n" http://localhost:5173/ || echo "前端未启动"

# ---------- 清理 ----------
.PHONY: clean
clean:
	rm -rf $(VENV) $(FRONTEND_DIR)/node_modules $(FRONTEND_DIR)/dist
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true
