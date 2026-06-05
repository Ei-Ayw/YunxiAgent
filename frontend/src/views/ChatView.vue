<script setup>
import { ref, watch, nextTick, computed } from 'vue'
import { Download, Sun, Sparkles } from 'lucide-vue-next'
import { useChatStore } from '../stores/chatStore'
import { useUserStore } from '../stores/userStore'
import MessageBubble from '../components/chat/MessageBubble.vue'
import SessionSidebar from '../components/layout/SessionSidebar.vue'

const chatStore = useChatStore()
const userStore = useUserStore()
const userInput = ref('')
const isComposing = ref(false)

// P0-D: 5 秒自动清除 errorMessage
let errorClearTimer = null
const scheduleErrorClear = () => {
  if (errorClearTimer) {
    clearTimeout(errorClearTimer)
    errorClearTimer = null
  }
  if (!chatStore.errorMessage) return
  errorClearTimer = setTimeout(() => {
    chatStore.errorMessage = ''
    errorClearTimer = null
  }, 5000)
}
watch(
  () => chatStore.errorMessage,
  () => scheduleErrorClear()
)

watch(
  () => userStore.currentUser,
  async (newUser, oldUser) => {
    if (!newUser) return
    // P0-F: 切换到不同用户时,先把旧会话的本地状态清空,避免新用户拉列表时串号
    if (oldUser && oldUser.id !== newUser.id) {
      chatStore.currentSessionId = null
      chatStore.sessions = {}
      chatStore.currentTraceId = ''
      chatStore.currentRating = null
    }
    await chatStore.loadSessionList(newUser.id)
  },
  { immediate: true }
)

const handleSend = () => {
  if (isComposing.value) return
  if (!userInput.value.trim() || chatStore.isLoading) return
  const msg = userInput.value
  userInput.value = ''
  chatStore.sendMessage(msg).then(() => scrollToBottom())
  scrollToBottom()
}

watch(
  () => chatStore.currentMessages,
  () => { nextTick(() => scrollToBottom()) },
  { deep: true }
)

const scrollToBottom = () => {
  // 双 rAF: 第一帧触发 DOM 更新,第二帧确保 layout 完成后再滚到底
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      if (scrollbarRef.value) scrollbarRef.value.setScrollTop(999999)
    })
  })
}

const quickStarts = [
  { label: '查询当前时间', prompt: '帮我查查现在的时间' },
  { label: '项目文件概览', prompt: '列出当前目录文件' },
  { label: '搜索最新资讯', prompt: '搜索今日 AI 行业动态' },
]

/* 当前会话标题（用于顶部 Header 中央） */
const currentSessionTitle = computed(() => {
  const current = chatStore.sessionList.find(s => s.id === chatStore.currentSessionId)
  return current?.title || '新会话'
})
</script>

