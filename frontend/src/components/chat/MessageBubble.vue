<script setup>
import { computed } from 'vue'
import prism from 'highlight.js'
import 'highlight.js/styles/github.css'
import MarkdownIt from 'markdown-it'
import { Loading, Monitor } from '@element-plus/icons-vue'

const props = defineProps({
  message: { type: Object, required: true },
  isTyping: { type: Boolean, default: false },
  status: { type: String, default: '' },
})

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
    return ''
  }
})

const isUser = computed(() => props.message.role === 'user')
const isTool = computed(() => props.message.role === 'tool')
const renderedContent = computed(() => {
  if (!props.message.content) return ''
  return md.render(props.message.content)
})
</script>

<template>
  <div class="msg-row" :class="{ 'row-user': isUser, 'row-tool': isTool }">

    <!-- Avatar -->
    <div v-if="!isTool" class="avatar" :class="isUser ? 'avatar-user' : 'avatar-bot'">
      <svg v-if="isUser" width="14" height="14" viewBox="0 0 14 14" fill="none">
        <circle cx="7" cy="5" r="2.5" stroke="currentColor" stroke-width="1.5"/>
        <path d="M2 12c0-2.76 2.24-5 5-5s5 2.24 5 5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
      </svg>
      <svg v-else width="14" height="14" viewBox="0 0 14 14" fill="none">
        <rect x="2" y="3" width="10" height="7" rx="2" stroke="currentColor" stroke-width="1.5"/>
        <path d="M5 10v1.5M9 10v1.5M4.5 10.5h5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        <circle cx="5" cy="6.5" r="1" fill="currentColor"/>
        <circle cx="9" cy="6.5" r="1" fill="currentColor"/>
      </svg>
    </div>

    <!-- Bubble content -->
    <div class="bubble-col">

      <!-- Normal message -->
      <div v-if="!isTool" class="bubble" :class="isUser ? 'bubble-user' : 'bubble-bot'">
        <!-- Status only (no content yet) -->
        <div v-if="status && !message.content" class="status-row">
          <svg class="spin-icon" width="14" height="14" viewBox="0 0 14 14">
            <circle cx="7" cy="7" r="5" stroke="currentColor" stroke-width="1.8"
              stroke-dasharray="22" stroke-dashoffset="8" stroke-linecap="round" fill="none"/>
          </svg>
          <span>{{ status }}</span>
        </div>

        <!-- Markdown content -->
        <div v-else class="markdown-body" v-html="renderedContent"></div>

        <!-- Status footer after content -->
        <div v-if="status && message.content" class="status-footer">
          <svg class="spin-icon" width="12" height="12" viewBox="0 0 12 12">
            <circle cx="6" cy="6" r="4" stroke="currentColor" stroke-width="1.6"
              stroke-dasharray="18" stroke-dashoffset="6" stroke-linecap="round" fill="none"/>
          </svg>
          {{ status }}
        </div>

        <!-- Typing cursor -->
        <span v-if="isTyping && !status" class="cursor"></span>
      </div>

      <!-- Tool result card -->
      <div v-else class="tool-card">
        <div class="tool-header">
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
            <rect x="1" y="1" width="10" height="10" rx="2" stroke="currentColor" stroke-width="1.4"/>
            <path d="M4 6h4M4 4h2" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
          </svg>
          工具结果 · {{ message.tool_call_id?.slice(0, 8) }}
        </div>
        <div class="tool-body">
          <pre><code>{{ message.content }}</code></pre>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.msg-row {
  display: flex;
  gap: 12px;
  margin-bottom: 20px;
  align-items: flex-start;
}

.row-user {
  flex-direction: row-reverse;
}

.row-tool {
  padding-left: 46px;
}

/* Avatar */
.avatar {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 2px;
}

.avatar-user {
  background: var(--bg-primary);
  border: 1px solid var(--border-strong);
  color: var(--text-secondary);
}

.avatar-bot {
  background: var(--text-primary);
  color: #ffffff;
}

/* Bubble column */
.bubble-col {
  max-width: 82%;
}

.bubble {
  padding: 11px 15px;
  border-radius: 16px;
  font-size: 15px;
  line-height: 1.65;
  font-weight: 400;
}

.bubble-user {
  background: var(--accent);
  color: #ffffff;
  border-bottom-right-radius: 4px;
}

.bubble-user .markdown-body {
  color: #ffffff;
}

.bubble-user .markdown-body code {
  background: rgba(255, 255, 255, 0.2);
  color: #fff;
}

.bubble-bot {
  background: var(--bg-secondary);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-xs);
  border-bottom-left-radius: 4px;
  color: var(--text-primary);
}

/* Status */
.status-row {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--accent);
  font-size: 13.5px;
  font-weight: 400;
  font-style: italic;
}

.status-footer {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: 12px;
  color: var(--accent);
  font-style: italic;
}

.spin-icon {
  animation: spin 1.2s linear infinite;
  flex-shrink: 0;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* Cursor */
.cursor {
  display: inline-block;
  width: 2px;
  height: 1em;
  background: currentColor;
  margin-left: 1px;
  vertical-align: text-bottom;
  border-radius: 1px;
  animation: blink 1s step-end infinite;
}

@keyframes blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}

/* Tool card */
.tool-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  border-left: 3px solid var(--accent);
  overflow: hidden;
  background: var(--bg-secondary);
  margin-top: -8px;
}

.tool-header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--text-tertiary);
  background: var(--bg-primary);
  letter-spacing: 0;
}

.tool-body {
  padding: 12px;
}

.tool-body pre {
  margin: 0;
  font-family: 'SF Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  white-space: pre-wrap;
  word-break: break-all;
  color: var(--text-primary);
  line-height: 1.6;
}

.tool-body code {
  font-family: inherit;
  font-size: inherit;
}
</style>
