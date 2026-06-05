/**
 * 模块: agent.js
 *
 * 功能描述: 前端与后端 Agent 服务的通信封装。
 * 已增加用户管理、头像上传及【核心技能/MCP】支持。
 */

const API_BASE_URL = 'http://localhost:8000/api/v1'
const API_ORIGIN = API_BASE_URL.replace('/api/v1', '')

// Langfuse SaaS 域名（jp region）。把 trace_id 拼成可访问的 URL。
const LANGFUSE_PUBLIC_HOST = 'https://jp.cloud.langfuse.com'
export const buildLangfuseTraceUrl = (traceId) => {
  if (!traceId) return ''
  return `${LANGFUSE_PUBLIC_HOST}/trace/${traceId}`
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
  const response = await fetch(`${API_BASE_URL}/user/list`)
  const data = await response.json()
  return Array.isArray(data) ? data.map(normalizeAvatarPath) : data
}

export const createUser = async (username) => {
  const formData = new FormData()
  formData.append('username', username)
  const response = await fetch(`${API_BASE_URL}/user/create`, {
    method: 'POST',
    body: formData
  })
  const data = await response.json()
  return normalizeAvatarPath(data)
}

export const uploadAvatar = async (userId, file) => {
  const formData = new FormData()
  formData.append('file', file)
  const response = await fetch(`${API_BASE_URL}/user/${userId}/avatar`, {
    method: 'POST',
    body: formData
  })
  const data = await response.json()
  if (data?.avatar_url?.startsWith('/')) {
    data.avatar_url = `${API_ORIGIN}${data.avatar_url}`
  }
  return data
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
  const data = await response.json()
  return normalizeAvatarPath(data)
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

/* --- 用户反馈(👍/👎) --- */

export const submitFeedback = async (sessionId, payload) => {
  const response = await fetch(`${API_BASE_URL}/chat/session/${sessionId}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    const text = await response.text()
    throw new Error(`反馈提交失败: ${response.status} ${text || ''}`)
  }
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
      model: 'glm-4-flash',
    }),
  })

  if (!response.ok) throw new Error(`请求失败，HTTP 状态码: ${response.status}`)

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let done = false
  let sseBuffer = ''

  let emittedUsefulEvent = false

  while (!done) {
    const { value, done: doneReading } = await reader.read()
    done = doneReading

    if (value) {
      sseBuffer += decoder.decode(value, { stream: true })
      const events = sseBuffer.split('\n\n')
      sseBuffer = events.pop() || ''

      for (const evt of events) {
        const lines = evt.split('\n')
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue

          const dataStr = line.slice(6).trim()
          if (!dataStr) continue
          if (dataStr === '[DONE]') return

          try {
            const dataObj = JSON.parse(dataStr)
            if (dataObj.trace) {
              emittedUsefulEvent = true
              onEvent('trace', dataObj.trace)
            }
            else if (dataObj.tool_result) {
              emittedUsefulEvent = true
              onEvent('tool_result', dataObj.tool_result)
            }
            else if (dataObj.reasoning === true && Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
              // 思维链不作为主回答渲染，避免打乱 Trace/Answer 顺序
            }
            else if (Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
              emittedUsefulEvent = true
              onEvent('text', dataObj.content)
            }
            else if (dataObj.status) {
              onEvent('status', dataObj.status)
            }
            else if (dataObj.metrics) {
              onEvent('metrics', dataObj.metrics)
            }
            else if (dataObj.langfuse && dataObj.langfuse.trace_id) {
              emittedUsefulEvent = true
              onEvent('langfuse', dataObj.langfuse)
            }
            else if (dataObj.error) {
              emittedUsefulEvent = true
              onEvent('error', dataObj.error)
            }
          } catch (e) {}
        }
      }
    }
  }

  if (sseBuffer.trim()) {
    const lines = sseBuffer.split('\n')
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const dataStr = line.slice(6).trim()
      if (!dataStr || dataStr === '[DONE]') continue
      try {
        const dataObj = JSON.parse(dataStr)
        if (dataObj.trace) {
          emittedUsefulEvent = true
          onEvent('trace', dataObj.trace)
        }
        else if (dataObj.tool_result) {
          emittedUsefulEvent = true
          onEvent('tool_result', dataObj.tool_result)
        }
        else if (dataObj.reasoning === true && Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
          // 思维链不作为主回答渲染，避免打乱 Trace/Answer 顺序
        }
        else if (Object.prototype.hasOwnProperty.call(dataObj, 'content')) {
          emittedUsefulEvent = true
          onEvent('text', dataObj.content)
        }
        else if (dataObj.status) {
          onEvent('status', dataObj.status)
        }
        else if (dataObj.metrics) {
          onEvent('metrics', dataObj.metrics)
        }
        else if (dataObj.langfuse && dataObj.langfuse.trace_id) {
          emittedUsefulEvent = true
          onEvent('langfuse', dataObj.langfuse)
        }
        else if (dataObj.error) {
          emittedUsefulEvent = true
          onEvent('error', dataObj.error)
        }
      } catch (e) {}
    }
  }

  if (!emittedUsefulEvent) {
    onEvent('error', '本次流式响应未返回可渲染内容，请查看后端日志。')
  }
}
