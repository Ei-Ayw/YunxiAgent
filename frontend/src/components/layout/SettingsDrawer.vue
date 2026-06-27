<!--
  组件: SettingsDrawer.vue

  功能描述: 个人中心设置抽屉。
  已升级 Phase 7: 增加"技能管理"选项卡，支持语义化技能与 MCP 监控。
  P0 修复:
    - P0-3: 专属 API Key 增加 v-model 与保存动作
    - P0-4: "清空所有会话记录" 二次确认 + 真实逐个 removeSession
-->
<script setup>
import { ref } from 'vue'
import { useUserStore } from '../../stores/userStore'
import { useChatStore } from '../../stores/chatStore'
import { clearAllSessions, getSessionMessages, listSessions } from '../../api/agent'
import { Plus, User, Setting, FolderDelete, Download, Cpu, Monitor } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import SkillMarket from './SkillMarket.vue'
import SystemHealth from './SystemHealth.vue'

const userStore = useUserStore()
const chatStore = useChatStore()
const activeTab = ref('profile')

// P0-3: 专属 API Key 本地双向绑定
const apiKeyInput = ref(userStore.apiKeyDraft || '')
// P0-修复: 用户名本地绑定,避免直接 mutation Pinia state
const usernameInput = ref(userStore.currentUser?.username || '')
// P0-修复: 模型选择本地绑定,避免直接 mutation Pinia state
const preferredModelInput = ref(userStore.currentUser?.preferred_model || '')

// 头像上传前端预校验(后端还有 MIME/magic 嗅探兜底)
const AVATAR_MAX_BYTES = 5 * 1024 * 1024
const AVATAR_ALLOWED_MIME = ['image/png', 'image/jpeg', 'image/webp']

const handleAvatarUpload = async (options) => {
  const file = options.file
  // 1. 大小校验
  if (file.size > AVATAR_MAX_BYTES) {
    ElMessage.warning(`头像过大,上限 ${AVATAR_MAX_BYTES / 1024 / 1024}MB`)
    return
  }
  // 2. MIME 校验
  if (!AVATAR_ALLOWED_MIME.includes(file.type)) {
    ElMessage.warning('仅支持 PNG / JPEG / WebP 格式')
    return
  }
  try {
    await userStore.updateAvatar(file)
    ElMessage.success('头像上传成功')
  } catch (error) {
    // fetch API 没有 .response，直接透传 error.message
    const detail = error?.message
    ElMessage.error(detail ? `头像上传失败: ${detail}` : '头像上传失败')
  }
}

const handleSaveProfile = async () => {
  try {
    await userStore.updateUsername(usernameInput.value)
    ElMessage.success('资料已更新')
  } catch (error) {
    ElMessage.error('更新失败')
  }
}

// P0-3: 保存专属 API Key
const handleSaveApiKey = async () => {
  try {
    await userStore.updateApiKey(apiKeyInput.value)
    ElMessage.success('API Key 已保存（仅本机生效）')
  } catch (error) {
    ElMessage.error('API Key 保存失败')
  }
}

// P1-FF1: 模型配置页(API Key + preferred_model)统一保存
// 旧实现只保存 API Key,preferred_model 改了也没生效
const handleSaveConfig = async () => {
  try {
    const model = preferredModelInput.value || null
    await userStore.updateApiKey(apiKeyInput.value)
    if (model !== null && userStore.currentUser?.id) {
      const { updateUserProfile } = await import('../../api/agent.js')
      await updateUserProfile(userStore.currentUser.id, { preferred_model: model })
      // 同步更新本地 state,避免刷新后丢失
      userStore.currentUser = { ...userStore.currentUser, preferred_model: model }
    }
    ElMessage.success('模型配置已保存')
  } catch (error) {
    ElMessage.error(`模型配置保存失败: ${error.message || error}`)
  }
}

const handleExportData = async () => {
  try {
    const sessions = await listSessions()
    const sessionPayload = await Promise.all(
      (sessions || []).map(async (session) => ({
        ...session,
        messages: await getSessionMessages(session.id),
      }))
    )
    const payload = {
      exported_at: new Date().toISOString(),
      user: userStore.currentUser,
      sessions: sessionPayload,
    }
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: 'application/json;charset=utf-8',
    })
    const downloadUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
    anchor.href = downloadUrl
    anchor.download = `yunxi-backup-${stamp}.json`
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(downloadUrl)
    ElMessage.success(`已导出 ${sessionPayload.length} 个会话`)
  } catch (error) {
    ElMessage.error(`导出失败: ${error.message || error}`)
  }
}

// P0-4 + B: 清空所有会话(后端原子接口,1 次 HTTP)
const handleClearData = () => {
  const total = chatStore.sessionList.length
  if (total === 0) {
    ElMessage.info('当前没有任何会话需要清理')
    return
  }
  ElMessageBox.confirm(
    `将彻底删除当前用户下 ${total} 个会话及其历史消息,且不可恢复。确认继续?`,
    '清空所有会话',
    {
      type: 'warning',
      confirmButtonText: '全部清空',
      cancelButtonText: '取消',
      confirmButtonClass: 'el-button--danger',
    }
  )
    .then(async () => {
      try {
        // 后端原子接口:1 次 DELETE messages + 1 次 DELETE sessions
        const res = await clearAllSessions()
        ElMessage.success(`已清理 ${res?.deleted ?? 0} 个会话`)
        // 刷新本地会话列表与状态
        await chatStore.refreshSessionList()
      } catch (e) {
        ElMessage.error(`清理失败: ${e.message}`)
      }
    })
    .catch((e) => {
      // 用户取消二次确认时不提示，其他错误需要提示
      if (e !== 'cancel' && e?.message) {
        ElMessage.error(`操作失败: ${e.message}`)
      }
    })
}
</script>

