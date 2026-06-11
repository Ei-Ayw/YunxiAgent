<!--
  视图: ChatView.vue

  功能描述: 主对话页。SessionSidebar(用户/会话/设置/Skill)+ 对话主区。
  P0-4 修复: 发送中显示"停止"按钮(点击触发 chatStore.stop())。
  P0-8 修复: 监听 currentUser 切换,旧用户中断 SSE + 清空消息。
  v2 重构: 把 inline 简化版侧栏换成 SessionSidebar 组件,
            一次性激活 5 个 layout 组件 + 我刚改的 UserSwitcher 登出。
  v3.0 NL2SQL: 空状态改为 NL2SQL 数据查询示例提示。
-->
<script setup>
import { ref, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { storeToRefs } from 'pinia'
import { useUserStore } from '../stores/userStore'
import { useChatStore } from '../stores/chatStore'
import MessageBubble from '../components/chat/MessageBubble.vue'
import SessionSidebar from '../components/layout/SessionSidebar.vue'
import Text2SqlView from './Text2SqlView.vue'

const userStore = useUserStore()
const chatStore = useChatStore()
const { currentUser } = storeToRefs(userStore)
const { currentMessages, isLoading } = storeToRefs(chatStore)

const inputText = ref('')
const messagesContainer = ref(null)

// P11: Tab 切换 — 对话 / Text-to-SQL。局部 ref,不进 store。
const activeTab = ref('chat')

// =========================
// 侧栏宽度可拖拽 (P3-FF)
// =========================
const SIDEBAR_KEY = 'yunxi.sidebar-width'
const SIDEBAR_DEFAULT = 260
const SIDEBAR_MIN = 200
const SIDEBAR_MAX = 480
const sidebarWidth = ref(SIDEBAR_DEFAULT)

// 启动时从 localStorage 恢复上次宽度(带边界保护)
try {
  const saved = localStorage.getItem(SIDEBAR_KEY)
  if (saved) {
    const n = Number(saved)
    if (Number.isFinite(n) && n >= SIDEBAR_MIN && n <= SIDEBAR_MAX) {
      sidebarWidth.value = n
    }
  }
} catch (_) { /* localStorage 不可用时静默回退默认值 */ }

const isResizing = ref(false)
const resizeHandleRef = ref(null)

const startResize = (e) => {
  // 仅响应鼠标左键,touchstart 直接走
  if (e.button !== undefined && e.button !== 0) return
  isResizing.value = true
  // 禁止文字选中,移动中光标保持 col-resize
  document.body.style.userSelect = 'none'
  document.body.style.cursor = 'col-resize'
  e.preventDefault()
}

const onResizeMove = (e) => {
  if (!isResizing.value) return
  const clientX = e.touches ? e.touches[0].clientX : e.clientX
  // 拖拽方向:鼠标越靠右,侧栏越宽
  const next = Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, clientX))
  sidebarWidth.value = next
}

const stopResize = () => {
  if (!isResizing.value) return
  isResizing.value = false
  document.body.style.userSelect = ''
  document.body.style.cursor = ''
  // 抬起时持久化,避免拖拽中频繁写盘
  try {
    localStorage.setItem(SIDEBAR_KEY, String(sidebarWidth.value))
  } catch (_) { /* 配额满 / 隐私模式 静默忽略 */ }
}

const resetSidebarWidth = () => {
  sidebarWidth.value = SIDEBAR_DEFAULT
  try {
    localStorage.removeItem(SIDEBAR_KEY)
  } catch (_) { /* ignore */ }
}

