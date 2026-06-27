/**
 * 模块: chatStore.js
 *
 * 功能描述: 适配多会话持久化的状态管理。
 * 支持会话列表加载、历史消息恢复。
 */
import { defineStore } from 'pinia'
import { ElMessage } from 'element-plus'
import {
  createSession,
  fetchAgentStream,
  listSessions,
  getSessionMessages,
  deleteSession,
  submitFeedback,
  getSessionFeedback,
} from '../api/agent.js'
import { useUserStore, STORAGE_KEYS } from './userStore.js'

const truncateText = (text, max = 180) => {
  const s = String(text || '').replace(/\s+/g, ' ').trim()
  if (!s) return ''
  return s.length > max ? `${s.slice(0, max)}…` : s
}

const formatMs = (ms) => {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) return '-'
  const n = Number(ms)
  if (n < 1000) return `${Math.round(n)}ms`
  return `${(n / 1000).toFixed(1)}s`
}

const STAGE_ORDER = ['reasoning_start', 'tool_call', 'understanding_start', 'understanding_done', 'insight_start', 'insight_done', 'tool_result', 'time_cost', 'reasoning_end']
const TRACE_UI_STORAGE_KEY = STORAGE_KEYS.traceExpanded
const SESSION_ID_STORAGE_KEY = STORAGE_KEYS.currentSessionId

let messageKeySeed = 0
const nextMessageKey = () => `msg_${Date.now()}_${messageKeySeed++}`
const withUiKey = (msg) => {
  if (!msg || typeof msg !== 'object') return msg
  if (msg._uiKey) return msg
  return { ...msg, _uiKey: nextMessageKey() }
}

// P0-9: 客户端消息 ID 生成 —— 使用 crypto.randomUUID() 避免并发冲突
const generateClientId = () => {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return `c_${crypto.randomUUID()}`
    }
  } catch (_) {}
  return `c_${Date.now()}_${messageKeySeed++}_${Math.random().toString(36).slice(2, 10)}`
}

