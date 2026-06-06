<script setup>
import { computed } from 'vue'
import { useChatStore } from '../../stores/chatStore'
import { buildLangfuseTraceUrl } from '../../api/agent'
import { renderMarkdown } from '../../utils/markdown'
import 'highlight.js/styles/github.css'

const props = defineProps({
  message: { type: Object, required: true },
  isTyping: { type: Boolean, default: false },
  status: { type: String, default: '' },
})

const chatStore = useChatStore()

const isUser = computed(() => props.message.role === 'user')
const isTrace = computed(() => props.message.role === 'trace')
const isTraceRound = computed(() => props.message.role === 'trace_round')
const isGhostAssistant = computed(() => {
  const isAssistant = !isUser.value && !isTrace.value && !isTraceRound.value
  const hasContent = Boolean((props.message.content || '').trim())
  return isAssistant && !hasContent && !props.status
})
const stageLabel = (stage) => {
  if (stage === 'reasoning_start') return '开始'
  if (stage === 'tool_call') return '工具调用'
  if (stage === 'tool_result') return '工具结果'
  if (stage === 'time_cost') return '耗时'
  if (stage === 'reasoning_end') return '结束'
  return '步骤'
}

const traceCollapsed = computed(() => props.message.collapsed !== false)

const toggleTrace = () => {
  if (!isTraceRound.value) return
  const round = Number(props.message.round || 0)
  if (!round) return
  const nextExpanded = traceCollapsed.value
  chatStore.setTraceExpanded(chatStore.currentSessionId, round, nextExpanded)
}

const renderedContent = computed(() => {
  if (!props.message.content) return ''
  return renderMarkdown(props.message.content)
})

// === 反馈 + Langfuse 链接 ===
const traceId = computed(() => props.message.trace_id || chatStore.currentTraceId || '')
const traceUrl = computed(() => buildLangfuseTraceUrl(traceId.value))
const isCurrentTurn = computed(() => traceId.value && traceId.value === chatStore.currentTraceId)
// P0-J: 历史消息的 rating 从消息本身读取(由 loadSessionFeedback 写入),允许重评
const currentRating = computed(() => {
  if (isCurrentTurn.value) return chatStore.currentRating
  return props.message.rating || null
})

const handleRate = (rating) => {
  if (!traceId.value) {
    chatStore.errorMessage = '本次对话没有 langfuse trace_id,无法反馈(可能 langfuse 未启用)'
    return
  }
  chatStore.rateLastReply(rating, { traceId: traceId.value, messageId: props.message.id })
}
</script>

<template>
  <div v-if="!isGhostAssistant" class="msg-row" :class="{ 'row-user': isUser }">

    <!-- Bubble content -->
    <div class="bubble-col">

      <!-- Normal message -->
      <div v-if="!isTrace && !isTraceRound" class="bubble" :class="isUser ? 'bubble-user' : 'bubble-bot'">
        <!-- Status only (no content yet) -->
        <div v-if="status && !message.content" class="status-row">
          <svg class="spin-icon" width="var(--icon-sm)" height="var(--icon-sm)" viewBox="0 0 14 14">
            <circle cx="7" cy="7" r="5" stroke="currentColor" stroke-width="1.8"
              stroke-dasharray="22" stroke-dashoffset="8" stroke-linecap="round" fill="none"/>
          </svg>
          <span>{{ status }}</span>
        </div>

        <!-- Markdown content -->
        <div v-else class="markdown-body" v-html="renderedContent"></div>

        <!-- Status footer after content -->
        <div v-if="status && message.content" class="status-footer">
          <svg class="spin-icon" width="var(--icon-xs)" height="var(--icon-xs)" viewBox="0 0 12 12">
            <circle cx="6" cy="6" r="4" stroke="currentColor" stroke-width="1.6"
              stroke-dasharray="18" stroke-dashoffset="6" stroke-linecap="round" fill="none"/>
          </svg>
          {{ status }}
        </div>

        <!-- Typing cursor -->
        <span v-if="isTyping && !status" class="cursor"></span>
      </div>

      <!-- Trace round card (新结构) -->
      <div v-if="isTraceRound" class="trace-card trace-round">
        <button
          class="trace-header"
          :aria-expanded="!traceCollapsed"
          aria-controls="trace-body"
          @click="toggleTrace"
        >
          <span>{{ message.title || `第 ${message.round} 轮推理` }}</span>
          <span class="trace-status" :class="message.status">{{ message.status === 'success' ? '✅ 成功' : message.status === 'error' ? '❌ 失败' : '⏳ 执行中' }}</span>
        </button>
        <div class="trace-summary">{{ message.summary || '步骤已记录' }}</div>
        <div v-show="!traceCollapsed" class="trace-body">
          <div v-for="(s, idx) in message.events || []" :key="idx" class="trace-stage-row">
            <span class="trace-stage-name">{{ stageLabel(s.stage) }}</span>
            <span class="trace-stage-text">{{ s.summary || s.content }}</span>
          </div>
        </div>
      </div>

      <!-- Trace step card (兼容旧结构) -->
      <div v-else-if="isTrace" class="trace-card" :class="`trace-${message.trace_type || 'generic'}`">
        <div class="trace-summary">{{ message.summary || '步骤已记录' }}</div>
      </div>

      <!-- 助手消息操作栏:👍/👎 + Langfuse 链接(仅 assistant 且非 ghost) -->
      <div
        v-if="!isUser && !isTrace && !isTraceRound && !isGhostAssistant && (message.content || traceId)"
        class="msg-actions"
      >
        <a
          v-if="traceUrl"
          class="lf-link"
          :href="traceUrl"
          target="_blank"
          rel="noopener noreferrer"
          title="在 Langfuse 中查看本轮 trace"
        >
          <svg width="var(--icon-xs)" height="var(--icon-xs)" viewBox="0 0 12 12" fill="none">
            <path d="M5 1H1v10h10V7M7 1h4v4M7 5l4-4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          Langfuse
        </a>
        <span class="lf-meta" v-if="traceId" :title="traceId">trace: {{ traceId.slice(0, 8) }}</span>
        <div class="rating-group" v-if="traceId">
          <button
            class="rating-btn"
            :class="{ active: currentRating === 'up' }"
            :aria-label="currentRating === 'up' ? '取消点赞' : '回答有用,点赞'"
            :aria-pressed="currentRating === 'up'"
            @click="handleRate('up')"
            title="回答有用"
          >👍</button>
          <button
            class="rating-btn"
            :class="{ active: currentRating === 'down' }"
            :aria-label="currentRating === 'down' ? '取消点踩' : '回答有问题,点踩'"
            :aria-pressed="currentRating === 'down'"
            @click="handleRate('down')"
            title="回答有问题"
          >👎</button>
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

