<!--
  组件: MessageBubble.vue

  功能描述: 单条对话消息气泡组件。
  适配 Phase 3: 增加工具调用执行状态的中间展示。
-->
<script setup>
import { computed } from 'vue'
import { User, Cpu, Loading } from '@element-plus/icons-vue'

const props = defineProps({
  /** 消息对象 */
  message: {
    type: Object,
    required: true,
  },
  /** 是否正在打字 */
  isTyping: {
    type: Boolean,
    default: false,
  },
  /** 当前执行状态 (针对工具调用) */
  status: {
    type: String,
    default: '',
  },
})

const isUser = computed(() => props.message.role === 'user')
</script>

<template>
  <div class="message-wrapper" :class="{ 'is-user': isUser }">
    <div class="avatar-col">
      <el-avatar
        :icon="isUser ? User : Cpu"
        :class="isUser ? 'user-avatar' : 'agent-avatar'"
      />
    </div>

    <div class="content-col">
      <div
        class="bubble glass-panel"
        :class="{ 'user-bubble': isUser, 'agent-bubble': !isUser }"
      >
        <!-- 核心逻辑: 如果有执行状态且内容为空，优先显示状态 -->
        <template v-if="status && !message.content">
          <div class="status-box">
            <el-icon class="is-loading"><Loading /></el-icon>
            <span class="status-text">{{ status }}</span>
          </div>
        </template>

        <!-- 正常内容展示 -->
        <template v-else-if="!message.content && isTyping && !status">
          <div class="typing-indicator">
            <span></span><span></span><span></span>
          </div>
        </template>

        <template v-else>
          <!-- 即使有内容，如果当前还在执行工具，可以在底部温和提示 -->
          <div
            class="markdown-body"
            v-html="message.content.replace(/\n/g, '<br>')"
          ></div>
          <span v-if="isTyping" class="cursor-blink">|</span>
          
          <div v-if="status" class="mini-status-hint">
            <el-icon class="is-loading"><Loading /></el-icon>
            {{ status }}
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.message-wrapper {
  display: flex;
  gap: 16px;
  margin-bottom: 8px;
}

.is-user {
  flex-direction: row-reverse;
}

.avatar-col {
  flex-shrink: 0;
}

.user-avatar {
  background: linear-gradient(135deg, #6e8efb, #a777e3);
}

.agent-avatar {
  background: linear-gradient(135deg, #f2709c, #ff9472);
}

.content-col {
  max-width: 80%;
  display: flex;
  flex-direction: column;
}

.is-user .content-col {
  align-items: flex-end;
}

.bubble {
  padding: 16px 20px;
  border-radius: 12px;
  font-size: 1rem;
  line-height: 1.6;
  color: #eeeeee;
  word-wrap: break-word;
  position: relative;
}

.user-bubble {
  background: rgba(64, 158, 255, 0.15);
  border: 1px solid rgba(64, 158, 255, 0.3);
  border-top-right-radius: 2px;
}

.agent-bubble {
  border-top-left-radius: 2px;
}

/* ===== 状态展示样式 ===== */
.status-box {
  display: flex;
  items-center: center;
  gap: 8px;
  color: #409eff;
  font-style: italic;
  font-size: 0.9rem;
}

.status-text {
  animation: pulse 1.5s infinite;
}

.mini-status-hint {
  margin-top: 12px;
  padding-top: 8px;
  border-top: 1px dashed rgba(255, 255, 255, 0.1);
  font-size: 0.8rem;
  color: #409eff;
  display: flex;
  align-items: center;
  gap: 4px;
}

@keyframes pulse {
  0% { opacity: 0.6; }
  50% { opacity: 1; }
  100% { opacity: 0.6; }
}

.markdown-body {
  display: inline;
  text-align: left;
}

.cursor-blink {
  display: inline-block;
  width: 6px;
  animation: blink 1s step-end infinite;
}

@keyframes blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}

.typing-indicator span {
  display: inline-block;
  width: 6px;
  height: 6px;
  background-color: #eee;
  border-radius: 50%;
  margin: 0 3px;
  animation: bounce 1.4s infinite ease-in-out both;
}

.typing-indicator span:nth-child(1) { animation-delay: -0.32s; }
.typing-indicator span:nth-child(2) { animation-delay: -0.16s; }

@keyframes bounce {
  0%, 80%, 100% { transform: scale(0); }
  40% { transform: scale(1); }
}
</style>