const loadTraceExpandedState = () => {
  try {
    const raw = localStorage.getItem(TRACE_UI_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch (_) {
    return {}
  }
}

const persistTraceExpandedState = (state) => {
  try {
    localStorage.setItem(TRACE_UI_STORAGE_KEY, JSON.stringify(state || {}))
  } catch (_) {}
}

// 持久化当前会话 ID,刷新后恢复上次查看的会话
const persistCurrentSessionId = (sessionId) => {
  try {
    if (sessionId) localStorage.setItem(SESSION_ID_STORAGE_KEY, sessionId)
    else localStorage.removeItem(SESSION_ID_STORAGE_KEY)
  } catch (_) {}
}

const restoreCurrentSessionId = () => {
  try {
    return localStorage.getItem(SESSION_ID_STORAGE_KEY) || null
  } catch (_) {
    return null
  }
}

const sortTraceEventsByStage = (events) => {
  const score = (stage) => {
    const idx = STAGE_ORDER.indexOf(stage)
    return idx === -1 ? STAGE_ORDER.length : idx
  }
  return [...events].sort((a, b) => score(a.stage) - score(b.stage))
}

const sanitizeTraceContent = (stage, content, title = '') => {
  const raw = String(content || '').trim()
  if (!raw) return ''

  if (stage === 'tool_call') {
    if (title && title.includes('第 ') && title.includes('轮推理')) {
      if (raw.startsWith('执行工具:')) return raw
      return `执行工具: ${truncateText(raw, 60)}`
    }
    return `执行工具: ${title || 'tool'}`
  }

  if (raw.startsWith('{') && raw.endsWith('}')) {
    try {
      const obj = JSON.parse(raw)
      if (stage === 'time_cost') return raw
      if ('query' in obj) return '执行搜索工具'
      return '执行工具调用'
    } catch (_) {
      return '执行工具调用'
    }
  }

  return raw
}

const normalizeTrace = (data) => {
  const round = Number(data?.round || 0)
  const stage = data?.stage || data?.type || ''
  // 隐藏技术化标题，用户不需要知道"第几轮推理"
  const title = '处理中...'
  const content = sanitizeTraceContent(stage, data?.content, title)
  const status = data?.status || ''
  return { round, stage, title, content, status }
}

const summarizeTraceContent = (stage, content) => {
  if (stage === 'reasoning_start') return '开始推理'
  if (stage === 'tool_call') return truncateText(content || '执行工具', 90)
  if (stage === 'reasoning_end') return '本轮结束'

  if (stage === 'tool_result') {
    const text = String(content || '').trim()
    if (!text) return '工具调用无有效结果'
    return '工具执行完成'
  }

  if (!content) return ''

  if (stage === 'time_cost') {
    try {
      const m = JSON.parse(content)
      const llm = formatMs(m.llm_latency_ms)
      const tool = m.tools_latency_ms !== undefined ? formatMs(m.tools_latency_ms) : '未调用'
      const total = m.tools_latency_ms !== undefined
        ? formatMs((Number(m.llm_latency_ms) || 0) + (Number(m.tools_latency_ms) || 0))
        : llm
      return `LLM ${llm} • 工具 ${tool} • 总计 ${total}`
    } catch (_) {}
  }

  return truncateText(content, 120)
}

const parseTracePayload = (msg) => {
  if (msg.role !== 'trace') return null
  const content = String(msg.content || '').trim()
  if (!content) return null
  try {
    const p = JSON.parse(content)
    const round = Number(p?.round || msg.tool_call_id || 0)
    const stage = String(p?.stage || msg.name || '').trim()
    const text = String(p?.content || '').trim()
    const status = String(p?.status || '').trim()
    if (!round || !stage) return null
    if (!text && stage !== 'reasoning_end' && stage !== 'reasoning_start') return null
    return {
      round,
      stage,
      title: '处理中...',
      content: text,
      status,
      _createdAt: msg.created_at || msg.timestamp || null,
    }
  } catch (_) {
    return null
  }
}

const rebuildHistoryMessages = (rawMessages = []) => {
  const output = []

  // 后端已按 messages.id ASC 返回；前端不再二次按时间戳重排，避免同秒/格式差异导致顺序错乱。
  for (const msg of rawMessages) {
    if (msg.role === 'trace_round') continue
    if (msg.role === 'trace') {
      const parsed = parseTracePayload(msg)
      if (parsed) upsertTraceRound(output, parsed)
      continue
    }
    if (msg.role === 'tool') continue
    output.push(withUiKey(msg))
  }
  return output
}

const getLatestTraceRound = (messages = []) => {
  let maxRound = 0
  for (const m of messages) {
    if (m.role === 'trace_round') {
      const r = Number(m.round || 0)
      if (r > maxRound) maxRound = r
    }
  }
  return maxRound
}

const upsertTraceRound = (messages, traceData) => {
  const t = normalizeTrace(traceData)
  if (!t.round) t.round = getLatestTraceRound(messages)
  if (!t.round || !t.stage) return

  const existingIdx = messages.findIndex(
    m => m.role === 'trace_round' && Number(m.round) === t.round
  )

  const stageSummary = summarizeTraceContent(t.stage, t.content)
  const eventObj = {
    stage: t.stage,
    content: t.content,
    summary: stageSummary,
  }

  if (existingIdx === -1) {
    const traceRow = {
      role: 'trace_round',
      round: t.round,
      status: t.status || 'running',
      title: t.title,
      summary: '',
      events: [eventObj],
    }

    // 确保 trace_round 始终插入到 assistant 消息的上方，位置稳定
    const lastAssistantIdx = messages.findLastIndex(m => m.role === 'assistant')
    if (lastAssistantIdx !== -1) {
      messages.splice(lastAssistantIdx, 0, withUiKey(traceRow))
    } else {
      messages.push(withUiKey(traceRow))
    }
    return
  }

  // Replace the row in-place to maintain reactivity
  const row = messages[existingIdx]
  const updatedRow = { ...row }
  updatedRow.status = t.status || row.status
  updatedRow.title = t.title || row.title
  const newEvents = [...row.events]
  const eIdx = newEvents.findIndex(s => s.stage === t.stage)
  if (eIdx === -1) newEvents.push(eventObj)
  else newEvents[eIdx] = eventObj

  updatedRow.events = sortTraceEventsByStage(newEvents)
  const timeCost = updatedRow.events.find(s => s.stage === 'time_cost')
  const toolCall = updatedRow.events.find(s => s.stage === 'tool_call')
  updatedRow.summary = `${toolCall?.summary || '无工具调用'}${timeCost?.summary ? ` | ${timeCost.summary}` : ''}`

  messages[existingIdx] = updatedRow
}

export const useChatStore = defineStore('chat', {
  state: () => ({
    /** 消息历史: { sessionId: [messages] } */
    sessions: {},
    /** 会话列表元数据 */
    sessionList: [],
    currentSessionId: null,
    isLoading: false,
    isInitialized: false,
    errorMessage: '',
    executionStatus: '',
    /** 性能指标: { llm_latency_ms, first_token_ms, tools_latency_ms, turn } */
    lastMetrics: null,
    traceExpandedBySession: loadTraceExpandedState(),
    /** 当前会话最近一轮的 langfuse trace_id(由 SSE 回传) */
    currentTraceId: '',
    /** 当前会话最近一轮的反馈: 'up' | 'down' | null */
    currentRating: null,
    /** 已加载过会话列表的用户 id(防重复初始化) */
    loadedForUser: '',
    /** P0-E: 当前正在进行的流式请求的 AbortController */
    currentAbortController: null,
  }),

  getters: {
    currentMessages: (state) => {
      if (!state.currentSessionId) return []
      const messages = state.sessions[state.currentSessionId] || []
      const expanded = state.traceExpandedBySession[state.currentSessionId] || {}
      return messages.map((m) => {
        if (m.role !== 'trace_round') return m
        const key = String(m.round)
        return { ...m, collapsed: expanded[key] !== true }
      })
    },
  },

  actions: {
    /**
     * 统一写入错误信息(同时弹 ElMessage)。
     * 组件或其他 action 改用此方法,避免直接 mutation state.errorMessage。
     */
    setError(message) {
      const text = String(message || '').trim()
      this.errorMessage = text
      if (text) {
        try { ElMessage.error(text) } catch (_) {}
      }
    },

    /**
     * 加载指定用户的所有历史会话列表
     */
    async loadSessionList(userId) {
      const uStore = useUserStore()
      const targetId = userId || uStore.currentUser?.id || 'guest_user'
      // P0-7 修复: 防重入判定修正 —— 空列表也会被强制刷新(避免 >= 0 永真)
      // 仅当已为该用户加载过且列表非空时才跳过
      if (this.loadedForUser === targetId && this.sessionList.length > 0) return true
      try {
        const list = await listSessions()
        this.sessionList = list
        this.loadedForUser = targetId
        // 优先恢复上次选中的会话(从 localStorage),否则取列表第一个
        if (list.length > 0 && !this.currentSessionId) {
          const savedId = restoreCurrentSessionId()
          const target = savedId && list.find(s => s.id === savedId)
          await this.switchSession(target ? target.id : list[0].id)
        } else if (list.length === 0) {
          this.currentSessionId = null
          // P0-修复: 使用 immutable update 清空 sessions
          this.sessions = {}
        }
      } catch (error) {
        this.setError('加载会话列表失败')
        return false
      }
      return true
    },

    /**
     * 强制刷新会话列表(用于切用户/手动刷新)
     */
    async refreshSessionList() {
      this.loadedForUser = ''
      await this.loadSessionList()
    },

    /**
     * 切换/进入指定会话
     */
    async switchSession(sessionId) {
      // P0-13: 仅在切换到不同会话时重置上一轮的 trace / 反馈状态,避免跨会话串号
      if (this.currentSessionId !== sessionId) {
        this.currentTraceId = ''
        this.currentRating = null
      }
      this.currentSessionId = sessionId
      persistCurrentSessionId(sessionId)
      try {
        const messages = await getSessionMessages(sessionId)
        this.sessions = { ...this.sessions, [sessionId]: rebuildHistoryMessages(messages) }
        // P0-C: 拉取历史 feedback 并合并到消息的 rating 字段(后端端点不存在时静默)
        await this.loadSessionFeedback(sessionId)
      } catch (error) {
        console.error('[chatStore] switchSession: FAILED to load messages for', sessionId, error)
        this.setError('加载历史消息失败')
      }
    },

    /**
     * P0-C: 加载会话历史 feedback,合并到 messages[].rating
     * 后端端点若不存在(404),静默忽略以保持兼容
     */
    async loadSessionFeedback(sessionId) {
      if (!sessionId) return
      try {
        const list = await getSessionFeedback(sessionId)
        if (!Array.isArray(list) || list.length === 0) return
        const map = {}
        for (const f of list) {
          if (!f || !f.message_id) continue
          map[String(f.message_id)] = f
        }
        const arr = this.sessions[sessionId]
        if (!Array.isArray(arr)) return
        const newArr = arr.map(m => {
          const fb = map[String(m.id)]
          if (fb) return { ...m, rating: fb.rating }
          return m
        })
        // P0-修复: 使用 immutable update 更新 sessions
        this.sessions = { ...this.sessions, [sessionId]: newArr }
      } catch (_) {
        // 后端端点不存在或网络失败时静默
      }
    },

    /**
     * 初始化会话（优先加载列表）
     */
    async initSession() {
      if (this.isInitialized) return
      const uStore = useUserStore()
      const ok = await this.loadSessionList()
      // P0-修复: 即便 list 失败也要尝试 newSession,保证 currentSessionId 不为 null。
      // 旧逻辑 sessionList.length === 0 才新建 — 401 时仍是 [] 但不新建,导致
      // sendMessage 拿不到 currentSessionId 或 sessions[id] 是 undefined。
      if (!ok || this.sessionList.length === 0) {
        await this.newSession()
      }
      this.isInitialized = true
    },

    async sendMessage(prompt) {
      const trimmedPrompt = String(prompt || '').trim()
      if (!trimmedPrompt) {
        this.setError('消息内容不能为空')
        return
      }
      if (!this.currentSessionId) await this.initSession()
      // P0-修复: initSession 后必须重新取 sessionId,极端情况下 newSession fallback 后可能仍无有效 ID
      if (!this.currentSessionId) {
        this.setError('无法创建或获取会话,请刷新页面重试')
        return
      }
      const sessionId = this.currentSessionId
      const uStore = useUserStore()

      // P0-修复: 兜底防御 sessions[sessionId] 为 undefined。
      // 上游 newSession 已经 fallback,但极端 race 下 (例如用户立刻连点)
      // 仍可能出现。空数组 push 是 no-op,不影响后续。
      if (!this.sessions[sessionId]) {
        this.sessions = { ...this.sessions, [sessionId]: [] }
      }

      // P0-F5: AbortController 必须在任何 state mutation 之前创建,
      // 否则快速双击 send 会导致第一则消息的 stream 还没装上 controller 就被 abort。
      if (this.currentAbortController) {
        try { this.currentAbortController.abort() } catch (_) {}
      }
      const controller = new AbortController()
      this.currentAbortController = controller

      // P0-9: 用 crypto.randomUUID() 生成的 client_id 作为占位 id,避免并发冲突
      const tempId = generateClientId()
      this.sessions = {
        ...this.sessions,
        [sessionId]: [...this.sessions[sessionId], withUiKey({
          id: tempId,
          client_id: tempId,
          role: 'user',
          content: trimmedPrompt,
        })]
      }
      this.isLoading = true
      this.executionStatus = ''
      this.currentTraceId = ''
      this.currentRating = null

      let assistantClientId = null
      const findAssistantIndex = (messages = this.sessions[sessionId] || []) => {
        if (!assistantClientId) return -1
        return messages.findIndex((msg) => msg?.client_id === assistantClientId || msg?.id === assistantClientId)
      }
      const ensureAssistantPlaceholder = () => {
        const existingIndex = findAssistantIndex()
        if (existingIndex !== -1) return existingIndex
        if (!assistantClientId) {
          // P0-9: 占位 id 也用 UUID
          assistantClientId = generateClientId()
        }
        const newSessions = [...this.sessions[sessionId]]
        newSessions.push(withUiKey({
          id: assistantClientId,
          client_id: assistantClientId,
          role: 'assistant',
          content: '',
        }))
        this.sessions = { ...this.sessions, [sessionId]: newSessions }
        return newSessions.length - 1
      }

      // P0-F5: AbortController 已在函数顶部创建,直接复用
      try {
        await fetchAgentStream(sessionId, trimmedPrompt, (type, data) => {
          if (type === 'text') {
            const assistantIndex = ensureAssistantPlaceholder()
            this.executionStatus = ''
            const newSessions = [...this.sessions[sessionId]]
            newSessions[assistantIndex] = {
              ...newSessions[assistantIndex],
              content: (newSessions[assistantIndex].content || '') + data
            }
            this.sessions = { ...this.sessions, [sessionId]: newSessions }
          }
          else if (type === 'status') {
            // status 仅更新执行态，不提前创建 assistant 占位，避免把后续 trace 挤到后面
            this.executionStatus = data
          }
          else if (type === 'tool_result') {
            ensureAssistantPlaceholder()
            const newSessions = [...this.sessions[sessionId]]
            upsertTraceRound(newSessions, {
              round: Number(data.round || 0),
              stage: data.stage || 'tool_result',
              status: data.status || 'success',
              title: '处理中...',
              content: `${data.name || 'tool'}: ${String(data.content || '').trim()}`,
            })
            this.sessions = { ...this.sessions, [sessionId]: newSessions }
          }
          else if (type === 'trace') {
            ensureAssistantPlaceholder()
            const newSessions = [...this.sessions[sessionId]]
            upsertTraceRound(newSessions, data)
            this.sessions = { ...this.sessions, [sessionId]: newSessions }
          }
          else if (type === 'metrics') {
            this.lastMetrics = data
          }
          else if (type === 'langfuse') {
            // P0-H: 收到 langfuse 事件时确保 assistant 占位存在(保证后续 text 可直接 append)
            const assistantIndex = ensureAssistantPlaceholder()
            // 把本轮 trace_id 写回 assistant message,反馈时使用
            this.currentTraceId = data.trace_id || ''
            if (assistantIndex !== -1) {
              const newSessions = [...this.sessions[sessionId]]
              newSessions[assistantIndex] = {
                ...newSessions[assistantIndex],
                trace_id: data.trace_id
              }
              this.sessions = { ...this.sessions, [sessionId]: newSessions }
            }
          }
          else if (type === 'error') {
            this.setError(data)
          }
        }, controller.signal)
      } catch (error) {
        // 用户主动中止时 AbortError 不当作业务错误
        if (error?.name !== 'AbortError') {
          this.setError(error.message)
        }
      } finally {
        this.isLoading = false
        this.executionStatus = ''
        if (this.currentAbortController === controller) {
          this.currentAbortController = null
        }

        const assistantIndex = findAssistantIndex(this.sessions[sessionId] || [])
        if (assistantIndex !== -1) {
          const assistantMsg = this.sessions[sessionId][assistantIndex]
          if (assistantMsg && !assistantMsg.content?.trim()) {
            const newSessions = [...this.sessions[sessionId]]
            newSessions.splice(assistantIndex, 1)
            // P0-修复: 确保 splice 后重新赋值 sessions，保持响应式
            this.sessions = { ...this.sessions, [sessionId]: newSessions }
          }
        }

        // 刷新列表（更新 updated_at 字样）
        await this.refreshSessionList()
      }
    },

    /**
     * P0-E: 主动停止当前流式请求(由 UI 触发)
     */
    stop() {
      if (this.currentAbortController) {
        try { this.currentAbortController.abort() } catch (_) {}
        this.currentAbortController = null
      }
      this.isLoading = false
      this.executionStatus = ''
    },

    /**
     * P0-8: 清空当前会话的所有消息(切用户时调用)
     */
    clearMessages() {
      this.sessions = {}
      this.currentSessionId = null
      persistCurrentSessionId(null)
      this.currentTraceId = ''
      this.currentRating = null
      this.executionStatus = ''
      this.isLoading = false
      this.isInitialized = false
      this.traceExpandedBySession = {}
      persistTraceExpandedState({})
    },

    async rateLastReply(rating, opts = {}) {
      // rating: 'up' | 'down'
      const sessionId = this.currentSessionId
      if (!sessionId) return
      const traceId = opts.traceId || this.currentTraceId
      if (!traceId) {
        this.setError('本次对话没有 langfuse trace_id,无法上报反馈(可能 langfuse 未启用)')
        return
      }
      try {
        const res = await submitFeedback(sessionId, {
          rating,
          trace_id: traceId,
          message_id: opts.messageId || null,
          comment: opts.comment || null,
        })
        this.currentRating = rating
        if (res && res.score_uploaded === false) {
          this.setError('反馈已记录,但 Langfuse 端未上报(可能未启用)')
        }
      } catch (error) {
        this.setError(`反馈失败: ${error.message}`)
      }
    },

    async newSession() {
      // P0-13: 开头先重置上一轮的 trace / 反馈态,避免把旧 session 的状态带到新会话
      this.currentTraceId = ''
      this.currentRating = null
      const uStore = useUserStore()
      try {
        const sessionId = await createSession()
        this.currentSessionId = sessionId
        persistCurrentSessionId(sessionId)
        this.sessions = { ...this.sessions, [sessionId]: [] }
        await this.refreshSessionList()
      } catch (error) {
        // P0-修复: 后端失败(401 / 离线)时也保证 currentSessionId 不为 null。
        // 用客户端 UUID 作为离线会话占位,后续流式消息能正常 push,UI 不会崩。
        // 真实场景里后端恢复后用户刷新一次即可对齐。
        const fallbackId = `offline-${generateClientId()}`
        this.currentSessionId = fallbackId
        persistCurrentSessionId(fallbackId)
        this.sessions = { ...this.sessions, [fallbackId]: [] }
        this.setError('创建新会话失败,已使用离线占位会话')
      }
    },

    setTraceExpanded(sessionId, round, expanded) {
      if (!sessionId || !round) return
      const next = {
        ...this.traceExpandedBySession,
        [sessionId]: {
          ...(this.traceExpandedBySession[sessionId] || {}),
          [String(round)]: Boolean(expanded),
        },
      }
      this.traceExpandedBySession = next
      persistTraceExpandedState(next)
    },

    async removeSession(sessionId) {
      const uStore = useUserStore()
      try {
        await deleteSession(sessionId)
      } catch (error) {
        this.setError('删除失败')
        return
      }
      // 后端删除成功后,再清理本地状态
      if (this.currentSessionId === sessionId) {
        this.currentSessionId = null
      }
      // 清理会话缓存
      if (this.sessions[sessionId]) {
        const { [sessionId]: _, ...rest } = this.sessions
        this.sessions = rest
      }
      if (this.traceExpandedBySession[sessionId]) {
        const { [sessionId]: _, ...rest } = this.traceExpandedBySession
        this.traceExpandedBySession = rest
        persistTraceExpandedState(rest)
      }
      await this.refreshSessionList()
    }
  },
})