<template>
  <el-container class="app-layout">
    <el-aside width="260px" class="layout-aside">
      <SessionSidebar />
    </el-aside>

    <el-container class="layout-main">
      <el-header class="main-header glass-surface">
        <div class="header-inner">
          <span class="model-label">智谱 GLM-4-Flash</span>
          <div class="header-title" :title="currentSessionTitle">
            {{ currentSessionTitle }}
          </div>
          <div class="header-actions">
            <button
              class="header-icon-btn"
              type="button"
              aria-label="导出对话"
              title="导出（占位）"
            >
              <Download :size="16" />
            </button>
            <button
              class="header-icon-btn"
              type="button"
              aria-label="主题切换"
              title="主题切换（占位）"
            >
              <Sun :size="16" />
            </button>
            <div class="status-pill">
              <span class="status-dot-live"></span>
              <span>在线</span>
            </div>
          </div>
        </div>
      </el-header>

      <!-- P0-D: 顶部错误提示条(5 秒自动清除,也可手动关闭) -->
      <el-alert
        v-if="chatStore.errorMessage"
        class="error-toast"
        :title="chatStore.errorMessage"
        type="error"
        show-icon
        :closable="true"
        @close="chatStore.errorMessage = ''"
      />

      <el-main class="chat-viewport">
        <el-scrollbar ref="scrollbarRef">
          <div class="chat-content">
            <transition name="fade">
              <div v-if="chatStore.currentMessages.length === 0" class="empty-state">
                <div class="empty-icon"><Sparkles :size="32" /></div>
                <h1 class="empty-title accent-gradient-text">有什么可以帮您？</h1>
                <p class="empty-sub">专业、精准、具备执行能力的 AI Agent</p>
                <div class="quick-starts">
                  <button
                    v-for="q in quickStarts"
                    :key="q.label"
                    class="quick-chip"
                    :aria-label="`快捷提问: ${q.label}`"
                    @click="userInput = q.prompt"
                  >{{ q.label }}</button>
                </div>
              </div>
            </transition>

            <MessageBubble
              v-for="(msg, index) in chatStore.currentMessages"
              :key="msg._uiKey || index"
              :message="msg"
              :is-typing="
                chatStore.isLoading &&
                index === chatStore.currentMessages.length - 1 &&
                msg.role === 'assistant'
              "
              :status="
                index === chatStore.currentMessages.length - 1 &&
                msg.role === 'assistant'
                  ? chatStore.executionStatus
                  : ''
              "
            />
          </div>
        </el-scrollbar>
      </el-main>

      <el-footer class="main-footer">
        <div class="input-wrap">
          <div class="input-card">
            <el-input
              v-model="userInput"
              type="textarea"
              :autosize="{ minRows: 1, maxRows: 8 }"
              placeholder="发消息给 YunxiAgent…"
              @keydown.enter.exact="handleSend"
              @compositionstart="isComposing = true"
              @compositionend="isComposing = false"
              resize="none"
            />
            <div class="input-bar">
              <span class="input-hint">Shift + Enter 换行</span>
              <button
                class="send-btn"
                :class="{ loading: chatStore.isLoading, active: userInput.trim() }"
                :disabled="chatStore.isLoading"
                aria-label="发送消息"
                @click="handleSend"
              >
                <svg v-if="!chatStore.isLoading" width="16" height="16" viewBox="0 0 16 16" fill="none">
                  <path d="M2 8L14 2L10 8L14 14L2 8Z" fill="currentColor"/>
                </svg>
                <svg v-else width="16" height="16" viewBox="0 0 16 16" class="spin">
                  <circle cx="8" cy="8" r="6" stroke="currentColor" stroke-width="2" stroke-dasharray="28" stroke-dashoffset="10" stroke-linecap="round"/>
                </svg>
              </button>
            </div>
          </div>
          <p class="footer-disclaimer">YunxiAgent 可能出错，请核实重要信息。</p>
        </div>
      </el-footer>
    </el-container>
  </el-container>
</template>
<style scoped>
.app-layout {
  height: 100vh;
  background-color: var(--bg-primary);
}

.layout-aside {
  z-index: 100;
  flex-shrink: 0;
}

.layout-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background-color: var(--bg-primary);
}

/* P0-D: 错误提示条样式 */
.error-toast {
  margin: 8px 36px 0;
  border-radius: var(--radius-sm);
  font-size: 13px;
}
.error-toast :deep(.el-alert__title) {
  font-size: 13px;
  font-weight: 500;
}

/* Header */
.main-header {
  height: 56px;
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 10;
  padding: 0;
}

.header-inner {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 36px;
}

.model-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
  letter-spacing: 0;
  flex-shrink: 0;
}

.header-title {
  flex: 1;
  text-align: center;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  letter-spacing: -0.01em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  padding: 0 24px;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.header-icon-btn {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  transition: all 0.18s ease;
  padding: 0;
  outline: none;
}

.header-icon-btn:hover {
  background: var(--bg-secondary);
  border-color: var(--border);
  color: var(--text-primary);
}

.status-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  background: rgba(52, 199, 89, 0.08);
  border: 1px solid rgba(52, 199, 89, 0.2);
  border-radius: var(--radius-full);
  font-size: 12px;
  font-weight: 500;
  color: var(--status-success-fg);
  letter-spacing: 0;
}

