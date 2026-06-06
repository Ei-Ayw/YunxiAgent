<script setup>
/**
 * 视图: ChatView.vue
 *
 * 功能描述: 主对话页,包含会话侧栏、消息列表、输入区。
 * P0-4 修复: 发送中显示"停止"按钮(点击触发 chatStore.stop())。
 * P0-8 修复: 监听 currentUser 切换,旧用户中断 SSE + 清空消息。
 */
import { ref, watch, nextTick, onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import { useUserStore } from '../stores/userStore'
import { useChatStore } from '../stores/chatStore'
import MessageBubble from '../components/chat/MessageBubble.vue'

const userStore = useUserStore()
const chatStore = useChatStore()
const { currentUser } = storeToRefs(userStore)
const { currentMessages, isLoading, currentSessionId, sessionList } = storeToRefs(chatStore)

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

const onStop = () => {
  chatStore.stop()
}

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
    // 重新加载新用户的会话列表
    await chatStore.refreshSessionList(newUser?.id)
  }
})

// P2-FFF4: 去掉 deep:true,改监听 length 即可。
// 旧实现 deep:true 在长消息 + 流式时,每个 token 都触发 deep walk,长对话会卡顿。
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
    <!-- 会话侧栏 -->
    <aside class="sidebar">
      <div class="sidebar-header">
        <span>会话列表</span>
        <el-button size="small" type="primary" @click="chatStore.newSession()">+ 新建</el-button>
      </div>
      <ul class="session-list">
        <li
          v-for="s in sessionList"
          :key="s.id"
          :class="{ active: s.id === currentSessionId }"
          @click="chatStore.switchSession(s.id)"
        >
          <span class="title">{{ s.title || '新会话' }}</span>
          <el-button
            size="small"
            type="danger"
            text
            @click.stop="chatStore.removeSession(s.id)"
          >删</el-button>
        </li>
      </ul>
    </aside>

    <!-- 对话主区 -->
    <main class="main">
      <div ref="messagesContainer" class="messages">
        <!-- P1-修复: 空状态占位,首次进入 / 切换新会话时给用户引导 -->
        <div v-if="currentMessages.length === 0 && !isLoading" class="empty-state">
          <div class="empty-icon" aria-hidden="true">💬</div>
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
      <div class="input-area">
        <el-input
          v-model="inputText"
          type="textarea"
          :rows="3"
          :input-style="{ autocomplete: 'off', spellcheck: 'false' }"
          placeholder="请输入消息,Enter 发送 / Shift+Enter 换行"
          @keydown.enter.exact.prevent="onSend"
        />
        <div class="actions">
          <el-button
            v-if="isLoading"
            type="warning"
            @click="onStop"
          >停止</el-button>
          <el-button
            v-else
            type="primary"
            :disabled="!inputText.trim()"
            @click="onSend"
          >发送</el-button>
        </div>
      </div>
    </main>
  </div>
</template>

<style scoped>
.chat-view {
  display: flex;
  height: 100vh;
  background: var(--bg-secondary);
}
.sidebar {
  width: 260px;
  background: #fff;
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
}
.sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  font-weight: 600;
}
.session-list {
  list-style: none;
  margin: 0;
  padding: 8px 0;
  overflow-y: auto;
  flex: 1;
}
.session-list li {
  padding: 8px 16px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.session-list li:hover {
  background: var(--bg-hover, #f5f5f5);
}
.session-list li.active {
  background: rgba(0, 113, 227, 0.08);
  color: var(--accent);
}
.main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.messages {
  flex: 1;
  overflow-y: auto;
  padding: 20px 32px;
}
/* P1-修复: 空状态占位 */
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
.empty-icon {
  font-size: 56px;
  margin-bottom: 16px;
  opacity: 0.6;
}
.empty-title {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 8px 0;
}
.empty-hint {
  font-size: 14px;
  color: var(--text-secondary);
  margin: 0 0 24px 0;
}
.empty-tips {
  list-style: none;
  padding: 0;
  margin: 0;
  font-size: 13px;
  line-height: 1.8;
  color: var(--text-tertiary);
}
.empty-tips li::before {
  content: '·';
  margin-right: 8px;
  color: var(--primary-color);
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
.input-area {
  border-top: 1px solid var(--border);
  background: #fff;
  padding: 12px 20px;
  display: flex;
  align-items: flex-end;
  gap: 12px;
}
.input-area .actions {
  display: flex;
  gap: 8px;
}
</style>