<template>
  <el-drawer
    v-model="userStore.isSettingsOpen"
    title="个人中心"
    direction="rtl"
    size="450px"
    custom-class="premium-drawer"
    append-to-body
  >
    <el-tabs v-model="activeTab" class="settings-tabs">
      <!-- 1. 账户资料页 -->
      <el-tab-pane name="profile">
        <template #label>
          <span class="tab-label"><el-icon><User /></el-icon> 账户资料</span>
        </template>

        <div class="settings-content" v-if="userStore.currentUser">
          <section class="settings-section center">
            <el-upload
              class="avatar-uploader"
              :http-request="handleAvatarUpload"
              :show-file-list="false"
            >
              <div class="avatar-wrapper">
                <el-avatar
                  :size="80"
                  :src="userStore.currentUser.avatar_path || ''"
                  class="huge-avatar"
                >
                  <el-icon :size="32"><User /></el-icon>
                </el-avatar>
                <div class="avatar-mask">
                  <el-icon><Plus /></el-icon>
                  <span>更换</span>
                </div>
              </div>
            </el-upload>
            <div class="user-id-badge">ID: {{ userStore.currentUser?.id?.slice(0, 8) || 'N/A' }}</div>
          </section>

          <section class="settings-section">
            <el-form label-position="top">
              <el-form-item label="显示名称">
                <el-input v-model="usernameInput" placeholder="建议使用昵称" />
              </el-form-item>
              <el-button type="primary" class="w-full" @click="handleSaveProfile">保存基本信息</el-button>
            </el-form>
          </section>

          <section class="settings-section danger-zone">
            <h3 class="section-title">数据管理</h3>
            <div class="action-buttons">
              <el-button :icon="Download" plain class="action-btn" @click="handleExportData">导出 JSON 备份</el-button>
              <el-button :icon="FolderDelete" type="danger" plain class="action-btn" @click="handleClearData">
                清空所有会话
              </el-button>
            </div>
          </section>
        </div>
      </el-tab-pane>

      <!-- 2. 技能管理页 (Phase 7 New) -->
      <el-tab-pane name="skills">
        <template #label>
          <span class="tab-label"><el-icon><Cpu /></el-icon> 技能/MCP</span>
        </template>
        <SkillMarket />
      </el-tab-pane>

      <!-- 3. 模型配置页 -->
      <el-tab-pane name="config">
        <template #label>
          <span class="tab-label"><el-icon><Setting /></el-icon> 模型配置</span>
        </template>
        <div class="settings-content">
           <section class="settings-section">
            <el-form label-position="top">
              <el-form-item label="专属 API Key (智谱)">
                <!-- P0-3: 增加 v-model + 保存动作 -->
                <el-input
                  v-model="apiKeyInput"
                  type="password"
                  placeholder="留空则使用系统全局配置"
                  show-password
                />
              </el-form-item>
              <el-form-item label="默认推理模型">
                <!-- P0-修复: 避免直接 mutation Pinia state，使用本地 ref + 保存时同步 -->
                <el-select v-model="preferredModelInput" class="w-full" placeholder="请选择">
                  <el-option label="GLM-4 (最新版)" value="glm-4" />
                  <el-option label="GLM-4-Flash (极速)" value="glm-4-flash" />
                </el-select>
              </el-form-item>
              <el-button type="primary" class="w-full" @click="handleSaveConfig">保存模型配置</el-button>
            </el-form>
          </section>
        </div>
      </el-tab-pane>
      <!-- 4. 系统监控页 (Phase 11 New) -->
      <el-tab-pane name="health">
        <template #label>
          <span class="tab-label"><el-icon><Monitor /></el-icon> 系统状态</span>
        </template>
        <div class="settings-content">
          <SystemHealth />
        </div>
      </el-tab-pane>
    </el-tabs>
  </el-drawer>
</template>

<style scoped>
.settings-tabs {
  margin: -10px -20px 0 -20px;
}

:deep(.el-tabs__nav) {
  padding-left: 20px;
}

.tab-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 0.9rem;
}

.settings-content {
  padding: 20px;
}

.settings-section {
  margin-bottom: 30px;
}

.settings-section.center {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.section-title {
  font-size: 0.9rem;
  font-weight: 600;
  margin-bottom: 12px;
  color: var(--text-primary);
}

.avatar-wrapper {
  position: relative;
  cursor: pointer;
  border-radius: 50%;
  overflow: hidden;
}

.avatar-mask {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background: rgba(0, 0, 0, 0.5);
  color: #fff;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transition: opacity 0.2s;
  font-size: 0.7rem;
}

.avatar-wrapper:hover .avatar-mask {
  opacity: 1;
}

.user-id-badge {
  margin-top: 8px;
  font-size: 0.7rem;
  color: var(--text-tertiary);
  background: var(--bg-primary);
  padding: 2px 8px;
  border-radius: 10px;
}

.w-full {
  width: 100%;
}

.action-buttons {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.action-btn {
  width: 100%;
  justify-content: flex-start;
}
</style>