.status-dot-live {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--brand-success);
  animation: pulse 2s ease infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.6; transform: scale(0.85); }
}

/* Chat area */
.chat-viewport {
  flex: 1;
  padding: 0;
  overflow: hidden;
}

.chat-content {
  padding: 48px 20% 24px;
  min-height: 100%;
}

/* Empty state */
.empty-state {
  height: 60vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  user-select: none;
}

.empty-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 20px;
  color: var(--accent);
  animation: float 3s ease-in-out infinite;
}

@keyframes float {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-6px); }
}

.empty-title {
  font-size: 2.4rem;
  font-weight: 600;
  letter-spacing: -0.04em;
  margin: 0 0 12px;
  line-height: 1.1;
}

.empty-sub {
  font-size: 15px;
  color: var(--text-tertiary);
  margin: 0 0 36px;
  font-weight: 300;
}

.quick-starts {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: center;
}

.quick-chip {
  padding: 8px 18px;
  border-radius: var(--radius-full);
  border: 1px solid var(--border-strong);
  background: var(--bg-secondary);
  color: var(--text-secondary);
  font-size: 13.5px;
  font-family: 'DM Sans', sans-serif;
  font-weight: 400;
  cursor: pointer;
  transition: all 0.18s ease;
  letter-spacing: -0.01em;
}

.quick-chip:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-light);
  transform: translateY(-1px);
  box-shadow: var(--shadow-sm);
}

.quick-chip:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

/* Footer */
.main-footer {
  height: auto;
  padding: 0 20% 28px;
}

.input-wrap {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.input-card {
  width: 100%;
  background: var(--bg-secondary);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-md);
  padding: 14px 16px 12px;
  transition: box-shadow 0.2s ease, border-color 0.2s ease;
}

.input-card:focus-within {
  border-color: rgba(0, 113, 227, 0.3);
  box-shadow: 0 0 0 4px rgba(0, 113, 227, 0.06), var(--shadow-md);
}

.input-card :deep(.el-textarea__inner) {
  box-shadow: none !important;
  border: none !important;
  padding: 0;
  font-size: 15px;
  font-family: 'DM Sans', sans-serif;
  font-weight: 400;
  color: var(--text-primary);
  background: transparent;
  resize: none;
  line-height: 1.6;
}

.input-card :deep(.el-textarea__inner::placeholder) {
  color: var(--text-tertiary);
  font-weight: 300;
}

.input-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
}

.input-hint {
  font-size: 12px;
  color: var(--text-tertiary);
  letter-spacing: 0;
}

.send-btn {
  width: 34px;
  height: 34px;
  border-radius: var(--radius-sm);
  border: none;
  background: var(--border);
  color: var(--text-tertiary);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.18s ease;
  flex-shrink: 0;
}

.send-btn:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.send-btn.active {
  background: var(--accent);
  color: #fff;
  box-shadow: 0 2px 8px rgba(0, 113, 227, 0.3);
}

.send-btn.active:hover {
  background: var(--accent-hover);
  transform: scale(1.04);
}

.send-btn.loading {
  background: var(--accent-light);
  color: var(--accent);
  cursor: default;
}

.spin {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.footer-disclaimer {
  margin: 10px 0 0;
  font-size: 11.5px;
  color: var(--text-tertiary);
  text-align: center;
  font-weight: 300;
}

/* P1-5: 移动端断点(<768px) */
@media (max-width: 768px) {
  .layout-aside { display: none; }
  .header-inner { padding: 0 16px; }
  .model-label { font-size: 12px; }
  .chat-content { padding: 24px 16px; }
  .main-footer { padding: 0 16px 20px; }
  .empty-state { height: auto; padding: 40px 0; }
  .empty-title { font-size: 1.6rem; letter-spacing: -0.03em; }
  .empty-sub { font-size: 13px; margin-bottom: 24px; }
  .quick-starts { gap: 8px; }
  .quick-chip { padding: 7px 14px; font-size: 12.5px; }
  .footer-disclaimer { font-size: 10.5px; }
}
</style>
