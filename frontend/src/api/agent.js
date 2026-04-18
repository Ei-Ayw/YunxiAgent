/**
 * 模块: agent.js
 *
 * 功能描述: 前端与后端 Agent 服务的通信封装。
 * 已增加用户管理、头像上传及【核心技能/MCP】支持。
 */

const API_BASE_URL = 'http://localhost:8000/api/v1'

/* --- 用户管理 --- */

export const listUsers = async () => {
  const response = await fetch(`${API_BASE_URL}/user/list`)
  return await response.json()
}

export const createUser = async (username) => {
  const formData = new FormData()
  formData.append('username', username)
  const response = await fetch(`${API_BASE_URL}/user/create`, {
    method: 'POST',
    body: formData
  })
  return await response.json()
}

export const uploadAvatar = async (userId, file) => {
  const formData = new FormData()
  formData.append('file', file)
  const response = await fetch(`${API_BASE_URL}/user/${userId}/avatar`, {
    method: 'POST',
    body: formData
  })
  return await response.json()
}

export const updateUserProfile = async (userId, data) => {
  const response = await fetch(`${API_BASE_URL}/user/${userId}/profile`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data)
  })
  return await response.json()
}

export const getUserProfile = async (userId) => {
  const response = await fetch(`${API_BASE_URL}/user/${userId}/profile`)
  return await response.json()
}

/* --- 技能与 MCP 管理 --- */

export const fetchSkillList = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/list`)
  return await response.json()
}

export const reloadSkills = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/reload`, { method: 'POST' })
  return await response.json()
}

export const fetchMcpStatus = async () => {
  const response = await fetch(`${API_BASE_URL}/skill/mcp/status`)
  return await response.json()
}

/* --- 会话管理 --- */

export const listSessions = async (userId = 'guest_user') => {
  const response = await fetch(`${API_BASE_URL}/chat/sessions?user_id=${userId}`)
  if (!response.ok) throw new Error('加载会话列表失败')
  return await response.json()
}

export const getSessionMessages = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}/messages`)
  if (!response.ok) throw new Error('加载消息历史失败')
  return await response.json()
}

export const createSession = async (userId = 'guest_user') => {
  const response = await fetch(`${API_BASE_URL}/chat/session?user_id=${userId}`, {
    method: 'POST',
  })
  if (!response.ok) throw new Error('创建会话失败')
  const data = await response.json()
  return data.session_id
}

export const deleteSession = async (sessionId) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}`, {
    method: 'DELETE',
  })
  if (!response.ok) throw new Error('删除会话失败')
  return await response.json()
}

/* --- 流式对话 --- */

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
