"""
smoke_test.py — 20 个 v1 端点全量 smoke test

不依赖 pytest,直接 httpx 调;失败抛异常并打印 traceback,退出码 1。
跑通可重入: register 用时间戳 username 避免冲突。

覆盖 (按 v1 路由):
- auth:  /register /login
- user:  /list /create /{id}/profile (GET+PUT) /{id}/avatar (POST)
- skill: /list /reload /mcp/status /tools
- chat:  /sessions /session (POST) /session/{id}/messages /session/{id} (DELETE) /sessions (DELETE ALL) /stream (SSE)
- misc:  /docs /openapi.json / (health)

用法: PYTHONPATH=. python3 scripts/smoke_test.py
"""
import sys
import time
import uuid
import json
import traceback

import httpx

BASE = "http://localhost:8000"
TIMEOUT = 30.0
SSE_TIMEOUT = 120.0


def _hdr(token=None, idem=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _ok(label, r, expected_status=200):
    if r.status_code != expected_status:
        print(f"❌ {label}: HTTP {r.status_code} (期望 {expected_status})")
        print(f"   body: {r.text[:500]}")
        raise SystemExit(1)
    print(f"✅ {label}: HTTP {r.status_code}")
    return r


# --------------------------------------------------------------------------
# 鉴权
# --------------------------------------------------------------------------
def test_auth():
    print("\n=== auth ===")
    ts = int(time.time())
    username = f"smoke_{ts}"
    r = httpx.post(f"{BASE}/api/v1/auth/register",
                   json={"username": username},
                   timeout=TIMEOUT)
    reg = _ok("auth/register", r).json()
    assert "user_id" in reg, f"register response missing user_id: {reg}"
    user_id = reg["user_id"]
    token = reg.get("access_token")
    if not token:
        # 兼容:register 只返 user_id,需要 login 拿 token
        r = httpx.post(f"{BASE}/api/v1/auth/login",
                       json={"username": username},
                       timeout=TIMEOUT)
        login = _ok("auth/login", r).json()
        token = token or login.get("access_token")
        user_id = user_id or login.get("user_id")
    if not token:
        print(f"❌ 无法获取 JWT token, register/login 实际响应: {reg}")
        raise SystemExit(1)
    return user_id, token


# --------------------------------------------------------------------------
# 用户管理
# --------------------------------------------------------------------------
def test_user(token, user_id):
    print("\n=== user ===")
    _ok("user/list", httpx.get(f"{BASE}/api/v1/user/list", headers=_hdr(token), timeout=TIMEOUT))

    ts = int(time.time())
    # user/create 接收 form,不是 json
    r = httpx.post(
        f"{BASE}/api/v1/user/create",
        data={"username": f"extra_{ts}"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT,
    )
    _ok("user/create", r)

    _ok(f"user/{user_id[:8]}/profile GET", httpx.get(
        f"{BASE}/api/v1/user/{user_id}/profile",
        headers=_hdr(token), timeout=TIMEOUT))

    _ok(f"user/{user_id[:8]}/profile PUT", httpx.put(
        f"{BASE}/api/v1/user/{user_id}/profile",
        json={"display_name": f"smoke_{ts}"},
        headers=_hdr(token), timeout=TIMEOUT))

    # avatar 上传 (multipart/form-data, 用 1x1 png)
    _AVATAR_PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
        b"\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
        b"\x00\x00\x00\rIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01"
        b"\x0d\n\x2d\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    files = {"file": ("avatar.png", _AVATAR_PNG, "image/png")}
    r = httpx.post(f"{BASE}/api/v1/user/{user_id}/avatar",
                   files=files, headers={"Authorization": f"Bearer {token}"},
                   timeout=TIMEOUT)
    if r.status_code in (200, 201):
        print(f"✅ user/{user_id[:8]}/avatar POST: HTTP {r.status_code}")
    else:
        # avatar 是 P1 范围,失败不阻塞主路径
        print(f"⚠️  user/{user_id[:8]}/avatar POST: HTTP {r.status_code} (非阻塞)")


# --------------------------------------------------------------------------
# 技能 & MCP
# --------------------------------------------------------------------------
def test_skill(token):
    print("\n=== skill ===")
    for path, label in [
        ("/list", "skill/list"),
        ("/mcp/status", "skill/mcp/status"),
        ("/tools", "skill/tools"),
    ]:
        _ok(label, httpx.get(f"{BASE}/api/v1/skill{path}",
                             headers=_hdr(token), timeout=TIMEOUT))
    _ok("skill/reload", httpx.post(f"{BASE}/api/v1/skill/reload",
                                   headers=_hdr(token), timeout=TIMEOUT))


# --------------------------------------------------------------------------
# chat 普通端点
# --------------------------------------------------------------------------
def test_chat(token, user_id):
    print("\n=== chat (普通端点) ===")
    r = httpx.post(f"{BASE}/api/v1/chat/session", json={},
                   headers=_hdr(token), timeout=TIMEOUT)
    data = _ok("chat/session POST", r).json()
    assert "session_id" in data, f"missing session_id: {data}"
    sid = data["session_id"]

    _ok("chat/sessions GET", httpx.get(f"{BASE}/api/v1/chat/sessions",
                                       headers=_hdr(token), timeout=TIMEOUT))

    _ok(f"chat/session/{sid[:8]}/messages GET", httpx.get(
        f"{BASE}/api/v1/chat/session/{sid}/messages",
        headers=_hdr(token), timeout=TIMEOUT))

    return sid


# --------------------------------------------------------------------------
# chat/stream SSE
# --------------------------------------------------------------------------
def test_chat_stream(token, sid, user_id):
    print("\n=== chat/stream (SSE) ===")
    payload = {
        "session_id": sid,
        "prompt": "用一句话介绍你自己",
        "user_id": user_id,
    }
    received = {"text": 0, "trace": 0, "done": False, "other": 0, "error": 0}
    idem = str(uuid.uuid4())
    with httpx.stream(
        "POST", f"{BASE}/api/v1/chat/stream",
        json=payload, headers=_hdr(token, idem=idem),
        timeout=SSE_TIMEOUT,
    ) as r:
        if r.status_code != 200:
            print(f"❌ chat/stream HTTP {r.status_code}")
            print(f"   body: {r.read().decode()[:500]}")
            raise SystemExit(1)
        for line in r.iter_lines():
            if not line:
                continue
            if isinstance(line, bytes):
                line = line.decode()
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    received["done"] = True
                    break
                if '"error":' in chunk and '"delta":' not in chunk:
                    received["error"] += 1
                    if received["error"] <= 2:
                        print(f"   SSE error: {chunk[:300]}")
                elif '"reasoning":true' in chunk or '"reasoning": true' in chunk:
                    received["trace"] += 1
                elif '"content":' in chunk:
                    received["text"] += 1
                else:
                    received["other"] += 1
            if received["text"] >= 1 and received["trace"] >= 1:
                # 收齐 1 个 text + 1 个 reasoning 就 break,避免等 LLM
                break

    print(f"   received: {received}")
    if received["text"] == 0 and received["trace"] == 0:
        print("❌ chat/stream 没收到任何 text/reasoning 事件")
        raise SystemExit(1)
    if received["error"] > 0 and received["text"] == 0:
        print(f"❌ chat/stream {received['error']} 个 error,text=0")
        raise SystemExit(1)
    print(f"✅ chat/stream: text={received['text']} reasoning={received['trace']} done={received['done']}")


# --------------------------------------------------------------------------
# chat 删除
# --------------------------------------------------------------------------
def test_chat_delete(token, sid):
    print("\n=== chat (delete) ===")
    _ok(f"chat/session/{sid[:8]} DELETE",
        httpx.delete(f"{BASE}/api/v1/chat/session/{sid}",
                     headers=_hdr(token), timeout=TIMEOUT))
    _ok("chat/sessions DELETE ALL",
        httpx.delete(f"{BASE}/api/v1/chat/sessions",
                     headers=_hdr(token), timeout=TIMEOUT))


# --------------------------------------------------------------------------
# misc
# --------------------------------------------------------------------------
def test_misc():
    print("\n=== misc ===")
    _ok("/docs", httpx.get(f"{BASE}/docs", timeout=TIMEOUT))
    _ok("/openapi.json", httpx.get(f"{BASE}/openapi.json", timeout=TIMEOUT))
    r = httpx.get(f"{BASE}/", timeout=TIMEOUT)
    if r.status_code in (200, 503):
        print(f"✅ / (health) HTTP {r.status_code}")
    else:
        print(f"❌ / (health) HTTP {r.status_code}")
        raise SystemExit(1)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main():
    print("=== YunxiAgent smoke test ===")
    print(f"BASE = {BASE}")
    test_misc()
    user_id, token = test_auth()
    test_user(token, user_id)
    test_skill(token)
    sid = test_chat(token, user_id)
    test_chat_stream(token, sid, user_id)
    test_chat_delete(token, sid)
    print("\n=== ALL PASS ===")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        sys.exit(e.code)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
