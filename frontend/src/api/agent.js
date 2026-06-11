/**
 * 模块: agent.js
 *
 * 功能描述: 前端与后端 Agent 服务的通信封装。
 * 已增加用户管理、头像上传、auth 自动注入、Stream/SSE 重试。
 *
 * 鉴权约定:
 * - /auth/register 与 /auth/login 是公开端点,无需 token
 * - 其余 /api/v1/* 都需要 Authorization: Bearer <JWT>
 * - token 存 localStorage STORAGE_KEYS.accessToken
 * - 启动时 userStore.ensureAuth() 会保证 token 存在 (调 /auth/register 自动注册)
 */

const API_BASE_URL = 'http://localhost:8000/api/v1'
export { API_BASE_URL }
const API_ORIGIN = API_BASE_URL.replace('/api/v1', '')

// Langfuse SaaS 域名。生产可由 .env 注入 VITE_LANGFUSE_HOST 覆盖。
const LANGFUSE_PUBLIC_HOST = import.meta.env.VITE_LANGFUSE_HOST || 'https://jp.cloud.langfuse.com'
export const buildLangfuseTraceUrl = (traceId) => {
  if (!traceId) return ''
  return `${LANGFUSE_PUBLIC_HOST}/trace/${traceId}`
}

// localStorage 键名集中管理(供其他模块 import 用)
export const STORAGE_KEYS = {
  accessToken: 'yunxi.access_token',
  userId: 'yunxi.user_id',
  username: 'yunxi.username',
}

// ------------------- Auth 工具 -------------------

export const getAuthToken = () => {
  try {
    return localStorage.getItem(STORAGE_KEYS.accessToken) || ''
  } catch (_) {
    return ''
  }
}

export const setAuthToken = (token) => {
  try {
    if (token) localStorage.setItem(STORAGE_KEYS.accessToken, token)
    else localStorage.removeItem(STORAGE_KEYS.accessToken)
  } catch (_) {}
}

export const clearAuthToken = () => setAuthToken('')

/**
 * 统一构造请求头: 若 localStorage 有 token 则注入 Authorization。
 * 公开端点(register / login)也走这个 helper,只是没 token 时不报错。
 */
const authHeaders = (extra = {}) => {
  const h = { ...extra }
  const token = getAuthToken()
  if (token) h['Authorization'] = `Bearer ${token}`
  return h
}

/**
 * 统一 fetch 状态守卫:非 2xx 抛出友好错误,带状态码与 statusText。
 * P0-拦截: 401 → 自动清 token + 跳 /login,避免 ChatView 反复 401 噪音。
 */
const checkStatus = (response) => {
  if (response.status === 401) {
    // 401 意味 token 无效/缺失。同步清 localStorage 残留,跳 /login。
    // 用 dispatchEvent 让 main.js / router 都能听到,避免循环 import。
    try {
      clearAuthToken()
      localStorage.removeItem(STORAGE_KEYS.userId)
      // 通知 App 层:401 触发了,需要重新路由
      window.dispatchEvent(new CustomEvent('yunxi:auth-401', {
        detail: { url: response.url, status: 401 }
      }))
    } catch (_) { /* SSR / 非浏览器环境忽略 */ }
    throw new Error('未登录或登录已过期,请重新登录')
  }
  if (!response.ok) {
    throw new Error(`请求失败: ${response.status} ${response.statusText || ''}`.trim())
  }
  return response
}
/* --- 用户管理 --- */

const normalizeAvatarPath = (user) => {
  if (!user) return user
  const avatarPath = user.avatar_path
  if (avatarPath && avatarPath.startsWith('/')) {
    return { ...user, avatar_path: `${API_ORIGIN}${avatarPath}` }
  }
  return user
}

export const listUsers = async () => {
  const response = await fetch(`${API_BASE_URL}/user/list`, { headers: authHeaders() })
  checkStatus(response)
  const data = await response.json()
  return Array.isArray(data) ? data.map(normalizeAvatarPath) : data
}

export const createUser = async (username) => {
  const formData = new FormData()
  formData.append('username', username)
  const response = await fetch(`${API_BASE_URL}/user/create`, {
    method: 'POST',
    headers: authHeaders(),  // FormData 模式不要 Content-Type, 浏览器自动带 boundary
    body: formData
  })
  checkStatus(response)
  const data = await response.json()
  return normalizeAvatarPath(data)
}

