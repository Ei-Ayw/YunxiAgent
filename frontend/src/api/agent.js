/**
 * 模块: agent.js
 *
 * 功能描述: 前端与后端 Agent 服务的 SSE 流式通信封装。
 * 通过 fetch API 发送 POST 请求，并以 ReadableStream 方式
 * 逐块解析后端返回的 Server-Sent Events 数据。
 */

// 后端 API 基础地址（开发环境）
// TODO: 生产环境应通过 import.meta.env.VITE_API_BASE_URL 注入
const API_BASE_URL = 'http://localhost:8000/api/v1'

/**
 * 向后端创建一个新的会话，获取 session_id
 * @returns {Promise<string>} 会话唯一标识
 */
export const createSession = async () => {
  const response = await fetch(`${API_BASE_URL}/chat/session`, {
    method: 'POST',
  })
  if (!response.ok) {
    throw new Error(`创建会话失败，状态码: ${response.status}`)
  }
  const data = await response.json()
  return data.session_id
}

/**
 * 向后端发送对话请求并处理 SSE 流式响应
 *
 * @param {string} sessionId - 会话 ID
 * @param {string} prompt - 用户输入的提示词
 * @param {function} onChunk - 每收到一个文本块时的回调函数
 */
export const fetchAgentStream = async (sessionId, prompt, onChunk) => {
  const response = await fetch(`${API_BASE_URL}/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId,
      prompt: prompt,
      model: 'glm-4.7-flash',
    }),
  })

  // 后端返回非 200 状态码时，抛出异常
  if (!response.ok) {
    throw new Error(`请求失败，HTTP 状态码: ${response.status}`)
  }

  // 通过 ReadableStream Reader 逐块读取 SSE 数据
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let done = false

  while (!done) {
    const { value, done: doneReading } = await reader.read()
    done = doneReading
    if (value) {
      const chunkStr = decoder.decode(value, { stream: true })

      // 一次 chunk 可能包含多行 SSE 数据，需逐行解析
      const lines = chunkStr.split('\n')
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const dataStr = line.slice(6).trim()

          // SSE 流结束标志
          if (dataStr === '[DONE]') return

          if (!dataStr) continue

          try {
            const dataObj = JSON.parse(dataStr)
            if (dataObj.content) {
              onChunk(dataObj.content)
            } else if (dataObj.error) {
              // 将后端错误信息通过 onChunk 传递给 UI 展示
              onChunk(`\n[系统错误: ${dataObj.error}]`)
            }
          } catch {
            // 跨 chunk 边界的不完整 JSON 可安全忽略，后续 chunk 会补全
          }
        }
      }
    }
  }
}
