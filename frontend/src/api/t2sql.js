/**
 * 模块: t2sql.js
 *
 * 功能描述: Text-to-SQL 后端 API 封装。
 * - 流式端点 /api/v1/t2sql/stream 走 SSE
 * - 解析逻辑沿用 agent.js 的 parseSseLine 风格(event: 字段 + data: 行)
 * - 终止: data: [DONE] 哨兵
 *
 * 鉴权: 走现有 JWT, 由 buildAuthHeaders() 注入 Authorization 头。
 */

import { API_BASE_URL, getAuthToken } from './agent.js'

/**
 * 内部用: 构造带 Authorization 头的请求头(不强制引入未导出的 authHeaders)。
 */
const buildAuthHeaders = (extra = {}) => {
  const h = { ...extra }
  const token = getAuthToken()
  if (token) h['Authorization'] = `Bearer ${token}`
  return h
}

/**
 * 解析单条 SSE 事件块("event: X\ndata: Y\n\n")。
 * 返回 { event, data }。哨兵 [DONE] 返回 null,让调用方终止。
 */
function parseSseEventBlock(block) {
  if (typeof block !== 'string' || !block.trim()) return null
  let eventName = ''
  let dataStr = ''
  for (const line of block.split('\n')) {
    // strip \r 兼容 \r\n
    const clean = line.endsWith('\r') ? line.slice(0, -1) : line
    if (clean.startsWith('event: ')) {
      eventName = clean.slice(7).trim()
    } else if (clean.startsWith('data: ')) {
      dataStr = clean.slice(6).trim()
    } else if (clean.startsWith(':')) {
      // SSE 注释(心跳),忽略
      continue
    }
  }
  if (!dataStr) return null
  if (dataStr === '[DONE]') return { __done: true }
  let data
  try {
    data = JSON.parse(dataStr)
  } catch (e) {
    console.warn('[t2sql SSE] JSON parse failed:', block, e)
    return null
  }
  return { event: eventName || 'message', data }
}

/**
 * 流式调用 /t2sql/stream,产出 async iterator,每条 yield { event, data }。
 * 用法:
 *   for await (const { event, data } of fetchT2sqlStream({ question })) { ... }
 *
 * @param {{ question: string, requestId?: string, sessionId?: string, signal?: AbortSignal }} args
 */
export async function* fetchT2sqlStream({ question, requestId, sessionId, signal }) {
  if (!question || !String(question).trim()) {
    throw new Error('question 不能为空')
  }
  const body = {
    question: String(question).trim(),
    request_id: requestId || null,
    session_id: sessionId || null,
  }
  const response = await fetch(`${API_BASE_URL}/t2sql/stream`, {
    method: 'POST',
    headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
    signal,
  })
  if (!response.ok) {
    // 让上游能识别 401 之类的鉴权错误
    const err = new Error(`请求失败: ${response.status}`)
    err.status = response.status
    throw err
  }
  if (!response.body) {
    throw new Error('响应体为空,无法读取流式数据')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      // SSE 事件以 \n\n 分隔
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() || ''
      for (const block of blocks) {
        if (!block.trim()) continue
        const parsed = parseSseEventBlock(block)
        if (!parsed) continue
        if (parsed.__done) return
        yield parsed
      }
    }
  } finally {
    try { reader.releaseLock() } catch (_) {}
  }
  // 收尾:处理最后一段没换行的 buffer
  if (buffer.trim()) {
    const parsed = parseSseEventBlock(buffer)
    if (parsed && !parsed.__done) yield parsed
  }
}

/**
 * 非流式:同步跑完整链路,返 QueryOrchestratorResult dict。
 */
export async function fetchT2sqlQuery({ question, requestId, sessionId }) {
  if (!question || !String(question).trim()) {
    throw new Error('question 不能为空')
  }
  const response = await fetch(`${API_BASE_URL}/t2sql/query`, {
    method: 'POST',
    headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      question: String(question).trim(),
      request_id: requestId || null,
      session_id: sessionId || null,
    }),
  })
  if (!response.ok) {
    const err = new Error(`请求失败: ${response.status}`)
    err.status = response.status
    throw err
  }
  return await response.json()
}

/**
 * 提交反馈(up/down/1-5 + 评语)。
 */
export async function postT2sqlFeedback({ messageId, rating, comment, traceId }) {
  const response = await fetch(`${API_BASE_URL}/t2sql/feedback`, {
    method: 'POST',
    headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      message_id: messageId,
      rating,
      comment: comment || null,
      trace_id: traceId || null,
    }),
  })
  if (!response.ok) {
    const err = new Error(`反馈失败: ${response.status}`)
    err.status = response.status
    throw err
  }
  return await response.json()
}

/**
 * 健康检查。
 */
export async function getT2sqlHealth() {
  const response = await fetch(`${API_BASE_URL}/t2sql/health`, {
    headers: buildAuthHeaders(),
  })
  if (!response.ok) {
    const err = new Error(`健康检查失败: ${response.status}`)
    err.status = response.status
    throw err
  }
  return await response.json()
}

/**
 * 暴露给测试用:解析单条 SSE 块。
 */
export const __test__ = { parseSseEventBlock }