export const uploadAvatar = async (userId, file) => {
  const formData = new FormData()
  formData.append('file', file)
  const response = await fetch(`${API_BASE_URL}/user/${userId}/avatar`, {
    method: 'POST',
    headers: authHeaders(),
    body: formData
  })
  checkStatus(response)
  const data = await response.json()
  if (data?.avatar_url?.startsWith('/')) {
    data.avatar_url = `${API_ORIGIN}${data.avatar_url}`
  }
  return data
}

export const updateUserProfile = async (userId, data) => {
  const response = await fetch(`${API_BASE_URL}/user/${userId}/profile`, {
    method: 'PUT',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(data)
  })
  checkStatus(response)
  return await response.json()
}

export const getUserProfile = async (userId) => {
  const response = await fetch(`${API_BASE_URL}/user/${userId}/profile`, { headers: authHeaders() })
  checkStatus(response)
  const data = await response.json()
  return normalizeAvatarPath(data)
}

/* --- Auth 公开端点(无 token) --- */

/**
 * 注册新用户并颁发 JWT。返回 { user_id, access_token, username, ... }
 * 公开端点, 不带 Authorization。
 */
export const registerUser = async (username) => {
  const response = await fetch(`${API_BASE_URL}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username }),
  })
  checkStatus(response)
  return await response.json()
}

/**
 * 登录(简化版:凭 username 颁发 token)。返回 { user_id, access_token, ... }
 * 公开端点, 不带 Authorization。
 */
export const loginUser = async (username) => {
  console.log('[agent.js] loginUser called, fetching:', `${API_BASE_URL}/auth/login`)
  const response = await fetch(`${API_BASE_URL}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username }),
  })
  console.log('[agent.js] loginUser response status:', response.status)
  checkStatus(response)
  const data = await response.json()
  console.log('[agent.js] loginUser response data:', data)
  return data
}

/* --- 技能与 MCP 管理 --- */

export const fetchSkillList = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/list`, { headers: authHeaders() })
  checkStatus(response)
  return await response.json()
}

export const reloadSkills = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/reload`, {
    method: 'POST',
    headers: authHeaders(),
  })
  checkStatus(response)
  return await response.json()
}

export const fetchMcpStatus = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/mcp/status`, { headers: authHeaders() })
  checkStatus(response)
  return await response.json()
}

export const fetchToolSchemas = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/tools`, { headers: authHeaders() })
  checkStatus(response)
  return await response.json()
}

/* --- 会话管理 --- */

export const listSessions = async (userId = 'guest_user') => {
  const response = await fetch(`${API_BASE_URL}/chat/sessions`, { headers: authHeaders() })
  checkStatus(response)
  return await response.json()
}

export const getSessionMessages = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}/messages`, { headers: authHeaders() })
  checkStatus(response)
  return await response.json()
}

export const createSession = async (userId = 'guest_user') => {
  const response = await fetch(`${API_BASE_URL}/chat/session`, {
    method: 'POST',
    headers: authHeaders(),
  })
  checkStatus(response)
  const data = await response.json()
  return data.session_id
}

export const deleteSession = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}`, {
    method: 'DELETE',
    headers: authHeaders(),
  })
  checkStatus(response)
  return await response.json()
}

/**
 * 一次性清空某用户的所有会话(后端原子操作,1 次 HTTP 解决)。
 * 返回 { status, deleted, message }
 */
export const clearAllSessions = async (userId = 'guest_user') => {
  const response = await fetch(`${API_BASE_URL}/chat/sessions`, {
    method: 'DELETE',
    headers: authHeaders(),
  })
  checkStatus(response)
  return await response.json()
}

/* --- 用户反馈(👍/👎) --- */

export const submitFeedback = async (sessionId, payload) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}/feedback`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  })
  checkStatus(response)
  return await response.json()
}

// P0-C: 拉取会话历史 feedback 列表,后端端点若不存在(404)由调用方 catch 静默
export const getSessionFeedback = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}/feedback`, {
    method: 'GET',
    headers: authHeaders(),
  })
  checkStatus(response)
  return response.json()
}

/* --- 流式对话 --- */

// P0-3: SSE 默认超时时间(2 分钟),超时后 abort 并抛错给 UI
const STREAM_TIMEOUT_MS = 120000
// P0-3: 自动重连参数(指数退避 1s/2s/4s/8s)
const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 16000]
const MAX_RETRY_COUNT = 5