onMounted(() => {
  window.addEventListener('mousemove', onResizeMove)
  window.addEventListener('mouseup', stopResize)
  window.addEventListener('touchmove', onResizeMove, { passive: true })
  window.addEventListener('touchend', stopResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', onResizeMove)
  window.removeEventListener('mouseup', stopResize)
  window.removeEventListener('touchmove', onResizeMove)
  window.removeEventListener('touchend', stopResize)
  // 保险:组件卸载时清掉可能残留的全局样式
  document.body.style.userSelect = ''
  document.body.style.cursor = ''
})

const onSend = async () => {
  const text = inputText.value.trim()
  if (!text || isLoading.value) return
  inputText.value = ''
  try {
    await chatStore.sendMessage(text)
  } catch (e) {
    // sendMessage 内部已处理错误提示,这里只需确保输入不被吞
    inputText.value = text
  }
  await nextTick()
  scrollToBottom()
}

const onStop = () => chatStore.stop()

const scrollToBottom = () => {
  if (messagesContainer.value) {
    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight
  }
}

// P0-8: 切换用户时强制中断旧 SSE 并清空消息
watch(() => currentUser.value, async (newUser, oldUser) => {
  if (oldUser && newUser?.id !== oldUser.id) {
    chatStore.stop()
    chatStore.clearMessages()
    // 只有当新用户存在时才刷新会话列表;登出时(newUser=null)跳过,避免加载 guest 会话
    if (newUser?.id) {
      await chatStore.refreshSessionList()
    }
  }
})

// P2-FFF4: 去掉 deep:true,改监听 length 即可。
watch(
  () => chatStore.currentMessages.length,
  () => { nextTick(scrollToBottom) }
)
watch(
  () => {
    const arr = chatStore.currentMessages
    return arr.length ? arr[arr.length - 1]?.content?.length || 0 : 0
  },
  () => { nextTick(scrollToBottom) }
)

onMounted(async () => {
  await chatStore.initSession()
  await nextTick()
  scrollToBottom()
})
</script>

<template>
  <div
    class="chat-view"
    :style="{
      '--sidebar-width': sidebarWidth + 'px',
      '--sidebar-min-width': SIDEBAR_MIN + 'px',
      '--sidebar-max-width': SIDEBAR_MAX + 'px',
    }"
  >
    <!-- 会话侧栏(组件化版,5 个 layout 子组件都活起来) -->
    <SessionSidebar />

    <!-- 拖拽条:在 sidebar 和主区之间,4px 宽,鼠标变 col-resize -->
    <div
      ref="resizeHandleRef"
      class="resize-handle"
      :class="{ active: isResizing }"
      role="separator"
      aria-orientation="vertical"
      aria-label="拖拽以调整侧栏宽度,双击恢复默认宽度"
      tabindex="0"
      @mousedown="startResize"
      @touchstart="startResize"
      @dblclick="resetSidebarWidth"
      @keydown.enter.prevent="resetSidebarWidth"
      @keydown.space.prevent="resetSidebarWidth"
    ></div>

    <!-- 对话主区 -->
    <main class="main">
      <!-- P11: Tab 切换条 -->
      <div class="tab-bar">
        <button
          :class="['tab', activeTab === 'chat' ? 'tab-active' : '']"
          type="button"
          @click="activeTab = 'chat'"
        >对话</button>
        <button
          :class="['tab', activeTab === 't2sql' ? 'tab-active' : '']"
          type="button"
          @click="activeTab = 't2sql'"
        >Text-to-SQL</button>
      </div>

      <div v-if="activeTab === 'chat'" ref="messagesContainer" class="messages">
        <!-- P1-修复: 空状态占位,首次进入 / 切换新会话时给用户引导 -->
        <div v-if="currentMessages.length === 0 && !isLoading" class="empty-state">
          <div class="empty-mark" aria-hidden="true">
            <svg width="56" height="56" viewBox="0 0 56 56" fill="none">
              <circle cx="28" cy="28" r="24" fill="url(#emptyGrad)" opacity="0.18"/>
              <path d="M18 26C18 21.58 21.58 18 26 18H32C36.42 18 40 21.58 40 26V30C40 34.42 36.42 38 32 38H26L20 42V38C18.9 38 18 37.1 18 36V26Z"
                fill="url(#emptyGrad)"/>
              <defs>
                <linearGradient id="emptyGrad" x1="18" y1="18" x2="40" y2="42" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#0071e3"/>
                  <stop offset="1" stop-color="#5e5ce6"/>
                </linearGradient>
              </defs>
            </svg>
          </div>
          <h2 class="empty-title">用自然语言查询数据</h2>
          <p class="empty-hint">输入问题,系统自动生成 SQL 并返回结果</p>
          <ul class="empty-tips">
            <li>试试「查询销量最高的 10 个商品」</li>
            <li>试试「每个分类有多少商品?」</li>
            <li>试试「最近 7 天的新增用户数量」</li>
            <li>试试「价格超过 100 元的商品有哪些」</li>
          </ul>
        </div>
        <template v-for="m in currentMessages" :key="m._uiKey || m.id || `msg_${m.role}_${m.content?.slice(0, 20)}_${m.client_id || ''}`">
          <!-- 推理步骤状态条: 放在消息上方,类似 claude.ai -->
          <div v-if="m.role === 'trace_round'" class="trace-status-bar">
            <span class="trace-status-text">
              {{ m.title || `第 ${m.round} 轮推理` }}
              <span :class="['trace-status-badge', m.status]">{{ m.status === 'success' ? '✅ 成功' : m.status === 'error' ? '❌ 失败' : '⏳ 执行中' }}</span>
            </span>
            <span class="trace-status-summary">{{ m.summary || '步骤已记录' }}</span>
          </div>
          <MessageBubble
            v-if="m.role !== 'trace_round'"
            :message="m"
          />
        </template>
        <div v-if="isLoading" class="status-line">
          <span class="dot"></span>
          <span>正在生成回复…</span>
        </div>
      </div>

      <!-- 输入区 + 发送/停止按钮 -->
      <div v-if="activeTab === 'chat'" class="input-area glass-surface">
        <textarea
          v-model="inputText"
          class="chat-textarea"
          placeholder="输入数据查询问题… (Enter 发送,Shift+Enter 换行)"
          rows="3"
          spellcheck="false"
          @keydown.enter.exact.prevent="onSend"
        />
        <div class="actions">
          <button
            v-if="isLoading"
            class="action-btn action-stop"
            type="button"
            @click="onStop"
          >停止</button>
          <button
            v-else
            class="action-btn action-send"
            type="button"
            :disabled="!inputText.trim()"
            @click="onSend"
          >发送</button>
        </div>
      </div>

      <!-- P11: Text-to-SQL Tab 内容 -->
      <Text2SqlView v-else />
    </main>
  </div>
