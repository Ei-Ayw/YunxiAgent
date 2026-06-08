<!--
  组件: UserSwitcher.vue

  功能描述: 顶栏用户菜单 — 显示当前用户,提供切换/登出/创建身份。
  Apple 风格:头像 + 状态点,下拉菜单极简。
-->
<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../../stores/userStore'
import { useChatStore } from '../../stores/chatStore'
import { User, Plus, Check, SwitchButton, Close } from '@element-plus/icons-vue'

const userStore = useUserStore()
const chatStore = useChatStore()
const router = useRouter()
const showCreateDialog = ref(false)
const newUserName = ref('')
const dropdownRef = ref(null)

const handleAddUser = async () => {
  if (!newUserName.value.trim()) return
  try {
    // 注册是创建一个全新的 user_id(简化版后端逻辑)
    await userStore.register(newUserName.value.trim())
    showCreateDialog.value = false
    newUserName.value = ''
    // 重新加载该用户的会话(空的)
    await chatStore.refreshSessionList(userStore.currentUser?.id)
  } catch (e) {
    ElMessage.error(e?.message || '创建失败')
  }
}

// P1-2: 关闭 dropdown 后再弹 dialog,避免点击穿透
const handleCreateClick = () => {
  dropdownRef.value?.hide()
  setTimeout(() => { showCreateDialog.value = true }, 80)
}

const handleSwitch = (user) => {
  userStore.switchUser(user)
}

const handleLogout = async () => {
  dropdownRef.value?.hide()
  try {
    await ElMessageBox.confirm(
      '确定要登出当前账号吗?登出后会保留本地数据,但下次访问需要重新登录。',
      '登出账号',
      {
        type: 'info',
        confirmButtonText: '登出',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--primary',
      }
    )
  } catch (_) {
    return  // 用户取消
  }
  // 清掉 chatStore 的消息,避免下一个用户看到
  chatStore.clearMessages?.()
  await userStore.logout()
  ElMessage.success('已登出')
}
</script>

<template>
  <div class="user-switcher">
    <el-dropdown ref="dropdownRef" trigger="click" placement="top-start">
      <div class="current-user-trigger" role="button" tabindex="0" aria-label="用户菜单">
        <el-avatar
          :size="28"
          :src="userStore.currentUser?.avatar_path || ''"
          class="user-avatar"
        >
          <el-icon><User /></el-icon>
        </el-avatar>
        <div class="user-name-box">
          <span class="uname">{{ userStore.currentUser?.username || '未登录' }}</span>
          <span class="status-dot" :class="{ offline: !userStore.currentUser }"></span>
        </div>
      </div>

      <template #dropdown>
        <el-dropdown-menu class="user-dropdown-menu">
          <div class="dropdown-header">
            <span>当前账号</span>
            <span class="header-username">{{ userStore.currentUser?.username || '' }}</span>
          </div>

          <el-dropdown-item divided @click="handleCreateClick">
            <el-icon><Plus /></el-icon>
            <span>注册新身份</span>
          </el-dropdown-item>

          <el-dropdown-item class="logout-item" @click="handleLogout">
            <el-icon><SwitchButton /></el-icon>
            <span>登出</span>
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>

    <!-- 创建身份对话框 -->
    <el-dialog
      v-model="showCreateDialog"
      title="注册新身份"
      width="380px"
      align-center
      append-to-body
    >
      <p class="dialog-hint">注册后将以全新 user_id 独立管理会话和记忆。</p>
      <el-input
        v-model="newUserName"
        placeholder="如 alice / 设计师-小王"
        clearable
        autofocus
        @keyup.enter="handleAddUser"
      />
      <template #footer>
        <el-button @click="showCreateDialog = false">取消</el-button>
        <el-button type="primary" :loading="false" @click="handleAddUser">注册并登录</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.user-switcher {
  width: 100%;
}

.current-user-trigger {
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
  padding: 8px 10px;
  border-radius: 10px;
  transition: background 0.18s ease;
  outline: none;
}

.current-user-trigger:hover {
  background-color: rgba(0, 0, 0, 0.04);
}

.current-user-trigger:focus-visible {
  background-color: rgba(0, 0, 0, 0.05);
  box-shadow: 0 0 0 3px rgba(0, 113, 227, 0.18);
}

.user-avatar {
  flex-shrink: 0;
  background: linear-gradient(135deg, #0071e3 0%, #5e5ce6 100%);
  color: #fff;
}

.user-name-box {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.uname {
  font-size: 13.5px;
  font-weight: 500;
  letter-spacing: -0.01em;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100px;
}

.status-dot {
  width: 6px;
  height: 6px;
  background-color: var(--brand-success);
  border-radius: 50%;
  flex-shrink: 0;
  box-shadow: 0 0 0 2px rgba(52, 199, 89, 0.18);
}

.status-dot.offline {
  background-color: var(--text-tertiary);
  box-shadow: none;
}

.user-dropdown-menu {
  width: 220px;
  padding: 6px;
}

.dropdown-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px 6px;
  font-size: 11px;
  font-weight: 500;
  color: var(--text-tertiary);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.header-username {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text-primary);
  text-transform: none;
  letter-spacing: -0.01em;
  max-width: 110px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

:deep(.el-dropdown-menu__item) {
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 13.5px;
  letter-spacing: -0.01em;
  margin: 1px 0;
}

:deep(.el-dropdown-menu__item.is-divided) {
  border-top: 1px solid var(--border);
  margin-top: 4px;
  padding-top: 10px;
}

:deep(.el-dropdown-menu__item .el-icon) {
  font-size: 14px;
  margin-right: 10px;
  color: var(--text-secondary);
}

.logout-item :deep(.el-icon) {
  color: var(--brand-danger) !important;
}

.dialog-hint {
  margin: 0 0 16px;
  font-size: 13px;
  color: var(--text-secondary);
  line-height: 1.5;
  letter-spacing: -0.01em;
}
</style>
