<!--
  视图: ChatView.vue

  功能描述: 主对话页。SessionSidebar(用户/会话/设置/Skill)+ 对话主区。
  P0-4 修复: 发送中显示"停止"按钮(点击触发 chatStore.stop())。
  P0-8 修复: 监听 currentUser 切换,旧用户中断 SSE + 清空消息。
  v2 重构: 把 inline 简化版侧栏换成 SessionSidebar 组件,
            一次性激活 5 个 layout 组件 + 我刚改的 UserSwitcher 登出。
-->
<script setup>
import { ref, watch, nextTick, onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import { useUserStore } from '../stores/userStore'
import { useChatStore } from '../stores/chatStore'
import MessageBubble from '../components/chat/MessageBubble.vue'
import SessionSidebar from '../components/layout/SessionSidebar.vue'

const userStore = useUserStore()
const chatStore = useChatStore()
const { currentUser } = storeToRefs(userStore)
const { currentMessages, isLoading } = storeToRefs(chatStore)

const inputText = ref('')
const messagesContainer = ref(null)

const onSend = async () => {
  const text = inputText.value.trim()
  if (!text || isLoading.value) return
  inputText.value = ''
  await chatStore.sendMessage(text)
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
    await chatStore.refreshSessionList(newUser?.id)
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
  <div class="chat-view">
    <!-- 会话侧栏(组件化版,5 个 layout 子组件都活起来) -->
    <SessionSidebar />

    <!-- 对话主区 -->
    <main class="main">
      <div ref="messagesContainer" class="messages">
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
          <h2 class="empty-title">开始一段新对话</h2>
          <p class="empty-hint">在下方输入消息,Enter 发送 / Shift+Enter 换行</p>
          <ul class="empty-tips">
            <li>试试问技术问题、写代码、查资料</li>
            <li>AI 会主动调用工具帮你搜索 / 检索历史</li>
            <li>左侧可随时切换历史会话</li>
          </ul>
        </div>
        <MessageBubble
          v-for="m in currentMessages"
          :key="m._uiKey"
          :message="m"
        />
        <div v-if="isLoading" class="status-line">
          <span class="dot"></span>
          <span>正在生成回复…</span>
        </div>
      </div>

      <!-- 输入区 + 发送/停止按钮 -->
      <div class="input-area glass-surface">
        <textarea
          v-model="inputText"
          class="chat-textarea"
          placeholder="问点什么吧… (Enter 发送,Shift+Enter 换行)"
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

.main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--bg-primary);
}

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 24px 0 16px;
  max-width: 880px;
  width: 100%;
  margin: 0 auto;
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
  max-width: 880px;
  width: 100%;
  margin: 0 auto;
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
