import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def test_eval_dryrun_runs():
    out = subprocess.run(
        [sys.executable, "scripts/eval_text2sql.py", "--dryrun", "--limit", "5"],
        capture_output=True, text=True, timeout=30,
        cwd=str(PROJECT_ROOT),
        env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
    )
    assert out.returncode == 0, f"stderr: {out.stderr}"
    combined = out.stdout + out.stderr
    assert "DRYRUN" in combined or "samples" in combined.lower()
