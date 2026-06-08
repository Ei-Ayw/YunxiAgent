"""
lf_timing_test.py — 验证 trace 何时在 Langfuse Cloud 可查

假设: trace_id 推给前端时,SDK 还没把 trace 推到云端。
验证: 收到 SSE [DONE] 后立即查 Langfuse API,看 trace_id 是否已在云端。
"""
import time
import json
import sys
import uuid
import httpx
from datetime import datetime

BASE = "http://localhost:8000"
LF_BASE = "https://jp.cloud.langfuse.com"
LF_AUTH = ("pk-lf-06d8e192-fc60-4c3d-aa57-25a311fbd3eb",
           "sk-lf-9bd706a2-5f31-4847-b890-7c2137388ced")


def get_token():
    ts = int(time.time())
    r = httpx.post(f"{BASE}/api/v1/auth/register",
                   json={"username": f"timing_{ts}_{uuid.uuid4().hex[:6]}"})
    return r.json()["access_token"]


def chat(token, sid, prompt="hi"):
    r = httpx.post(f"{BASE}/api/v1/chat/session?user_id=x",
                   headers={"Authorization": f"Bearer {token}"})
    sid = r.json()["session_id"]
    trace_id = None
    t_sse_start = None
    t_sse_done = None
    with httpx.stream("POST", f"{BASE}/api/v1/chat/stream",
                      json={"session_id": sid, "prompt": prompt},
                      headers={"Authorization": f"Bearer {token}",
                               "Content-Type": "application/json"},
                      timeout=60) as resp:
        t_sse_start = time.time()
        for line in resp.iter_lines():
            if not line or isinstance(line, bytes):
                continue
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    t_sse_done = time.time()
                    break
                try:
                    obj = json.loads(chunk)
                except Exception:
                    continue
                if "langfuse" in obj and obj["langfuse"].get("trace_id"):
                    trace_id = obj["langfuse"]["trace_id"]
                    print(f"  [SSE] 收到 trace_id @ t={time.time()-t_sse_start:.2f}s : {trace_id[:12]}")
    if t_sse_done is None:
        t_sse_done = time.time()
    return trace_id, t_sse_start, t_sse_done


def check_lf(trace_id, label):
    """直接调 Langfuse public API 看 trace 是否已落云端。"""
    r = httpx.get(f"{LF_BASE}/api/public/traces/{trace_id}", auth=LF_AUTH, timeout=10)
    if r.status_code == 200:
        return True, r.json()
    return False, r.text[:200]


def main():
    print("=== Langfuse 推送时序测试 ===\n")
    token = get_token()
    print(f"  拿 token 成功 (t0 = T)")

    trace_id, t_start, t_done = chat(token, None)
    print(f"  SSE 流结束 @ t={t_done-t_start:.2f}s")

    # 立刻查 + 每隔 1s 再查,直到 8s
    for delay in [0, 1, 2, 3, 5, 8]:
        time.sleep(delay if delay == 0 else 1)
        ok, payload = check_lf(trace_id, f"t+{delay}s")
        marker = "✅ 在云端" if ok else "❌ 还没上云"
        print(f"  t+{delay}s : {marker} ({trace_id[:12]})")
        if ok:
            print(f"     → trace 落库耗时: {(time.time()-t_done):.2f}s (SSE 结束之后)")
            print(f"     → 用户点 link 时的可见性: {('OK' if delay <= 2 else '需要 reload')}")
            return

    print(f"\n⚠️  8s 后还没上云,可能 SDK flush 失败或网络问题")
    sys.exit(1)


if __name__ == "__main__":
    main()
