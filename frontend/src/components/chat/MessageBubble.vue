<!--
  组件: MessageBubble.vue
  
  功能描述: 支持 Markdown 渲染与工具持久化显示的对话气泡。
  适配 Phase 4: 白色调 UI 与结果卡片展示。
-->
<script setup>
import { computed, onMounted } from 'vue'
import prism from 'highlight.js'
import 'highlight.js/styles/github.css'
import MarkdownIt from 'markdown-it'
import { Loading, Monitor } from '@element-plus/icons-vue'

const props = defineProps({
  message: { type: Object, required: true },
  isTyping: { type: Boolean, default: false },
  status: { type: String, default: '' },
})

// 初始化 Markdown 解析器
const md = new MarkdownIt({
  html: true,
  linkify: true,
  typographer: true,
  highlight: (str, lang) => {
    if (lang && prism.getLanguage(lang)) {
      try {
        return prism.highlight(str, { language: lang }).value
      } catch (__) {}
    }
    return '' // 使用默认转义
  }
})

const isUser = computed(() => props.message.role === 'user')
const isTool = computed(() => props.message.role === 'tool')

/**
 * 渲染 Markdown 内容
 */
const renderedContent = computed(() => {
  if (!props.message.content) return ''
  return md.render(props.message.content)
})
</script>

<template>
  <div class="message-wrapper" :class="{ 'is-user': isUser, 'is-tool-msg': isTool }">
    <div class="avatar-col" v-if="!isTool">
      <div class="avatar-box" :class="isUser ? 'user-bg' : 'bot-bg'">
        <img v-if="isUser" src="../../assets/icons/user.svg" alt="U" />
        <img v-else src="../../assets/icons/bot.svg" alt="B" />
      </div>
    </div>

    <div class="content-col">
      <!-- 正常文本消息 -->
      <div 
        v-if="!isTool" 
        class="bubble" 
        :class="isUser ? 'user-bubble' : 'bot-bubble'"
      >
        <div v-if="status && !message.content" class="status-indicator">
          <el-icon class="is-loading"><Loading /></el-icon>
          <span>{{ status }}</span>
        </div>
        
        <div 
          v-else 
          class="markdown-body" 
          v-html="renderedContent"
        ></div>

        <div v-if="status && message.content" class="status-mini">
          <el-icon class="is-loading"><Loading /></el-icon>
          {{ status }}
        </div>
        
        <span v-if="isTyping" class="cursor">|</span>
      </div>

      <!-- 工具执行结果卡片 (Tool Persistent View) -->
      <div v-else class="tool-result-card">
        <div class="card-header">
          <el-icon><Monitor /></el-icon>
          <span>工具执行结果 (ID: {{ message.tool_call_id?.slice(0,8) }})</span>
        </div>
        <div class="card-body">
          <pre><code>{{ message.content }}</code></pre>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.message-wrapper {
  display: flex;
  gap: 12px;
  margin-bottom: 24px;
}

.is-user {
  flex-direction: row-reverse;
}

.is-tool-msg {
  padding-left: 52px; /* 与机器人对齐 */
}

.avatar-col {
  flex-shrink: 0;
}

.avatar-box {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: var(--shadow-soft);
}

.avatar-box img {
  width: 24px;
  height: 24px;
}

.user-bg { background-color: #f0f2f5; }
.bot-bg { background: linear-gradient(135deg, #409eff 0%, #a777e3 100%); }

.content-col {
  max-width: 85%;
}

.bubble {
  padding: 12px 16px;
  border-radius: 16px;
  font-size: 1rem;
  line-height: 1.6;
}

.user-bubble {
  background-color: var(--brand-primary);
  color: #ffffff;
  border-bottom-right-radius: 2px;
}

.bot-bubble {
  background-color: var(--bg-secondary);
  color: var(--text-primary);
  border: 1px solid var(--border-color);
  box-shadow: var(--shadow-soft);
  border-bottom-left-radius: 2px;
}

/* 状态展示 */
.status-indicator {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--brand-primary);
  font-style: italic;
  font-size: 0.9rem;
}

.status-mini {
  margin-top: 10px;
  font-size: 0.8rem;
  color: var(--brand-primary);
  border-top: 1px dashed var(--border-color);
  padding-top: 8px;
}

/* 工具结果卡片 */
.tool-result-card {
  background-color: #f8f9fb;
  border: 1px solid var(--border-color);
  border-radius: 8px;
  overflow: hidden;
  margin-top: -12px; /* 紧跟在思考后面 */
  border-left: 4px solid var(--brand-primary);
}

.card-header {
  padding: 8px 12px;
  background-color: #f0f2f5;
  font-size: 0.75rem;
  color: var(--text-secondary);
  display: flex;
  align-items: center;
  gap: 6px;
}

.card-body {
  padding: 12px;
}

.card-body pre {
  margin: 0;
  font-size: 0.85rem;
  white-space: pre-wrap;
  color: #444;
}

.cursor {
  display: inline-block;
  width: 2px;
  height: 1.2rem;
  background-color: currentColor;
  margin-left: 2px;
  animation: blink 1s step-end infinite;
}

@keyframes blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}
</style>
