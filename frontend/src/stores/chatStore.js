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
  deleteSession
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

const STAGE_ORDER = ['reasoning_start', 'tool_call', 'tool_result', 'time_cost', 'reasoning_end']
const TRACE_UI_STORAGE_KEY = STORAGE_KEYS.traceExpanded

let messageKeySeed = 0
const nextMessageKey = () => `msg_${Date.now()}_${messageKeySeed++}`
const withUiKey = (msg) => {
  if (!msg || typeof msg !== 'object') return msg
  if (msg._uiKey) return msg
  return { ...msg, _uiKey: nextMessageKey() }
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
  const title = data?.title || (round ? `第 ${round} 轮推理` : '推理过程')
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
      title: p?.title || `第 ${round} 轮推理`,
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

    messages.push(withUiKey(traceRow))
    return
  }

  const row = messages[existingIdx]
  row.status = t.status || row.status
  row.title = t.title || row.title
  const eIdx = row.events.findIndex(s => s.stage === t.stage)
  if (eIdx === -1) row.events.push(eventObj)
  else row.events[eIdx] = eventObj

  row.events = sortTraceEventsByStage(row.events)
  const timeCost = row.events.find(s => s.stage === 'time_cost')
  const toolCall = row.events.find(s => s.stage === 'tool_call')
  row.summary = `${toolCall?.summary || '无工具调用'}${timeCost?.summary ? ` | ${timeCost.summary}` : ''}`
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
      try {
        const list = await listSessions(targetId)
        this.sessionList = list
        // 如果有会话且未选中，默认选中第一个
        if (list.length > 0 && !this.currentSessionId) {
          await this.switchSession(list[0].id)
        } else if (list.length === 0) {
          this.currentSessionId = null
          this.sessions = {}
        }
      } catch (error) {
        this.setError('加载会话列表失败')
      }
    },

    /**
     * 切换/进入指定会话
     */
    async switchSession(sessionId) {
      this.currentSessionId = sessionId
      try {
        const messages = await getSessionMessages(sessionId)
        this.sessions[sessionId] = rebuildHistoryMessages(messages)
      } catch (error) {
        this.setError('加载历史消息失败')
      }
    },

    /**
     * 初始化会话（优先加载列表）
     */
    async initSession() {
      if (this.isInitialized) return
      const uStore = useUserStore()
      await this.loadSessionList(uStore.currentUser?.id)
      // 如果没有任何会话，则新建一个
      if (this.sessionList.length === 0) {
        await this.newSession()
      }
      this.isInitialized = true
    },

    async sendMessage(prompt) {
      if (!this.currentSessionId) await this.initSession()
      const sessionId = this.currentSessionId
      const uStore = useUserStore()

      this.sessions[sessionId].push(withUiKey({ role: 'user', content: prompt }))
      this.isLoading = true
      this.executionStatus = ''

      let assistantIndex = -1
      const ensureAssistantPlaceholder = () => {
        if (assistantIndex === -1) {
          this.sessions[sessionId].push(withUiKey({ role: 'assistant', content: '' }))
          assistantIndex = this.sessions[sessionId].length - 1
        }
      }

      try {
        await fetchAgentStream(sessionId, prompt, (type, data) => {
          if (type === 'text') {
            ensureAssistantPlaceholder()
            this.executionStatus = ''
            this.sessions[sessionId][assistantIndex].content += data
          }
          else if (type === 'status') {
            // status 仅更新执行态，不提前创建 assistant 占位，避免把后续 trace 挤到后面
            this.executionStatus = data
          }
          else if (type === 'tool_result') {
            upsertTraceRound(this.sessions[sessionId], {
              round: Number(data.round || 0),
              stage: data.stage || 'tool_result',
              status: data.status || 'success',
              title: `第 ${Number(data.round || 0)} 轮推理`,
              content: `${data.name || 'tool'}: ${String(data.content || '').trim()}`,
            })
          }
          else if (type === 'trace') {
            upsertTraceRound(this.sessions[sessionId], data)
          }
          else if (type === 'metrics') {
            this.lastMetrics = data
          }
          else if (type === 'error') {
            this.setError(data)
          }
        })
      } catch (error) {
        this.setError(error.message)
      } finally {
        this.isLoading = false
        this.executionStatus = ''

        if (assistantIndex !== -1) {
          const assistantMsg = this.sessions[sessionId][assistantIndex]
          if (assistantMsg && !assistantMsg.content?.trim()) {
            this.sessions[sessionId].splice(assistantIndex, 1)
          }
        }

        // 刷新列表（更新 updated_at 字样）
        await this.loadSessionList(uStore.currentUser?.id)
      }
    },

    async newSession() {
      const uStore = useUserStore()
      try {
        const sessionId = await createSession(uStore.currentUser?.id)
        this.currentSessionId = sessionId
        this.sessions[sessionId] = []
        await this.loadSessionList(uStore.currentUser?.id)
      } catch (error) {
        this.setError('创建新会话失败')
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
        if (this.currentSessionId === sessionId) {
          this.currentSessionId = null
        }
        if (this.traceExpandedBySession[sessionId]) {
          const { [sessionId]: _, ...rest } = this.traceExpandedBySession
          this.traceExpandedBySession = rest
          persistTraceExpandedState(rest)
        }
        await this.loadSessionList(uStore.currentUser?.id)
      } catch (error) {
        this.setError('删除失败')
      }
    }
  },
})
