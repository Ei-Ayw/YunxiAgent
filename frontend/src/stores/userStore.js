/**
 * 模块: userStore.js
 *
 * 功能描述: 用户与配置状态管理。
 * 支持用户切换、头像更新、个人配置（API Key）管理。
 */
import { defineStore } from 'pinia'
import {
  listUsers, createUser, getUserProfile, updateUserProfile, uploadAvatar,
  registerUser, loginUser, getAuthToken, setAuthToken, clearAuthToken,
  STORAGE_KEYS as AGENT_STORAGE_KEYS,
} from '../api/agent.js'

/**
 * localStorage 键名集中管理。改动前请确认旧值无用户数据。
 * userId / accessToken 走 agent.js 集中管理,这里只放 UI 状态键。
 */
export const STORAGE_KEYS = {
  traceExpanded: 'yunxi_trace_expanded_v1',
  // 当前登录用户的 username + avatar_path 缓存,刷新后用于恢复会话。
  // 关键字段( token / userId) 走 agent.js 集中管理。
  currentUsername: 'yunxi.current_username',
  currentAvatar: 'yunxi.current_avatar',
}

export const useUserStore = defineStore('user', {
  state: () => ({
    currentUser: null,
    userList: [],
    isSettingsOpen: false,
    isLoading: false,
    /**
     * P0-3 适配: 当前用户输入的专属 API Key。
     * 后端 User 表暂无此列，仅保存在 Pinia 内存中（后续如需持久化可走 localStorage）。
     */
    apiKeyDraft: '',
  }),

  actions: {
    /**
     * 初始化: 从 localStorage 恢复会话(若 token 还在),否则保持未登录,等用户走 /login。
     * 取代旧版 ensureAuth 自动注册 — 现在用户必须显式登录/注册。
     */
    async init() {
      await this.restoreSession()
    },

    /**
     * 恢复会话: 仅在 localStorage 有 token 时,把 currentUser 装回去。
     * 不调任何后端 — 避免每次刷新都打 /auth/register。
     */
    async restoreSession() {
      const token = getAuthToken()
      if (!token) return  // 未登录,路由守卫会跳 /login
      const userId = localStorage.getItem(AGENT_STORAGE_KEYS.userId)
      const username = localStorage.getItem(STORAGE_KEYS.currentUsername)
      if (!userId || !username) {
        // 状态不一致(被外部清掉),清掉残留 token
        this.logout({ silent: true })
        return
      }
      this.currentUser = {
        id: userId,
        username,
        avatar_path: localStorage.getItem(STORAGE_KEYS.currentAvatar) || '',
      }
    },

    /**
     * 登录: 调 /auth/login,拿 token + user_id, 持久化到 localStorage。
     * 不需要调 /user/list,本地装一个 currentUser stub 即可。
     */
    async login(username) {
      const auth = await loginUser(username)
      this._applyAuth(auth)
    },

    /**
     * 注册: 调 /auth/register,等同 login 的初始化。
     */
    async register(username) {
      const auth = await registerUser(username)
      this._applyAuth(auth)
    },

    /**
     * 把 auth 返回值落到 localStorage + state。
     */
    _applyAuth(auth) {
      if (!auth || !auth.access_token) {
        throw new Error('后端未返回 access_token')
      }
      setAuthToken(auth.access_token)
      const userId = auth.user_id || auth.id
      if (userId) {
        localStorage.setItem(AGENT_STORAGE_KEYS.userId, userId)
      }
      const username = auth.username || ''
      if (username) {
        localStorage.setItem(STORAGE_KEYS.currentUsername, username)
      }
      const avatar = auth.avatar_path || ''
      if (avatar) {
        localStorage.setItem(STORAGE_KEYS.currentAvatar, avatar)
      }
      this.currentUser = {
        id: userId,
        username: username || '用户',
        avatar_path: avatar,
      }
    },

    /**
     * 登出: 清 token + currentUser + localStorage,跳 /login。
     * silent=true 时不弹消息(供 restoreSession 状态不一致时内部用)。
     */
    async logout({ silent = false } = {}) {
      clearAuthToken()
      localStorage.removeItem(AGENT_STORAGE_KEYS.userId)
      localStorage.removeItem(STORAGE_KEYS.currentUsername)
      localStorage.removeItem(STORAGE_KEYS.currentAvatar)
      this.currentUser = null
      this.userList = []
      this.apiKeyDraft = ''
      if (!silent) {
        // 通知外部(router 守卫 / 组件)需要重定向
        try {
          // 动态 import 避免循环依赖
          const { useRouter } = await import('vue-router')
          const router = useRouter()
          router.push('/login')
        } catch (_) {}
      }
    },

    async loadUserList() {
      this.userList = await listUsers()
    },

    async switchUser(user) {
      this.currentUser = user
      localStorage.setItem(AGENT_STORAGE_KEYS.userId, user.id)
      // 触发 chatStore 刷新 (在组件中通过 watch 实现)
    },

    async addNewUser(username) {
      const newUser = await createUser(username)
      await this.loadUserList()
      await this.switchUser(newUser)
    },

    async updateAvatar(file) {
      if (!this.currentUser) return
      const res = await uploadAvatar(this.currentUser.id, file)
      this.currentUser.avatar_path = res.avatar_url
      await this.loadUserList()
    },

    async updateUsername(name) {
      if (!this.currentUser) return
      await updateUserProfile(this.currentUser.id, { username: name })
      this.currentUser.username = name
      await this.loadUserList()
    },

    /**
     * P0-3 适配: 保存用户专属 API Key。
     * 后端 UserUpdateSchema 已支持 api_key 字段,落库 + 本地同步。
     */
    async updateApiKey(key) {
      this.apiKeyDraft = String(key || '')
      if (this.currentUser) {
        await updateUserProfile(this.currentUser.id, { api_key: this.apiKeyDraft })
      }
      return this.apiKeyDraft
    },

    toggleSettings() {
      this.isSettingsOpen = !this.isSettingsOpen
    }
  }
})
