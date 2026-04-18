/**
 * 模块: chatStore.js (Pinia Store)
 *
 * 功能描述: 对话状态管理中心。
 * 管理会话生命周期（创建、切换）、消息列表维护、加载状态，
 * 并对接 agent.js 的 SSE 流式通信，实现打字机效果的响应式更新。
 */
import { defineStore } from 'pinia'
import { createSession, fetchAgentStream } from '../api/agent.js'

export const useChatStore = defineStore('chat', {
  state: () => ({
    /** 所有会话的消息映射: { sessionId: [{ role, content }] } */
    sessions: {},
    /** 当前激活的会话 ID（由后端分配） */
    currentSessionId: null,
    /** 是否正在等待模型响应 */
    isLoading: false,
    /** 会话是否已初始化完成 */
    isInitialized: false,
    /** 最近一次错误信息 */
    errorMessage: '',
  }),

  getters: {
    /** 获取当前会话的消息列表 */
    currentMessages: (state) => {
      if (!state.currentSessionId) return []
      return state.sessions[state.currentSessionId] || []
    },
  },

  actions: {
    /**
     * 初始化会话：向后端请求分配一个新的 session_id，
     * 并在本地创建对应的空消息列表。
     */
    async initSession() {
      if (this.isInitialized && this.currentSessionId) return

      try {
        const sessionId = await createSession()
        this.currentSessionId = sessionId
        this.sessions[sessionId] = []
        this.isInitialized = true
      } catch (error) {
        this.errorMessage = `会话初始化失败: ${error.message}`
        console.error(this.errorMessage)
      }
    },

    /**
     * 发送用户消息，并处理流式响应。
     *
     * 流程:
     * 1. 确保会话已初始化
     * 2. 将用户消息追加到列表
     * 3. 创建空的助手消息占位符
     * 4. 调用 SSE 接口，逐块填充助手消息（实现打字机效果）
     *
     * @param {string} prompt - 用户输入的文本
     */
    async sendMessage(prompt) {
      // 确保会话已初始化
      if (!this.isInitialized) {
        await this.initSession()
      }
      if (!this.currentSessionId) return

      if (!prompt.trim() || this.isLoading) return

      const sessionId = this.currentSessionId

      // 追加用户消息
      this.sessions[sessionId].push({ role: 'user', content: prompt })

      this.isLoading = true
      this.errorMessage = ''

      // 创建空白的助手回复占位（打字机效果起始点）
      this.sessions[sessionId].push({ role: 'assistant', content: '' })
      const assistantIndex = this.sessions[sessionId].length - 1

      try {
        await fetchAgentStream(
          sessionId,
          prompt,
          (chunk) => {
            // 利用 Pinia 的响应式系统，逐块拼接内容以驱动视图实时更新
            this.sessions[sessionId][assistantIndex].content += chunk
          }
        )
      } catch (error) {
        this.sessions[sessionId][assistantIndex].content +=
          `\n[系统错误: ${error.message}]`
        this.errorMessage = error.message
      } finally {
        this.isLoading = false
      }
    },

    /**
     * 创建全新会话（清空当前状态，重新向后端申请 session_id）
     */
    async newSession() {
      this.isInitialized = false
      this.currentSessionId = null
      await this.initSession()
    },
  },
})
