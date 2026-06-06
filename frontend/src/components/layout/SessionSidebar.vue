<script setup>
import { ElMessage, ElMessageBox } from 'element-plus'
import { useChatStore } from '../../stores/chatStore'
import { useUserStore } from '../../stores/userStore'
import UserSwitcher from './UserSwitcher.vue'
import SettingsDrawer from './SettingsDrawer.vue'

const chatStore = useChatStore()
const userStore = useUserStore()

const handleSwitch = (id) => chatStore.switchSession(id)

/**
 * 解析 updated_at 为相对友好的时间显示。
 * - 今天: HH:mm
 * - 昨天: 昨天 HH:mm
 * - 本年: MM-DD
 * - 更早: YYYY-MM-DD
 * 兼容 ISO 8601 ('2025-01-15T10:30:00') 与 'YYYY-MM-DD HH:mm:ss'。
 */
const formatRelativeTime = (input) => {
  if (!input) return ''
  const d = new Date(String(input).replace(' ', 'T'))
  if (Number.isNaN(d.getTime())) return ''
  const now = new Date()
  const sameDay = (a, b) =>
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const pad = (n) => String(n).padStart(2, '0')
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  if (sameDay(d, now)) return `今天 ${hm}`
  if (sameDay(d, yesterday)) return `昨天 ${hm}`
  if (d.getFullYear() === now.getFullYear()) return `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// P0-5: 删除会话前 ElMessageBox 二次确认
const handleDelete = (id) => {
  ElMessageBox.confirm(
    '确定要删除这个会话吗？该会话下的所有消息都会一并删除，无法恢复。',
    '删除会话',
    {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      confirmButtonClass: 'el-button--danger',
    }
  )
    .then(() => {
      chatStore.removeSession(id)
    })
    .catch(() => {
      // 用户取消，不做处理
    })
}

// P3-7: 键盘可达性 - 监听 Enter / Space 切换会话
const handleKeyActivate = (e, id) => {
  if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    handleSwitch(id)
  }
}
</script>

<template>
  <div class="sidebar">
    <!-- Logo -->
    <div class="sidebar-logo">
      <span class="brand-text">Yunxi</span>
    </div>

    <!-- New chat -->
    <div class="sidebar-action">
      <button class="new-chat-btn" @click="chatStore.newSession">
        <svg width="var(--icon-sm)" height="var(--icon-sm)" viewBox="0 0 14 14" fill="none" aria-hidden="true">
          <path d="M7 1V13M1 7H13" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>
        </svg>
        新对话
      </button>
    </div>

    <!-- Session list -->
    <div class="session-list">
      <p v-if="chatStore.sessionList.length === 0" class="sessions-empty">暂无会话</p>
      <div
        v-for="item in chatStore.sessionList"
        :key="item.id"
        class="session-item"
        :class="{ active: chatStore.currentSessionId === item.id }"
        role="button"
        tabindex="0"
        :aria-label="`切换到会话 ${item.title || '新会话'}`"
        @click="handleSwitch(item.id)"
        @keydown.enter="handleKeyActivate($event, item.id)"
        @keydown.space.prevent="handleKeyActivate($event, item.id)"
      >
        <div class="session-dot" :class="{ active: chatStore.currentSessionId === item.id }"></div>
        <div class="session-text">
          <span class="session-name">{{ item.title || '新会话' }}</span>
          <span class="session-time">{{ formatRelativeTime(item.updated_at) }}</span>
        </div>
        <button class="delete-btn" aria-label="删除会话" @click.stop="handleDelete(item.id)">
          <svg width="var(--icon-xs)" height="var(--icon-xs)" viewBox="0 0 12 12" fill="none" aria-hidden="true">
            <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
          </svg>
        </button>
      </div>
    </div>

    <!-- Footer -->
    <div class="sidebar-footer">
      <UserSwitcher />
      <button class="settings-btn" aria-label="打开设置" @click="userStore.toggleSettings">
        <svg width="var(--icon-md)" height="var(--icon-md)" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="2.5" stroke="currentColor" stroke-width="1.5"/>
          <path d="M8 1.5V3M8 13V14.5M1.5 8H3M13 8H14.5M3.4 3.4L4.4 4.4M11.6 11.6L12.6 12.6M3.4 12.6L4.4 11.6M11.6 4.4L12.6 3.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
      </button>
    </div>

    <SettingsDrawer />
  </div>
</template>

<style scoped>
.sidebar {
  height: 100%;
  display: flex;
  flex-direction: column;
  background-color: var(--bg-sidebar);
  border-right: 1px solid var(--border);
}

/* Logo */
.sidebar-logo {
  padding: 28px 20px 8px;
}

.brand-text {
  font-family: 'Syne', sans-serif;
  font-weight: 800;
  font-size: 1.35rem;
  letter-spacing: -0.03em;
  color: var(--text-primary);
}

/* New chat button */
.sidebar-action {
  padding: 12px 16px;
}

.new-chat-btn {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--bg-secondary);
  color: var(--text-secondary);
  font-family: 'DM Sans', sans-serif;
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.18s ease;
  letter-spacing: -0.01em;
  box-shadow: var(--shadow-xs);
}

.new-chat-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-light);
  box-shadow: var(--shadow-sm);
}

.new-chat-btn:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

/* Session list */
.session-list {
  flex: 1;
  overflow-y: auto;
  padding: 4px 10px;
}

.sessions-empty {
  text-align: center;
  font-size: 13px;
  color: var(--text-tertiary);
  margin-top: 32px;
  font-weight: 300;
}

.session-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  margin-bottom: 2px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s ease;
  position: relative;
}

.session-item:hover { background: rgba(0, 0, 0, 0.04); }
.session-item.active { background: rgba(0, 113, 227, 0.06); }
.session-item:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.session-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-tertiary);
  flex-shrink: 0;
  transition: background 0.2s;
}

.session-dot.active { background: var(--accent); }

.session-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.session-name {
  font-size: 13.5px;
  font-weight: 450;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 1.4;
  letter-spacing: -0.01em;
}

.session-item.active .session-name { color: var(--accent); font-weight: 500; }

.session-time {
  font-size: 11.5px;
  color: var(--text-tertiary);
  margin-top: 1px;
  font-weight: 300;
}

.delete-btn {
  /* P2-修复: 触控目标 22×22 < WCAG 2.5.5 推荐的 44×44 最小值,
     触屏点击容易误触会话切换。改为 32×32 兼顾侧栏宽度。 */
  width: 32px;
  height: 32px;
  border-radius: var(--radius-xs);
  border: none;
  background: transparent;
  color: var(--text-tertiary);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  opacity: 0;
  transition: all 0.15s ease;
  padding: 0;
  flex-shrink: 0;
}

.session-item:hover .delete-btn { opacity: 1; }
.delete-btn:hover {
  background: var(--danger-bg);
  color: var(--brand-danger);
}

.delete-btn:focus-visible {
  opacity: 1;
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}

/* 触摸设备(无 hover)默认就要能看到删除按钮,否则手机端无法管理会话 */
@media (hover: none) {
  .delete-btn { opacity: 0.6; }
  .session-item:active .delete-btn { opacity: 1; }
}

/* Footer */
.sidebar-footer {
  padding: 14px 16px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.settings-btn {
  width: 34px;
  height: 34px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text-tertiary);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.18s ease;
  flex-shrink: 0;
}

.settings-btn:hover {
  border-color: var(--border-strong);
  color: var(--text-primary);
  background: var(--bg-secondary);
}

.settings-btn:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
</style>