</template>

<style scoped>
.chat-view {
  display: flex;
  height: 100vh;
  background: var(--bg-primary);
  overflow: hidden;
}

/* P3-FF: 侧栏拖拽条 — 4px 透明热区,hover/active 时显示细线 */
.resize-handle {
  position: relative;
  width: 4px;
  flex-shrink: 0;
  cursor: col-resize;
  background: transparent;
  /* 8px 的命中区域(超出视觉宽度两倍)靠伪元素扩展,便于抓取 */
  margin-left: -2px;
  z-index: 2;
}

.resize-handle::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 50%;
  width: 1px;
  transform: translateX(-50%);
  background: transparent;
  transition: background 0.15s ease;
}

.resize-handle:hover::after,
.resize-handle.active::after,
.resize-handle:focus-visible::after {
  background: var(--accent);
}

.resize-handle:focus-visible {
  outline: none; /* 视觉指示交给 ::after 的 accent 高亮 */
}

@media (hover: none) {
  /* 触摸设备无 hover,加粗指示线让用户知道这里可拖 */
  .resize-handle::after { width: 2px; }
}

.main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--bg-primary);
}

/* P11: Tab 切换条 — Apple 风格毛玻璃 */
.tab-bar {
  display: flex;
  gap: 4px;
  padding: 10px 24px 0;
  background: var(--bg-primary);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}
.tab {
  appearance: none;
  background: transparent;
  border: none;
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 500;
  letter-spacing: -0.01em;
  color: var(--text-secondary);
  padding: 8px 16px;
  border-radius: 8px 8px 0 0;
  cursor: pointer;
  transition: all 0.18s ease;
  position: relative;
  margin-bottom: -1px; /* 让 active tab 覆盖 border-bottom */
}
.tab:hover:not(.tab-active) {
  color: var(--text-primary);
  background: var(--accent-light);
}
.tab-active {
  color: var(--accent);
  font-weight: 600;
}
.tab-active::after {
  content: '';
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: 0;
  height: 2px;
  background: var(--accent);
  border-radius: 2px 2px 0 0;
}

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 24px 24px 16px;  /* 改:左右内边距,不再用 max-width 限宽 */
  width: 100%;
}

