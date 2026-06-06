"""
fc_test.py — FC 链路专项测试

发一个明显需要 get_system_time 工具的 prompt,
看 LLM 会不会主动返回 tool_use 事件,工具能不能被实际执行。
"""
import sys
import json
import time
import uuid
import httpx

BASE = "http://localhost:8000"
TIMEOUT = 60.0
SSE_TIMEOUT = 120.0


def _hdr(token=None, idem=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if idem:
        h["Idempotency-Key"] = idem
    return h


def main():
    print("=== FC 链路测试 ===")

    # 1. 拿一个 JWT
    ts = int(time.time())
    username = f"fc_{ts}"
    r = httpx.post(f"{BASE}/api/v1/auth/register",
                   json={"username": username}, timeout=TIMEOUT)
    assert r.status_code == 200, f"register fail: {r.text}"
    reg = r.json()
    user_id = reg["user_id"]
    token = reg.get("access_token")
    print(f"  user_id={user_id[:8]}... token={'已拿到' if token else '缺失'}")

    # 2. 拿工具 schema
    r = httpx.get(f"{BASE}/api/v1/skill/tools", headers=_hdr(token), timeout=TIMEOUT)
    assert r.status_code == 200, f"tools fail: {r.text}"
    tools = r.json()
    # 看有没有 get_system_time
    tool_names = [t.get("function", {}).get("name") if "function" in t else t.get("name") for t in tools]
    print(f"  已注册工具数: {len(tools)}, 含 get_system_time? {'get_system_time' in tool_names}")
    if "get_system_time" not in tool_names:
        print("⚠️  工具集中没 get_system_time,换个工具名")
        # 退而求其次,用 list_loaded_skills
        if "list_loaded_skills" in tool_names:
            target_tool = "list_loaded_skills"
        else:
            target_tool = tool_names[0]
    else:
        target_tool = "get_system_time"
    print(f"  本次目标工具: {target_tool}")

    # 3. 创建 session
    r = httpx.post(f"{BASE}/api/v1/chat/session", json={},
                   headers=_hdr(token), timeout=TIMEOUT)
    sid = r.json()["session_id"]
    print(f"  session_id={sid[:8]}...")

    # 4. 发 chat,prompt 引导调用工具
    if target_tool == "get_system_time":
        prompt = "请告诉我现在几点了,需要先调用 get_system_time 工具"
    elif target_tool == "list_loaded_skills":
        prompt = "请先调用 list_loaded_skills 工具看看系统加载了哪些 skill,然后告诉我"
    else:
        prompt = f"请先调用 {target_tool} 工具,然后告诉我结果"

    payload = {"session_id": sid, "prompt": prompt, "user_id": user_id}
    idem = str(uuid.uuid4())
    print(f"\n  prompt: {prompt}\n")
    print("--- SSE 流开始 ---")

    received = {"text": 0, "reasoning": 0, "tool_call": 0,
                "tool_result": 0, "trace": 0, "metrics": 0, "other": 0, "error": 0}
    text_buffer = ""
    tool_calls_seen = []
    final_text = ""
    with httpx.stream("POST", f"{BASE}/api/v1/chat/stream",
                      json=payload, headers=_hdr(token, idem=idem),
                      timeout=SSE_TIMEOUT) as r:
        if r.status_code != 200:
            print(f"❌ HTTP {r.status_code}")
            print(f"   body: {r.read().decode()[:500]}")
            sys.exit(1)
        for line in r.iter_lines():
            if not line:
                continue
            if isinstance(line, bytes):
                line = line.decode()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                break
            try:
                obj = json.loads(chunk)
            except Exception:
                continue
            # 分类
            if "error" in obj and "delta" not in obj:
                received["error"] += 1
                print(f"  ❌ ERROR: {obj['error'][:200]}")
            elif "tool_call" in obj:
                received["tool_call"] += 1
                tcs = obj["tool_call"].get("tool_calls") or []
                for tc in tcs:
                    tool_calls_seen.append(tc.get("function", {}).get("name", "?"))
                    print(f"  🔧 tool_call: {tc.get('function', {}).get('name')} args={tc.get('function', {}).get('arguments', '')[:120]}")
            elif "tool_result" in obj:
                received["tool_result"] += 1
                tr = obj["tool_result"]
                # 顶层 tool_result 事件 (执行结果) 才计数
                if "name" in tr and "content" in tr:
                    print(f"  ✅ tool_result: {tr.get('name')} -> {tr.get('content', '')[:120]}")
                    tool_calls_seen.append(tr.get("name", "?"))
            elif obj.get("content") and obj.get("reasoning"):
                received["reasoning"] += 1
            elif "content" in obj:
                received["text"] += 1
                text_buffer += obj["content"]
            elif "trace" in obj:
                received["trace"] += 1
                trace = obj["trace"]
                stage = trace.get("stage", "")
                title = trace.get("title", "")
                content = trace.get("content", "")[:120]
                # LLM 调工具的事件是 trace.type=tool_call 或 stage=tool_call
                ttype = trace.get("type", "")
                if ttype == "tool_call" or stage == "tool_call":
                    # trace.tool_call 的 content 形如 "执行工具: search_history, get_system_time"
                    received["tool_call"] += 1
                    print(f"  🔧 LLM tool_call: {content}")
                elif stage in ("reasoning_start", "tool_result", "reasoning_end"):
                    print(f"  📌 {stage}: {title} | {content}")
            elif "metrics" in obj:
                received["metrics"] += 1
            else:
                received["other"] += 1

    print("--- SSE 流结束 ---\n")
    final_text = text_buffer

    # 5. 报告
    print(f"  事件统计: {received}")
    print(f"  最终文本: {final_text[:300]}")
    print()

    if received["tool_call"] > 0 and target_tool in tool_calls_seen:
        print(f"✅ FC 链路打通: LLM 主动调了 {target_tool} 工具")
        if received["tool_result"] > 0:
            print("✅ 工具实际执行了 (有 tool_result 事件)")
        else:
            print("⚠️  LLM 调了工具但没看到 tool_result (可能编排器跳过了执行)")
    elif target_tool in tool_calls_seen:
        print(f"✅ LLM 调了 {target_tool},事件计数: {received}")
    else:
        print(f"⚠️  LLM 没调 {target_tool},但事件收到了: {received}")
        if received["text"] > 0:
            print(f"   (LLM 直接答了: {final_text[:200]})")
        if received["error"] > 0:
            print(f"   (有 {received['error']} 个错误事件)")


if __name__ == "__main__":
    main()