/**
 * P0-3: 对 fetchAgentStream 增加自动重连(指数退避)。
 * 网络断开 / 超时会触发重试,直到成功或重试次数耗尽。
 *
 * @param {string} sessionId
 * @param {string} prompt
 * @param {(type, payload) => void} onEvent
 * @param {AbortSignal} signal - 来自调用方的中止信号
 * @param {{ onRetry?: (info: { attempt: number, delayMs: number, reason: string }) => void }} [opts]
 */
export const fetchAgentStreamWithRetry = async (sessionId, prompt, onEvent, signal, opts = {}) => {
  let lastError = null
  for (let attempt = 0; attempt <= MAX_RETRY_COUNT; attempt++) {
    if (signal?.aborted) {
      const e = new Error('aborted')
      e.name = 'AbortError'
      throw e
    }
    try {
      await fetchAgentStream(sessionId, prompt, onEvent, signal)
      return
    } catch (err) {
      lastError = err
      if (err?.name === 'AbortError') throw err
      if (attempt >= MAX_RETRY_COUNT) break
      const delay = RETRY_DELAYS_MS[Math.min(attempt, RETRY_DELAYS_MS.length - 1)]
      try { opts.onRetry?.({ attempt: attempt + 1, delayMs: delay, reason: err?.message || 'unknown' }) } catch (_) {}
      await new Promise((resolve) => setTimeout(resolve, delay))
    }
  }
  throw lastError || new Error('SSE stream failed after retries')
}

/**
 * 解析单行 SSE data: 字段,把识别到的事件通过 onEvent(type, payload) 抛出。
 * 返回值: 若该行触发了"有用事件"(text / trace / tool_result / langfuse / error),
 *        返回 true,让调用方更新 emittedUsefulEvent 闭包变量。
 * 若为 [DONE] 哨兵,返回 'DONE',让调用方提前终止。
 *
 * @param {string} line      - 单行 SSE 文本
 * @param {(type, payload) => void} onEvent - 事件回调
 * @param {object} [ctx]     - 上下文 { eventType }  来自当前 SSE event 的 event: 字段
 */
const parseSseLine = (line, onEvent, ctx = {}) => {
  // P2-FFF2: 兼容 \r\n 换行,strip 行尾 \r
  const cleanLine = line.endsWith('\r') ? line.slice(0, -1) : line
  // P0-G: 支持 SSE event: 字段, 优先用它决定 type, 缺失时 fallback 到 JSON payload 字段
  if (cleanLine.startsWith('event: ')) {
    ctx.eventType = cleanLine.slice(7).trim()
    return false
  }
  if (!cleanLine.startsWith('data: ')) return false
  const dataStr = cleanLine.slice(6).trim()
  if (!dataStr) return false
  if (dataStr === '[DONE]') return 'DONE'

  let dataObj
  try {
    dataObj = JSON.parse(dataStr)
  } catch (e) {
    // P0-I: JSON 解析失败不再静默,便于排查后端推送格式问题
    console.warn('[SSE] JSON parse failed:', line, e)
    return false
  }

  // P0-G: 优先使用 SSE event: 字段决定 type
  const et = (ctx.eventType || '').toLowerCase()
  if (et === 'text' && Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
    onEvent('text', dataObj.content)
    return true
  }
  if (et === 'trace' && dataObj.trace) {
    onEvent('trace', dataObj.trace)
    return true
  }
  if (et === 'tool_result' && dataObj.tool_result) {
    onEvent('tool_result', dataObj.tool_result)
    return true
  }
  if (et === 'status' && dataObj.status) {
    onEvent('status', dataObj.status)
    return false
  }
  if (et === 'metrics' && dataObj.metrics) {
    onEvent('metrics', dataObj.metrics)
    return false
  }
  if (et === 'langfuse' && dataObj.langfuse && dataObj.langfuse.trace_id) {
    onEvent('langfuse', dataObj.langfuse)
    return true
  }
  if (et === 'error' && dataObj.error) {
    onEvent('error', dataObj.error)
    return true
  }

  // Fallback: 没有 event: 字段时,按 JSON payload 字段推断
  if (dataObj.trace) {
    onEvent('trace', dataObj.trace)
    return true
  }
  if (dataObj.tool_result) {
    onEvent('tool_result', dataObj.tool_result)
    return true
  }
  if (dataObj.reasoning === true && Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
    // 思维链不作为主回答渲染，避免打乱 Trace/Answer 顺序
    return false
  }
  if (Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
    onEvent('text', dataObj.content)
    return true
  }
  if (dataObj.status) {
    onEvent('status', dataObj.status)
    return false
  }
  if (dataObj.metrics) {
    onEvent('metrics', dataObj.metrics)
    return false
  }
  if (dataObj.langfuse && dataObj.langfuse.trace_id) {
    onEvent('langfuse', dataObj.langfuse)
    return true
  }
  if (dataObj.error) {
    onEvent('error', dataObj.error)
    return true
  }
  return false
}

