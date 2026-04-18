/**
 * 模块: agent.js
 *
 * 功能描述: 前端与后端 Agent 服务的 SSE 流式通信封装。
 * 处理文本内容、系统报错以及工具执行状态帧。
 */

const API_BASE_URL = 'http://localhost:8000/api/v1'

/**
 * 向后端创建一个新的会话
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
 * 处理 SSE 流式响应
 * @param {string} sessionId
 * @param {string} prompt
 * @param {function} onEvent - 处理不同类型事件的回调: (type, data) => {}
 */
export const fetchAgentStream = async (sessionId, prompt, onEvent) => {
  const response = await fetch(`${API_BASE_URL}/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId,
      prompt: prompt,
      model: 'glm-4.7-flash',
    }),
  })

  if (!response.ok) {
    throw new Error(`请求失败，HTTP 状态码: ${response.status}`)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let done = false

  while (!done) {
    const { value, done: doneReading } = await reader.read()
    done = doneReading
    if (value) {
      const chunkStr = decoder.decode(value, { stream: true })
      const lines = chunkStr.split('\n')
      
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const dataStr = line.slice(6).trim()
          if (dataStr === '[DONE]') return
          if (!dataStr) continue

          try {
            const dataObj = JSON.parse(dataStr)
            
            // 情况 1: 普通文本块
            if (dataObj.content) {
              onEvent('text', dataObj.content)
            } 
            // 情况 2: 工具执行状态提示
            else if (dataObj.status) {
              onEvent('status', dataObj.status)
            }
            // 情况 3: 异常报错
            else if (dataObj.error) {
              onEvent('error', dataObj.error)
            }
          } catch (e) {
            // 忽略不完整的 JSON 碎片
          }
        }
      }
    }
  }
}
