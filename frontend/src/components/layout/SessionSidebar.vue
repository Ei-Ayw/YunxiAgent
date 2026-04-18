<!--
  组件: SessionSidebar.vue
  
  功能描述: 多会话管理侧边栏。
  支持查看会话列表、切换会话、创建新会话及删除会话。
  适配 Phase 4 白色调 UI。
-->
<script setup>
import { useChatStore } from '../../stores/chatStore'
import { Plus, ChatLineRound, Delete, User } from '@element-plus/icons-vue'

const chatStore = useChatStore()

const handleSwitch = (id) => {
  chatStore.switchSession(id)
}

const handleDelete = (id) => {
  chatStore.removeSession(id)
}
</script>

<template>
  <div class="sidebar-container">
    <div class="sidebar-header">
      <h2 class="bg-gradient-text">YunxiAgent</h2>
      <el-button 
        class="new-chat-btn"
        :icon="Plus"
        @click="chatStore.newSession"
      >
        开启新对话
      </el-button>
    </div>

    <div class="session-list">
      <div 
        v-for="item in chatStore.sessionList" 
        :key="item.id"
        class="session-item"
        :class="{ 'is-active': chatStore.currentSessionId === item.id }"
        @click="handleSwitch(item.id)"
      >
        <el-icon class="session-icon"><ChatLineRound /></el-icon>
        <div class="session-info">
          <div class="session-name">{{ item.name || '新会话' }}</div>
          <div class="session-time">{{ item.updated_at.split(' ')[1] }}</div>
        </div>
        <el-button 
          class="delete-btn"
          link 
          :icon="Delete"
          @click.stop="handleDelete(item.id)"
        />
      </div>
    </div>

    <div class="sidebar-footer">
      <div class="user-badge">
        <el-avatar :size="24" icon="User" />
        <span>Guest User</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sidebar-container {
  height: 100%;
  display: flex;
  flex-direction: column;
  background-color: var(--bg-secondary);
  border-right: 1px solid var(--border-color);
}

.sidebar-header {
  padding: 24px 20px;
}

.sidebar-header h2 {
  font-size: 1.5rem;
  margin: 0 0 20px 0;
  font-weight: 700;
}

.new-chat-btn {
  width: 100%;
  justify-content: flex-start;
  padding: 12px 16px;
  border-radius: var(--radius-md);
  border: 1px dashed var(--border-color) !important;
  color: var(--text-secondary);
  transition: all 0.2s;
}

.new-chat-btn:hover {
  background-color: var(--bg-primary);
  color: var(--brand-primary);
  border-color: var(--brand-primary) !important;
}

.session-list {
  flex: 1;
  overflow-y: auto;
  padding: 0 12px;
}

.session-item {
  display: flex;
  align-items: center;
  padding: 12px;
  margin-bottom: 4px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.2s;
  position: relative;
  group: true;
}

.session-item:hover {
  background-color: var(--bg-primary);
}

.session-item.is-active {
  background-color: rgba(64, 158, 255, 0.08);
  color: var(--brand-primary);
}

.session-icon {
  font-size: 18px;
  margin-right: 12px;
  color: var(--text-tertiary);
}

.is-active .session-icon {
  color: var(--brand-primary);
}

.session-info {
  flex: 1;
  overflow: hidden;
}

.session-name {
  font-size: 0.9rem;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.session-time {
  font-size: 0.75rem;
  color: var(--text-tertiary);
  margin-top: 2px;
}

.delete-btn {
  opacity: 0;
  padding: 4px;
  color: var(--text-tertiary);
}

.session-item:hover .delete-btn {
  opacity: 1;
}

.delete-btn:hover {
  color: var(--brand-danger) !important;
}

.sidebar-footer {
  padding: 16px;
  border-top: 1px solid var(--border-color);
}

.user-badge {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 0.85rem;
  color: var(--text-secondary);
}
</style>
