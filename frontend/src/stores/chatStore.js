/**
 * 模块: chatStore.js (Pinia Store)
 *
 * 功能描述: 对话状态管理中心。
 * 适配了 Phase 3 的工具调用逻辑，支持显示“正在执行工具...”的实时状态。
 */
import { defineStore } from 'pinia'
import { createSession, fetchAgentStream } from '../api/agent.js'

export const useChatStore = defineStore('chat', {
  state: () => ({
    sessions: {},
    currentSessionId: null,
    isLoading: false,
    isInitialized: false,
    errorMessage: '',
    /** 当前执行中的状态提示 (例如: "正在调用搜索工具...") */
    executionStatus: '',
  }),

  getters: {
    currentMessages: (state) => {
      if (!state.currentSessionId) return []
      return state.sessions[state.currentSessionId] || []
    },
  },

  actions: {
    async initSession() {
      if (this.isInitialized && this.currentSessionId) return
      try {
        const sessionId = await createSession()
        this.currentSessionId = sessionId
        this.sessions[sessionId] = []
        this.isInitialized = true
      } catch (error) {
        this.errorMessage = `会话初始化失败: ${error.message}`
      }
    },

    async sendMessage(prompt) {
      if (!this.isInitialized) await this.initSession()
      if (!this.currentSessionId || !prompt.trim() || this.isLoading) return

      const sessionId = this.currentSessionId
      this.sessions[sessionId].push({ role: 'user', content: prompt })
      this.isLoading = true
      this.errorMessage = ''
      this.executionStatus = '' // 重置状态

      // 创建助手消息占位
      this.sessions[sessionId].push({ role: 'assistant', content: '' })
      const assistantIndex = this.sessions[sessionId].length - 1

      try {
        await fetchAgentStream(sessionId, prompt, (type, data) => {
          if (type === 'text') {
            // 清除执行状态，因为开始输出正文了
            this.executionStatus = ''
            this.sessions[sessionId][assistantIndex].content += data
          } 
          else if (type === 'status') {
            // 更新当前执行状态（工具调用提示）
            this.executionStatus = data
          } 
          else if (type === 'error') {
            this.errorMessage = data
            this.sessions[sessionId][assistantIndex].content += `\n[系统错误: ${data}]`
          }
        })
      } catch (error) {
        this.errorMessage = error.message
      } finally {
        this.isLoading = false
        this.executionStatus = ''
      }
    },

    async newSession() {
      this.isInitialized = false
      this.currentSessionId = null
      await this.initSession()
    },
  },
})
