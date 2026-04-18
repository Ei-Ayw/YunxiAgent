<!--
  组件: MessageBubble.vue

  功能描述: 单条对话消息气泡组件。
  根据消息角色（用户/助手）自动切换布局方向和视觉风格，
  支持打字机光标闪烁效果和 AI 思考中的波浪加载动画。
-->
<script setup>
import { computed } from 'vue'
import { User, Cpu } from '@element-plus/icons-vue'

const props = defineProps({
  /** 消息对象，包含 role ('user'|'assistant') 和 content 字段 */
  message: {
    type: Object,
    required: true,
  },
  /** 是否处于打字机输出状态（仅对最后一条助手消息生效） */
  isTyping: {
    type: Boolean,
    default: false,
  },
})

/** 判断当前消息是否为用户发送 */
const isUser = computed(() => props.message.role === 'user')
</script>

<template>
  <div class="message-wrapper" :class="{ 'is-user': isUser }">
    <!-- 头像列 -->
    <div class="avatar-col">
      <el-avatar
        :icon="isUser ? User : Cpu"
        :class="isUser ? 'user-avatar' : 'agent-avatar'"
      />
    </div>

    <!-- 内容列 -->
    <div class="content-col">
      <!-- 玻璃态气泡容器 -->
      <div
        class="bubble glass-panel"
        :class="{ 'user-bubble': isUser, 'agent-bubble': !isUser }"
      >
        <!-- 状态一: AI 正在思考但尚未产出任何内容 → 显示波浪动画 -->
        <template v-if="!message.content && isTyping">
          <div class="typing-indicator">
            <span></span><span></span><span></span>
          </div>
        </template>

        <!-- 状态二: 正常显示消息内容 -->
        <template v-else>
          <div
            class="markdown-body"
            v-html="message.content.replace(/\n/g, '<br>')"
          ></div>
          <!-- 打字机光标: 仅在 AI 正在输出时显示 -->
          <span v-if="isTyping" class="cursor-blink">|</span>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* ===== 消息布局 ===== */
.message-wrapper {
  display: flex;
  gap: 16px;
  margin-bottom: 8px;
}

/* 用户消息: 头像在右侧 */
.is-user {
  flex-direction: row-reverse;
}

.avatar-col {
  flex-shrink: 0;
}

/* ===== 头像渐变 ===== */
.user-avatar {
  background: linear-gradient(135deg, #6e8efb, #a777e3);
}

.agent-avatar {
  background: linear-gradient(135deg, #f2709c, #ff9472);
}

/* ===== 内容区 ===== */
.content-col {
  max-width: 80%;
  display: flex;
  flex-direction: column;
}

.is-user .content-col {
  align-items: flex-end;
}

/* ===== 气泡样式 ===== */
.bubble {
  padding: 16px 20px;
  border-radius: 12px;
  font-size: 1rem;
  line-height: 1.6;
  color: #eeeeee;
  word-wrap: break-word;
}

.user-bubble {
  background: rgba(64, 158, 255, 0.15);
  border: 1px solid rgba(64, 158, 255, 0.3);
  border-top-right-radius: 2px;
}

.agent-bubble {
  border-top-left-radius: 2px;
}

.markdown-body {
  display: inline;
  text-align: left;
}

/* ===== 打字机光标闪烁 ===== */
.cursor-blink {
  display: inline-block;
  width: 6px;
  animation: blink 1s step-end infinite;
}

@keyframes blink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0;
  }
}

/* ===== 思考中波浪动画 ===== */
.typing-indicator span {
  display: inline-block;
  width: 6px;
  height: 6px;
  background-color: #eee;
  border-radius: 50%;
  margin: 0 3px;
  animation: bounce 1.4s infinite ease-in-out both;
}

.typing-indicator span:nth-child(1) {
  animation-delay: -0.32s;
}

.typing-indicator span:nth-child(2) {
  animation-delay: -0.16s;
}

@keyframes bounce {
  0%,
  80%,
  100% {
    transform: scale(0);
  }
  40% {
    transform: scale(1);
  }
}
</style>
