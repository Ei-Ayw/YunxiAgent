<!--
  组件: SettingsDrawer.vue
  
  功能描述: 个人中心设置抽屉。
  已升级 Phase 7: 增加“技能管理”选项卡，支持语义化技能与 MCP 监控。
-->
<script setup>
import { ref } from 'vue'
import { useUserStore } from '../../stores/userStore'
import { Plus, User, Setting, FolderDelete, Download, Cpu, Monitor } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import SkillMarket from './SkillMarket.vue'
import SystemHealth from './SystemHealth.vue'

const userStore = useUserStore()
const activeTab = ref('profile')

const handleAvatarUpload = async (options) => {
  const file = options.file
  try {
    await userStore.updateAvatar(file)
    ElMessage.success('头像上传成功')
  } catch (error) {
    ElMessage.error('头像上传失败')
  }
}

const handleSaveProfile = async () => {
  try {
    await userStore.updateUsername(userStore.currentUser.username)
    ElMessage.success('资料已更新')
  } catch (error) {
    ElMessage.error('更新失败')
  }
}

const handleClearData = () => {
  ElMessage.warning('正在清理所有本地缓存...')
}
</script>

<template>
  <el-drawer
    v-model="userStore.isSettingsOpen"
    title="个人中心"
    direction="rtl"
    size="450px"
    custom-class="premium-drawer"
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
            <div class="user-id-badge">ID: {{ userStore.currentUser.id.slice(0, 8) }}</div>
          </section>

          <section class="settings-section">
            <el-form label-position="top">
              <el-form-item label="显示名称">
                <el-input v-model="userStore.currentUser.username" placeholder="建议使用昵称" />
              </el-form-item>
              <el-button type="primary" class="w-full" @click="handleSaveProfile">保存基本信息</el-button>
            </el-form>
          </section>

          <section class="settings-section danger-zone">
            <h3 class="section-title">数据管理</h3>
            <div class="action-buttons">
              <el-button :icon="Download" plain class="action-btn">导出 JSON 备份</el-button>
              <el-button :icon="FolderDelete" type="danger" plain class="action-btn" @click="handleClearData">
                清空所有会话记录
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
                <el-input 
                  type="password" 
                  placeholder="留空则使用系统全局配置" 
                  show-password 
                />
              </el-form-item>
              <el-form-item label="默认推理模型">
                <el-select v-model="userStore.currentUser.preferred_model" class="w-full" placeholder="请选择">
                  <el-option label="GLM-4 (最新版)" value="glm-4" />
                  <el-option label="GLM-4-Flash (极速)" value="glm-4-flash" />
                </el-select>
              </el-form-item>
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