/* 推理步骤状态条 - 放在消息上方,类似 claude.ai */
.trace-status-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  margin: 8px 0 4px;
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-secondary);
  border: 1px solid var(--border);
  border-radius: 8px;
  width: fit-content;
  max-width: 100%;
  flex-wrap: wrap;
}

.trace-status-bar + .msg-row .bubble-bot {
  margin-top: 4px;
}

.trace-status-text {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
  flex-shrink: 0;
}

.trace-status-badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 400;
  white-space: nowrap;
}

.trace-status-badge.success {
  background: rgba(52, 199, 89, 0.1);
  color: var(--brand-success);
}

.trace-status-badge.error {
  background: rgba(255, 59, 48, 0.1);
  color: var(--brand-danger);
}

.trace-status-badge.running {
  background: rgba(0, 113, 227, 0.1);
  color: var(--accent);
}

.trace-status-summary {
  color: var(--text-tertiary);
  font-size: 11px;
}

/* 空状态 — Apple 风格渐变图标 */
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  text-align: center;
  color: var(--text-secondary);
  padding: 32px 16px;
}

.empty-mark {
  margin-bottom: 18px;
  filter: drop-shadow(0 4px 12px rgba(0, 113, 227, 0.18));
}

.empty-title {
  font-size: 22px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 8px;
  letter-spacing: -0.02em;
}

.empty-hint {
  font-size: 14px;
  color: var(--text-secondary);
  margin: 0 0 28px;
  letter-spacing: -0.01em;
}

.empty-tips {
  list-style: none;
  padding: 14px 20px;
  margin: 0;
  font-size: 13px;
  line-height: 2;
  color: var(--text-tertiary);
  background: rgba(255, 255, 255, 0.65);
  border: 1px solid var(--border);
  border-radius: 14px;
  letter-spacing: -0.01em;
}

.empty-tips li::before {
  content: '·';
  margin-right: 8px;
  color: var(--accent);
  font-weight: bold;
}

.status-line {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-secondary);
  font-size: 13px;
  padding: 8px 0;
}

.status-line .dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent);
  animation: pulse 1.2s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 0.4; }
  50% { opacity: 1; }
}

/* 输入区 — Apple 风格毛玻璃 + 圆角 */
.input-area {
  border-top: 1px solid var(--border);
  padding: 14px 24px 18px;
  display: flex;
  align-items: flex-end;
  gap: 12px;
  width: 100%;
}

.chat-textarea {
  flex: 1;
  appearance: none;
  border: 1px solid var(--border-strong);
  border-radius: 14px;
  padding: 12px 14px;
  font-family: inherit;
  font-size: 14.5px;
  line-height: 1.5;
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.85);
  resize: none;
  outline: none;
  transition: all 0.18s ease;
  letter-spacing: -0.01em;
  max-height: 180px;
  min-height: 48px;
}

.chat-textarea:hover {
  border-color: rgba(0, 0, 0, 0.18);
}

.chat-textarea:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 4px rgba(0, 113, 227, 0.14);
  background: #fff;
}

.chat-textarea::placeholder {
  color: var(--text-tertiary);
}

.actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.action-btn {
  appearance: none;
  border: none;
  border-radius: 12px;
  padding: 0 22px;
  height: 44px;
  font-family: inherit;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
  cursor: pointer;
  transition: all 0.18s ease;
}

.action-send {
  background: linear-gradient(135deg, #0071e3 0%, #005bb5 100%);
  color: #fff;
  box-shadow: 0 4px 14px rgba(0, 113, 227, 0.32);
}

.action-send:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 6px 20px rgba(0, 113, 227, 0.4);
}

.action-send:active:not(:disabled) {
  transform: translateY(0);
}

.action-send:disabled {
  opacity: 0.4;
  cursor: not-allowed;
  box-shadow: none;
}

.action-stop {
  background: var(--bg-secondary);
  color: var(--brand-danger);
  border: 1px solid var(--border-strong);
}

.action-stop:hover {
  background: var(--danger-bg);
  border-color: var(--brand-danger);
}
</style>