.trace-card {
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-sm);
  background: #f8fafc;
  overflow: hidden;
}

.trace-header {
  width: 100%;
  border: none;
  background: transparent;
  color: var(--text-secondary);
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 7px 12px;
  font-size: 11.5px;
  cursor: pointer;
  text-align: left;
}

.trace-header.readonly {
  cursor: default;
}

.trace-summary {
  padding: 8px 12px;
  font-size: 12px;
  color: var(--text-secondary);
  border-top: 1px dashed var(--border);
}

.trace-status {
  font-size: 11px;
  color: var(--text-secondary);
}

.trace-status.success { color: var(--status-success-fg); }
.trace-status.error { color: var(--status-error-fg); }
.trace-status.running { color: var(--status-info-fg); }

.trace-stage-row {
  display: flex;
  gap: 8px;
  padding: 4px 0;
  align-items: flex-start;
}

.trace-stage-name {
  min-width: 92px;
  font-size: 11px;
  color: var(--text-tertiary);
}

.trace-stage-text {
  font-size: 12px;
  color: var(--text-primary);
}

.trace-body {
  border-top: 1px dashed var(--border);
  padding: 10px 12px;
  font-size: 12px;
  color: var(--text-primary);
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.6;
}

.trace-skill_route .trace-header,
.trace-skill_load .trace-header {
  color: var(--accent);
}

/* 消息操作栏(👍/👎 + Langfuse 链接) */
.msg-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
  padding: 2px 4px 0;
  font-size: 11px;
  color: var(--text-tertiary);
}

.lf-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--accent);
  text-decoration: none;
  border: 1px solid rgba(0, 113, 227, 0.18);
  background: rgba(0, 113, 227, 0.04);
  border-radius: 4px;
  padding: 2px 6px;
  transition: background 0.15s, border-color 0.15s;
}
.lf-link:hover {
  background: rgba(0, 113, 227, 0.1);
  border-color: rgba(0, 113, 227, 0.4);
  color: var(--accent-hover);
}

.lf-meta {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 10.5px;
  color: var(--text-tertiary);
  opacity: 0.7;
}

.rating-group {
  display: inline-flex;
  gap: 4px;
  margin-left: auto;
}

.rating-btn {
  background: transparent;
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 2px 7px;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
  opacity: 0.55;
}
.rating-btn:hover:not(:disabled) {
  opacity: 1;
  border-color: var(--accent);
  background: rgba(0, 113, 227, 0.06);
}
.rating-btn.active {
  opacity: 1;
  border-color: var(--accent);
  background: rgba(0, 113, 227, 0.12);
}
.rating-btn:disabled {
  cursor: not-allowed;
  opacity: 0.3;
}
</style>
