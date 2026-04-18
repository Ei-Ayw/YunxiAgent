/**
 * 模块: agent.js
 *
 * 功能描述: 前端与后端 Agent 服务的通信封装。
 * 已增加对多会话持久化数据的加载支持。
 */

const API_BASE_URL = 'http://localhost:8000/api/v1'

/**
 * 获取所有会话列表
 */
export const listSessions = async (userId = 'guest_user') => {
  const response = await fetch(`${API_BASE_URL}/chat/sessions?user_id=${userId}`)
  if (!response.ok) throw new Error('加载会话列表失败')
  return await response.json()
}

/**
 * 加载指定会话的所有消息历史
 */
export const getSessionMessages = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}/messages`)
  if (!response.ok) throw new Error('加载消息历史失败')
  return await response.json()
}

/**
 * 向后端创建一个新的会话
 */
export const createSession = async () => {
  const response = await fetch(`${API_BASE_URL}/chat/session`, {
    method: 'POST',
  })
  if (!response.ok) throw new Error('创建会话失败')
  const data = await response.json()
  return data.session_id
}

/**
 * 彻底删除某个会话
 */
export const deleteSession = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}`, {
    method: 'DELETE',
  })
  if (!response.ok) throw new Error('删除会话失败')
  return await response.json()
}

/**
 * 处理 SSE 流式响应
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

  if (!response.ok) throw new Error(`请求失败，HTTP 状态码: ${response.status}`)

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
            if (dataObj.content) onEvent('text', dataObj.content)
            else if (dataObj.status) onEvent('status', dataObj.status)
            else if (dataObj.error) onEvent('error', dataObj.error)
          } catch (e) {}
        }
      }
    }
  }
}
