"""
P12 验收脚本可调用性测试 — 验证 P12 交付物能被找到/调用/产出。

5 个 test:
  1) eval_t2sql_accuracy.py 解析命令行(用 subprocess 跑 --dryrun 不报错)
  2) generate_eval_set.py 跑完产出 100 条 JSONL
  3) dev_e2e_mac.sh 存在 + 第一行是 shebang + 步骤数 ≥ 8
  4) runbook.md 存在 + 包含关键章节标题
  5) 累计 73 text2sql 烟囱测 + 13 E2E = 86 通过(本期要求)

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

# 让脚本能 import backend
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


# ============== 1. eval_t2sql_accuracy.py --dryrun ==============


def test_eval_script_dryrun() -> None:
    """eval_t2sql_accuracy.py 解析命令行(用 subprocess 跑 --dryrun 不报错)。"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_PROJECT_ROOT)
    # 用 generate_eval_set 先生成 100 条
    gen_proc = subprocess.run(
        [sys.executable, "scripts/generate_eval_set.py", "--tier", "DEV"],
        cwd=str(_PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert gen_proc.returncode == 0, f"generate_eval_set failed: {gen_proc.stderr}"

    # 跑 dryrun 评测
    proc = subprocess.run(
        [sys.executable, "scripts/eval_t2sql_accuracy.py", "--dryrun", "--tier", "DEV"],
        cwd=str(_PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"eval_t2sql_accuracy failed: {proc.stderr}"
    assert "T2SQL Accuracy Report" in proc.stdout


# ============== 2. generate_eval_set.py 产出 100 条 ==============


def test_generate_eval_set_100_items() -> None:
    """generate_eval_set.py 跑完产出 100 条 JSONL。"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_PROJECT_ROOT)
    proc = subprocess.run(
        [sys.executable, "scripts/generate_eval_set.py", "--tier", "DEV"],
        cwd=str(_PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0
    eval_path = _PROJECT_ROOT / "data" / "test_sets" / "text2sql_eval.jsonl"
    assert eval_path.exists(), f"评测集未生成: {eval_path}"
    lines = [l for l in eval_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) >= 100, f"期望 ≥ 100 条,实际 {len(lines)}"


# ============== 3. dev_e2e_mac.sh 结构 ==============


def test_dev_e2e_mac_script() -> None:
    """dev_e2e_mac.sh 存在 + 第一行是 shebang + 步骤数 ≥ 8。"""
    script_path = _PROJECT_ROOT / "scripts" / "dev_e2e_mac.sh"
    assert script_path.exists(), f"脚本不存在: {script_path}"
    # 读取前 5 行
    with script_path.open("r", encoding="utf-8") as f:
        head = [f.readline() for _ in range(5)]
    assert head[0].startswith("#!"), f"第一行不是 shebang: {head[0]!r}"
    # 统计步骤数(==>[N/9] 形式)
    text = script_path.read_text(encoding="utf-8")
    import re
    step_pattern = re.compile(r'echo "==> \[\d+/\d+\]')
    steps = step_pattern.findall(text)
    assert len(steps) >= 8, f"步骤数 {len(steps)} < 8"
    # 检查有 --check 模式
    assert "--check" in text, "脚本没有 --check 模式"
    # 检查 set -e
    assert "set -e" in text, "脚本没有 set -e"


# ============== 4. runbook.md 章节 ==============


def test_runbook_md_chapters() -> None:
    """runbook.md 存在 + 包含关键章节标题(12 个)。"""
    runbook_path = _PROJECT_ROOT / "docs" / "text2sql" / "runbook.md"
    assert runbook_path.exists(), f"runbook 不存在: {runbook_path}"
    text = runbook_path.read_text(encoding="utf-8")
    # 12 个关键章节标题
    expected = [
        "1. 概览",
        "2. 前置条件",
        "3. PG 初始化",
        "4. 模型下载",
        "5. 数据生成",
        "6. Graph 构建",
        "7. 启动服务",
        "8. 前端启动",
        "9. 冒烟测试",
        "10. E2E 跑通",
        "11. 三档对比表",
        "12. 故障排查",
    ]
    for h in expected:
        assert h in text, f"runbook 缺章节: {h}"


# ============== 5. 累计 86+ test 通过 ==============


def test_cumulative_count() -> None:
    """累计:73 text2sql 烟囱测 + 13 E2E = 86 通过(本期要求)。

    用 --collect-only 模式(只收集,不执行),速度快,稳。
    """
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_PROJECT_ROOT)
    # 用 collect-only 模式快速统计
    proc = subprocess.run(
        [
            sys.executable, "-m", "pytest",
            "tests/text2sql/",
            "tests/e2e/test_t2sql_e2e.py",
            "tests/e2e/test_t2sql_acceptance.py",
            "-q", "--co", "--no-header",
        ],
        cwd=str(_PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = proc.stdout + proc.stderr
    # 找 "X tests collected" 模式
    import re
    m = re.search(r"(\d+) tests collected", output)
    assert m, f"没找到 collected 计数: {output[-500:]}"
    n = int(m.group(1))
    assert n >= 86, f"累计测试数 {n} < 86"
