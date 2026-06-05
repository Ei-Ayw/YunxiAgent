/**
 * 模块: userStore.js
 *
 * 功能描述: 用户与配置状态管理。
 * 支持用户切换、头像更新、个人配置（API Key）管理。
 */
import { defineStore } from 'pinia'
import { listUsers, createUser, getUserProfile, updateUserProfile, uploadAvatar } from '../api/agent.js'

/**
 * localStorage 键名集中管理。改动前请确认旧值无用户数据。
 */
export const STORAGE_KEYS = {
  userId: 'yunxi_user_id',
  traceExpanded: 'yunxi_trace_expanded_v1',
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
     * 初始化加载用户列表，默认选中第一个
     */
    async init() {
      await this.loadUserList()
      const savedUserId = localStorage.getItem(STORAGE_KEYS.userId)
      if (savedUserId) {
        const found = this.userList.find(u => u.id === savedUserId)
        if (found) {
          this.currentUser = found
          return
        }
      }
      if (this.userList.length > 0) {
        this.currentUser = this.userList[0]
      }
      if (!this.currentUser) {
        await this.addNewUser('默认用户')
      }
    },

    async loadUserList() {
      this.userList = await listUsers()
    },

    async switchUser(user) {
      this.currentUser = user
      localStorage.setItem(STORAGE_KEYS.userId, user.id)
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
     * 由于后端暂未提供 api_key 字段，先把草稿值落到 store，
     * 后续后端补齐 UserUpdateSchema.api_key 后，再走 updateUserProfile 上传。
     */
    async updateApiKey(key) {
      this.apiKeyDraft = String(key || '')
      // 预留：后端支持后恢复下列调用
      // if (this.currentUser) {
      //   await updateUserProfile(this.currentUser.id, { api_key: this.apiKeyDraft })
      // }
      return this.apiKeyDraft
    },

    toggleSettings() {
      this.isSettingsOpen = !this.isSettingsOpen
    }
  }
})
