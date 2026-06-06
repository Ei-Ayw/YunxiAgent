<!--
  组件: UserSwitcher.vue
  
  功能描述: 用户快速切换与创建菜单。
  支持查看所有本地用户，点击即可无缝切换身份与历史记录。
-->
<script setup>
import { ref } from 'vue'
import { useUserStore } from '../../stores/userStore'
import { User, Plus, Check } from '@element-plus/icons-vue'

const userStore = useUserStore()
const showCreateDialog = ref(false)
const newUserName = ref('')
const dropdownRef = ref(null)

const handleAddUser = async () => {
  if (!newUserName.value.trim()) return
  await userStore.addNewUser(newUserName.value)
  showCreateDialog.value = false
  newUserName.value = ''
}

// P1-2: 关闭 dropdown 后再弹 dialog,避免点击穿透
const handleCreateClick = () => {
  dropdownRef.value?.hide()
  // 等 dropdown 收起后再开 dialog
  setTimeout(() => { showCreateDialog.value = true }, 80)
}

const handleSwitch = (user) => {
  userStore.switchUser(user)
}
</script>

<template>
  <div class="user-switcher">
    <el-dropdown ref="dropdownRef" trigger="click" placement="top-start" @command="handleSwitch">
      <div class="current-user-trigger">
        <el-avatar 
          :size="28" 
          :src="userStore.currentUser?.avatar_path || ''"
          class="user-avatar"
        >
          <el-icon><User /></el-icon>
        </el-avatar>
        <div class="user-name-box">
          <span class="uname">{{ userStore.currentUser?.username || '未登录' }}</span>
          <span class="status-dot"></span>
        </div>
      </div>

      <template #dropdown>
        <el-dropdown-menu class="user-dropdown-menu">
          <div class="dropdown-header">切换账户</div>
          
          <el-dropdown-item 
            v-for="user in userStore.userList" 
            :key="user.id"
            :command="user"
            class="user-list-item"
            :class="{ 'is-active': user.id === userStore.currentUser?.id }"
          >
            <el-avatar :size="24" :src="user.avatar_path || ''">
              <el-icon><User /></el-icon>
            </el-avatar>
            <span class="uname">{{ user.username }}</span>
            <el-icon v-if="user.id === userStore.currentUser?.id" class="check-icon"><Check /></el-icon>
          </el-dropdown-item>

          <el-dropdown-item divided @click="handleCreateClick">
            <el-icon><Plus /></el-icon>
            <span>创建新身份</span>
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>

    <!-- 创建用户对话框 -->
    <el-dialog v-model="showCreateDialog" title="创建新 Agent 身份" width="360px" append-to-body>
      <el-input 
        v-model="newUserName" 
        placeholder="输入身份名称，如：工作、学习等" 
        @keyup.enter="handleAddUser"
      />
      <template #footer>
        <el-button @click="showCreateDialog = false">取消</el-button>
        <el-button type="primary" @click="handleAddUser">确认创建</el-button>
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
  padding: 8px;
  border-radius: var(--radius-sm);
  transition: background 0.2s;
}

.current-user-trigger:hover {
  background-color: var(--bg-primary);
}

.user-name-box {
  display: flex;
  flex-direction: column;
}

.uname {
  font-size: 0.9rem;
  font-weight: 600;
  max-width: 100px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.status-dot {
  width: 6px;
  height: 6px;
  background-color: var(--brand-success);
  border-radius: 50%;
  margin-top: 2px;
}

.user-dropdown-menu {
  width: 220px;
}

.dropdown-header {
  padding: 12px 16px;
  font-size: 0.75rem;
  color: var(--text-tertiary);
  text-transform: uppercase;
}

.user-list-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
}

.user-list-item.is-active {
  color: var(--brand-primary);
  background-color: rgba(64, 158, 255, 0.05);
}

.check-icon {
  margin-left: auto;
  font-size: var(--icon-sm);
}
</style>
