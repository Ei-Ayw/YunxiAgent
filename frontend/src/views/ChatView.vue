<!--
  视图: ChatView.vue

  功能描述: 对话主界面。
  包含左侧会话管理侧边栏、顶部状态栏、中部消息滚动列表、底部多行输入框。
  所有对话状态由 Pinia chatStore 统一管理，本组件仅负责视图呈现与用户交互。
-->
<script setup>
import { ref, watch, nextTick, onMounted } from 'vue'
import { Microphone, Setting, ChatDotRound } from '@element-plus/icons-vue'
import { useChatStore } from '../stores/chatStore'
import MessageBubble from '../components/chat/MessageBubble.vue'

const chatStore = useChatStore()
const userInput = ref('')
const scrollbarRef = ref(null)

/**
 * 组件挂载时自动初始化会话
 * 向后端请求分配 session_id，确保首次对话即可正常工作
 */
onMounted(async () => {
  await chatStore.initSession()
})

/**
 * 发送消息处理函数
 * 由回车键或发送按钮触发
 */
const handleSend = () => {
  if (!userInput.value.trim() || chatStore.isLoading) return
  const msg = userInput.value
  userInput.value = ''

  // 将业务逻辑委托给 Pinia Store 处理
  chatStore.sendMessage(msg).then(() => {
    scrollToBottom()
  })
  // 用户发送后立即滚动一次
  scrollToBottom()
}

/**
 * 创建全新会话
 */
const handleNewSession = async () => {
  await chatStore.newSession()
}

// 监听消息列表变化，自动滚动到底部（确保打字机效果始终可见）
watch(
  () => chatStore.currentMessages,
  () => {
    nextTick(() => scrollToBottom())
  },
  { deep: true }
)

/**
 * 将聊天滚动区域滚到底部
 */
const scrollToBottom = () => {
  setTimeout(() => {
    if (scrollbarRef.value) {
      scrollbarRef.value.setScrollTop(999999)
    }
  }, 50)
}
</script>

<template>
  <el-container class="app-container">
    <!-- ===== 左侧边栏: 会话管理与功能导航 ===== -->
    <el-aside width="260px" class="glass-panel sidebar">
      <div class="logo-box">
        <h2 class="bg-gradient-text">YunxiAgent</h2>
        <el-tag
          type="primary"
          size="small"
          effect="dark"
          color="rgba(64,158,255,0.2)"
          style="border: 1px solid #409eff"
        >
          Enterprise
        </el-tag>
      </div>

      <el-menu
        default-active="1"
        class="custom-menu"
        background-color="transparent"
        text-color="#eee"
        active-text-color="#409eff"
      >
        <el-menu-item index="1" @click="handleNewSession">
          <el-icon><ChatDotRound /></el-icon>
          <span>全新会话</span>
        </el-menu-item>
        <el-menu-item index="2" disabled>
          <el-icon><Setting /></el-icon>
          <span>知识库中心 (规划中)</span>
        </el-menu-item>
        <el-menu-item index="3" disabled>
          <el-icon><Microphone /></el-icon>
          <span>语音模式 (规划中)</span>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <!-- ===== 右侧主展示区 ===== -->
    <el-container>
      <!-- 顶部状态栏 -->
      <el-header class="glass-panel main-header">
        <div class="header-content">
          <span>
            当前模型:
            <strong style="color: #409eff">ZhiPu GLM-4.7-Flash</strong>
          </span>
          <el-badge is-dot class="status-indicator" type="success">
            实时在线
          </el-badge>
        </div>
      </el-header>

      <!-- 聊天消息滚动区域 -->
      <el-main class="chat-main">
        <el-scrollbar ref="scrollbarRef" always>
          <div class="chat-history-list">
            <!-- 空状态: 无历史消息时的引导提示 -->
            <template v-if="chatStore.currentMessages.length === 0">
              <div class="empty-state">
                <h2>有何吩咐？</h2>
                <p>
                  我可以写代码、规划架构、或是连接外部 API 提供决策支持。
                </p>
              </div>
            </template>

            <!-- 消息气泡列表 -->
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

      <!-- ===== 底部输入区 ===== -->
      <el-footer class="chat-footer">
        <div class="input-wrapper glass-panel">
          <el-input
            v-model="userInput"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 6 }"
            placeholder="输入您的指令，回车发送，Shift + Enter 换行"
            @keydown.enter.prevent.exact="handleSend"
            resize="none"
          />
          <div class="action-bar">
            <el-tooltip content="语音输入暂未开放" placement="top">
              <el-button circle plain color="#333" :icon="Microphone" />
            </el-tooltip>
            <el-button
              type="primary"
              color="#409eff"
              round
              @click="handleSend"
              :loading="chatStore.isLoading"
              class="send-btn"
            >
              {{ chatStore.isLoading ? '执行中...' : '发送指令' }}
            </el-button>
          </div>
        </div>
      </el-footer>
    </el-container>
  </el-container>
</template>

<style scoped>
/* ===== 全局容器 ===== */
.app-container {
  height: 100vh;
}

/* ===== Logo 渐变文字 ===== */
.bg-gradient-text {
  background: -webkit-linear-gradient(315deg, #42d392 25%, #647eff);
  background-clip: text;
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  margin-right: 8px;
}

/* ===== 侧边栏 ===== */
.sidebar {
  border-right: 1px solid rgba(255, 255, 255, 0.05);
  display: flex;
  flex-direction: column;
}

.logo-box {
  padding: 24px 20px;
  display: flex;
  align-items: center;
}

.custom-menu {
  border-right: none;
}

.custom-menu .el-menu-item:hover {
  background-color: rgba(255, 255, 255, 0.05) !important;
  border-radius: 8px;
}

/* ===== 顶部状态栏 ===== */
.main-header {
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 32px;
}

.header-content {
  width: 100%;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 0.9rem;
  color: #a0a0a0;
}

/* ===== 聊天主区域 ===== */
.chat-main {
  /* 径向渐变背景，制造高级空间感 */
  background: radial-gradient(
    circle at 50% -20%,
    rgba(35, 35, 40, 1) 0%,
    rgba(18, 18, 18, 1) 80%
  );
  padding: 0;
}

.chat-history-list {
  padding: 24px 15%;
  min-height: 100%;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

/* ===== 空状态引导 ===== */
.empty-state {
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  height: 40vh;
  color: #777;
}

.empty-state h2 {
  color: #ddd;
  font-weight: 400;
}

/* ===== 底部输入区 ===== */
.chat-footer {
  height: auto;
  padding: 24px 15%;
  background: transparent;
}

.input-wrapper {
  background: rgba(30, 30, 30, 0.6) !important;
  border-radius: 16px;
  padding: 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 深度穿透 Element Plus 文本域样式，使其融入暗色主题 */
.input-wrapper :deep(.el-textarea__inner) {
  background: transparent;
  border: none;
  box-shadow: none;
  color: #eee;
  font-size: 1rem;
  padding: 0;
}

.input-wrapper :deep(.el-textarea__inner:focus) {
  box-shadow: none;
}

/* ===== 操作栏 ===== */
.action-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.send-btn {
  font-weight: bold;
  padding: 12px 24px;
}
</style>
