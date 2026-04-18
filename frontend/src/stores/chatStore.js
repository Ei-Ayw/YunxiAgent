/**
 * 模块: chatStore.js
 *
 * 功能描述: 适配多会话持久化的状态管理。
 * 支持会话列表加载、历史消息恢复。
 */
import { defineStore } from 'pinia'
import { 
  createSession, 
  fetchAgentStream, 
  listSessions, 
  getSessionMessages,
  deleteSession
} from '../api/agent.js'
import { useUserStore } from './userStore.js'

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
  }),

  getters: {
    currentMessages: (state) => {
      if (!state.currentSessionId) return []
      return state.sessions[state.currentSessionId] || []
    },
  },

  actions: {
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
        this.errorMessage = '加载会话列表失败'
      }
    },

    /**
     * 切换/进入指定会话
     */
    async switchSession(sessionId) {
      this.currentSessionId = sessionId
      if (!this.sessions[sessionId]) {
        try {
          const messages = await getSessionMessages(sessionId)
          this.sessions[sessionId] = messages
        } catch (error) {
          this.errorMessage = '加载历史消息失败'
        }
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
      
      this.sessions[sessionId].push({ role: 'user', content: prompt })
      this.isLoading = true
      this.executionStatus = ''

      // 创建助手占位
      this.sessions[sessionId].push({ role: 'assistant', content: '' })
      const assistantIndex = this.sessions[sessionId].length - 1

      try {
        await fetchAgentStream(sessionId, prompt, (type, data) => {
          if (type === 'text') {
            this.executionStatus = ''
            this.sessions[sessionId][assistantIndex].content += data
          } 
          else if (type === 'status') {
            this.executionStatus = data
          } 
          else if (type === 'metrics') {
            this.lastMetrics = data
          }
          else if (type === 'error') {
            this.errorMessage = data
          }
        })
      } catch (error) {
        this.errorMessage = error.message
      } finally {
        this.isLoading = false
        this.executionStatus = ''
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
        this.errorMessage = '创建新会话失败'
      }
    },

    async removeSession(sessionId) {
      try {
        await deleteSession(sessionId)
        if (this.currentSessionId === sessionId) {
          this.currentSessionId = null
        }
        await this.loadSessionList()
      } catch (error) {
        this.errorMessage = '删除失败'
      }
    }
  },
})
