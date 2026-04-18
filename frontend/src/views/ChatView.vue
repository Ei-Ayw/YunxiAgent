<!--
  视图: ChatView.vue
  
  功能描述: 对话主界面 (Phase 4 Premium Light).
  继承了多会话侧边栏与高亮渐变设计。
-->
<script setup>
import { ref, watch, nextTick, onMounted } from 'vue'
import { Selection, SemiSelect } from '@element-plus/icons-vue'
import { useChatStore } from '../stores/chatStore'
import MessageBubble from '../components/chat/MessageBubble.vue'
import SessionSidebar from '../components/layout/SessionSidebar.vue'

const chatStore = useChatStore()
const userInput = ref('')
const scrollbarRef = ref(null)

onMounted(async () => {
  await chatStore.initSession()
})

const handleSend = () => {
  if (!userInput.value.trim() || chatStore.isLoading) return
  const msg = userInput.value
  userInput.value = ''

  chatStore.sendMessage(msg).then(() => {
    scrollToBottom()
  })
  scrollToBottom()
}

watch(
  () => chatStore.currentMessages,
  () => {
    nextTick(() => scrollToBottom())
  },
  { deep: true }
)

const scrollToBottom = () => {
  setTimeout(() => {
    if (scrollbarRef.value) {
      scrollbarRef.value.setScrollTop(999999)
    }
  }, 50)
}
</script>

<template>
  <el-container class="app-layout">
    <!-- 左侧会话管理 -->
    <el-aside width="280px" class="layout-aside">
      <SessionSidebar />
    </el-aside>

    <el-container class="layout-main">
      <!-- 顶部 Header -->
      <el-header class="main-header">
        <div class="header-left">
          <span class="model-tag">ZhiPu GLM-4.7-Flash</span>
        </div>
        <div class="header-right">
          <el-badge is-dot type="success">实时在线</el-badge>
        </div>
      </el-header>

      <!-- 聊天主要滚动区 -->
      <el-main class="chat-viewport">
        <el-scrollbar ref="scrollbarRef">
          <div class="chat-content">
            <!-- 空状态 -->
            <transition name="fade">
              <div v-if="chatStore.currentMessages.length === 0" class="empty-state">
                <h1 class="bg-gradient-text">有什么我可以帮您的？</h1>
                <p>为您提供专业、精准、具备执行能力的 Agent 支持</p>
                <div class="quick-starts">
                  <el-tag round plain @click="userInput='帮我查查现在的时间'">查询时间</el-tag>
                  <el-tag round plain @click="userInput='列出当前目录文件'">项目概览</el-tag>
                </div>
              </div>
            </transition>

            <!-- 消息气泡 -->
            <MessageBubble
              v-for="(msg, index) in chatStore.currentMessages"
              :key="index"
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

      <!-- 底部输入区 -->
      <el-footer class="main-footer">
        <div class="input-container premium-card">
          <el-input
            v-model="userInput"
            type="textarea"
            :autosize="{ minRows: 1, maxRows: 8 }"
            placeholder="输入指令，Shift + Enter 换行"
            @keydown.enter.prevent.exact="handleSend"
            resize="none"
          />
          <div class="input-actions">
            <div class="left-tools">
              <!-- 此处可放置附件/语音图标，暂留空 -->
            </div>
            <el-button 
              type="primary" 
              round 
              class="send-btn"
              :loading="chatStore.isLoading"
              @click="handleSend"
            >
              发送
            </el-button>
          </div>
        </div>
        <div class="footer-hint">YunxiAgent 可能会产生错误，请核实重要信息。</div>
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
}

.layout-main {
  background-color: var(--bg-primary);
  display: flex;
  flex-direction: column;
}

.main-header {
  height: 60px;
  background-color: rgba(255, 255, 255, 0.8);
  backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border-color);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 40px;
}

.model-tag {
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--brand-primary);
}

.chat-viewport {
  flex: 1;
  padding: 0;
}

.chat-content {
  padding: 40px 15% 20px 15%;
  min-height: 100%;
}

.empty-state {
  height: 60vh;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
}

.empty-state h1 {
  font-size: 2.2rem;
  margin-bottom: 16px;
}

.empty-state p {
  color: var(--text-secondary);
  margin-bottom: 32px;
}

.quick-starts {
  display: flex;
  gap: 12px;
}

.quick-starts .el-tag {
  cursor: pointer;
  transition: all 0.2s;
}

.quick-starts .el-tag:hover {
  border-color: var(--brand-primary);
  color: var(--brand-primary);
}

.main-footer {
  height: auto;
  padding: 0 15% 32px 15%;
}

.input-container {
  padding: 12px 16px;
  background: #fff;
}

.input-container :deep(.el-textarea__inner) {
  box-shadow: none;
  border: none;
  font-size: 1.05rem;
  padding: 8px 0;
  background: transparent;
}

.input-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 8px;
}

.send-btn {
  padding: 10px 24px;
}

.footer-hint {
  text-align: center;
  font-size: 0.75rem;
  color: var(--text-tertiary);
  margin-top: 12px;
}

/* 动画 */
.fade-enter-active, .fade-leave-active {
  transition: opacity 0.3s;
}
.fade-enter-from, .fade-leave-to {
  opacity: 0;
}
</style>