/**
 * P0-E: 第四个参数支持 AbortSignal,可在外部中止流式请求
 * P0-3: 增加 STREAM_TIMEOUT_MS 超时,超时后 abort 并抛错
 */
export const fetchAgentStream = async (sessionId, prompt, onEvent, signal) => {
  // P0-3: 设置整体超时计时器
  const controller = new AbortController()
  const timeoutId = setTimeout(() => {
    try { controller.abort() } catch (_) {}
  }, STREAM_TIMEOUT_MS)
  // 若调用方传入自己的 signal,中止时同步触发
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timeoutId)
      const e = new Error('aborted')
      e.name = 'AbortError'
      throw e
    }
    signal.addEventListener('abort', () => {
      try { controller.abort() } catch (_) {}
    }, { once: true })
  }

  let response
  try {
    response = await fetch(`${API_BASE_URL}/chat/stream`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        session_id: sessionId,
        prompt: prompt,
      }),
      signal: controller.signal,
    })
  } catch (err) {
    // P1-防御: 无论 AbortError 还是普通网络错误,都先清掉外层 120s 计时器,
    // 避免 setTimeout 引用已 reject 的 controller,直到 120s 后才释放。
    clearTimeout(timeoutId)
    if (err?.name === 'AbortError') {
      throw err
    }
    if (controller.signal.aborted) {
      const e = new Error('SSE 请求超时或被中止')
      e.name = 'AbortError'
      throw e
    }
    throw err
  }

  if (!response.ok) {
    clearTimeout(timeoutId)
    checkStatus(response)
    // checkStatus 对非 401 也会抛错,走到这里说明是其他 HTTP 错误
  }

  if (!response.body) {
    clearTimeout(timeoutId)
    throw new Error('响应体为空,无法读取流式数据')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let done = false
  let sseBuffer = ''

  let emittedUsefulEvent = false

  // 通用:解析一组 SSE 行(多行字符串)中的 data: 字段
  // P0-G: 把 event: 字段作为 ctx 透传到 parseSseLine
  const processLines = (text) => {
    const lines = text.split('\n')
    const ctx = {}
    for (const line of lines) {
      const result = parseSseLine(line, onEvent, ctx)
      if (result === 'DONE') return true
      if (result === true) emittedUsefulEvent = true
    }
    return false
  }

  try {
    while (!done) {
      // P0-3: 每次 read 也套一个超时,避免长时间没数据
      const readPromise = reader.read()
      const timer = setTimeout(() => {
        try { controller.abort() } catch (_) {}
      }, STREAM_TIMEOUT_MS)
      let value, doneReading
      try {
        const result = await readPromise
        value = result.value
        doneReading = result.done
      } catch (err) {
        clearTimeout(timer)
        if (err?.name === 'AbortError' || controller.signal.aborted) {
          const e = new Error('SSE 流读取超时或被中止')
          e.name = 'AbortError'
          throw e
        }
        throw err
      }
      clearTimeout(timer)
      done = doneReading

      if (value) {
        sseBuffer += decoder.decode(value, { stream: true })
        const events = sseBuffer.split('\n\n')
        sseBuffer = events.pop() || ''

        for (const evt of events) {
          if (processLines(evt)) {
            clearTimeout(timeoutId)
            reader.cancel().catch(() => {})
            return
          }
        }
      }
    }
  } finally {
    clearTimeout(timeoutId)
  }

  // 收尾:处理可能残留的 buffer(没有 \n\n 结尾的最后一条事件)
  if (sseBuffer.trim()) {
    processLines(sseBuffer)
  }

  if (!emittedUsefulEvent) {
    onEvent('error', '本次流式响应未返回可渲染内容,请查看后端日志。')
  }
}

/**
 * P5: 解析单条 SSE 事件块。
 * 接受 "data: {...}\n\n" 形式;支持 [DONE] 哨兵。
 * 失败返回 null(让调用方选择是忽略还是上报)。
 */
export function parseSseEvent(rawChunk) {
  if (typeof rawChunk !== "string") return null;
  const m = rawChunk.match(/^data:\s*(.*?)\n\n/s);
  if (!m) return null;
  const body = m[1];
  if (body === "[DONE]") return { done: true };
  try {
    return JSON.parse(body);
  } catch {
    return null;
  }
}
