<!--
  视图: Text2SqlView.vue

  功能描述: Text-to-SQL Tab 的内容区组件。
  - 顶部:hint + 3 个示例 chip
  - 中部:query 输入框 + 查询/停止 按钮
  - 左下:trace 阶段条(可折叠)
  - 右下:SQL 等宽框
  - 底部:结果表格 + summary + latency
  - 错误:错误区 + 重试按钮
-->
<script setup>
import { ref, computed } from 'vue'
import { storeToRefs } from 'pinia'
import { useText2sqlStore } from '../stores/text2sqlStore.js'

const store = useText2sqlStore()
const {
  query, loading, stages, generatedSql, channel, result, answer,
  error, latencyDetail, requestId, keyStageMap, latencySummary,
  displayedRows, totalRowCount, isTruncated, hasResult, isError,
} = storeToRefs(store)

const SAMPLE_QUERIES = [
  'iPhone 15 Pro Max 还有多少库存',
  '上周销量最高的 5 个商品',
  '北京仓库的库存数量',
]

const traceOpen = ref(true)
const resultOpen = ref(true)

const fillSample = (text) => {
  store.query = text
}

const run = async () => {
  const q = (store.query || '').trim()
  if (!q || loading.value) return
  await store.runQuery(q)
}

const onStop = () => store.abort()

const onRetry = () => {
  store.reset()
  if (store.query) {
    run()
  }
}

const onKeyDown = (e) => {
  // Cmd/Ctrl + Enter 触发
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
    e.preventDefault()
    run()
  }
}

// 通道 tag 颜色
const channelClass = computed(() => {
  if (channel.value === 'template') return 't2sql-channel t2sql-channel-template'
  if (channel.value === 'model') return 't2sql-channel t2sql-channel-model'
  return ''
})
</script>

<template>
  <div class="t2sql-view">
    <!-- 顶部标题 + hint -->
    <div class="t2sql-header">
      <h2 class="t2sql-title">Text-to-SQL 智能查询</h2>
      <p class="t2sql-hint">用自然语言查商品 / 库存 / 订单 / 退款</p>
    </div>

    <!-- 输入区 -->
    <div class="t2sql-input-area glass-surface">
      <textarea
        v-model="store.query"
        class="t2sql-textarea"
        placeholder="例如:iPhone 15 Pro Max 还有多少库存 (Cmd+Enter 提交)"
        rows="3"
        spellcheck="false"
        @keydown="onKeyDown"
      />
      <div class="t2sql-actions">
        <button
          v-if="loading"
          class="t2sql-btn t2sql-btn-stop"
          type="button"
          @click="onStop"
        >停止</button>
        <button
          v-else
          class="t2sql-btn t2sql-btn-run"
          type="button"
          :disabled="!query.trim()"
          @click="run"
        >查询</button>
      </div>
    </div>

    <!-- 空状态:示例 chip -->
    <div v-if="!hasResult && !isError && !loading && stages.length === 0" class="t2sql-samples">
      <span class="t2sql-samples-label">试试:</span>
      <button
        v-for="(s, idx) in SAMPLE_QUERIES"
        :key="idx"
        type="button"
        class="t2sql-chip"
        @click="fillSample(s)"
      >{{ s }}</button>
    </div>

    <!-- 错误区 -->
    <div v-if="isError" class="t2sql-error glass-surface">
      <div class="t2sql-error-head">
        <span class="t2sql-error-type">{{ error.type }}</span>
        <span class="t2sql-error-msg">{{ error.message }}</span>
      </div>
      <div class="t2sql-error-actions">
        <button class="t2sql-btn t2sql-btn-retry" type="button" @click="onRetry">重试</button>
      </div>
    </div>

    <!-- trace + SQL 区域 -->
    <div v-if="stages.length > 0 || generatedSql" class="t2sql-trace-sql">
      <div class="t2sql-trace glass-surface">
        <button
          type="button"
          class="t2sql-trace-toggle"
          @click="traceOpen = !traceOpen"
        >
          <span class="t2sql-trace-arrow">{{ traceOpen ? '▾' : '▸' }}</span>
          <span>执行轨迹</span>
          <span v-if="channel" :class="channelClass">{{ channel }}</span>
        </button>
        <div v-if="traceOpen" class="t2sql-trace-body">
          <div class="t2sql-stage-pill">
            <div
              v-for="node in keyStageMap"
              :key="node.stage"
              :class="['t2sql-stage', node.reached ? 't2sql-stage-done' : 't2sql-stage-pending']"
              :title="`${node.label}${node.latency ? ` (${node.latency}ms)` : ''}`"
            >
              <span class="t2sql-stage-dot"></span>
              <span class="t2sql-stage-label">{{ node.label }}</span>
            </div>
          </div>
          <div v-if="latencySummary" class="t2sql-latency">
            <span>graph: {{ latencySummary.graph }}</span>
            <span>generate: {{ latencySummary.generate }}</span>
            <span>validate: {{ latencySummary.validate }}</span>
            <span>execute: {{ latencySummary.execute }}</span>
            <span class="t2sql-latency-total">total: {{ latencySummary.total }}</span>
          </div>
        </div>
      </div>

      <div v-if="generatedSql" class="t2sql-sql glass-surface">
        <div class="t2sql-sql-head">
          <span class="t2sql-sql-label">生成的 SQL</span>
          <span v-if="channel" :class="channelClass">{{ channel }}</span>
        </div>
        <pre class="t2sql-sql-pre">{{ generatedSql }}</pre>
      </div>
    </div>

    <!-- 结果区 -->
    <div v-if="hasResult" class="t2sql-result glass-surface">
      <button
        type="button"
        class="t2sql-result-toggle"
        @click="resultOpen = !resultOpen"
      >
        <span class="t2sql-trace-arrow">{{ resultOpen ? '▾' : '▸' }}</span>
        <span>查询结果</span>
        <span class="t2sql-result-count">{{ totalRowCount }} 行</span>
      </button>
      <div v-if="resultOpen" class="t2sql-result-body">
        <div v-if="isTruncated" class="t2sql-truncate-warn">
          结果已被后端截断,完整 {{ totalRowCount }} 行,以下展示前 50 行
        </div>
        <div v-else-if="totalRowCount > displayedRows.length" class="t2sql-truncate-warn">
          仅显示前 {{ displayedRows.length }} 行,完整 {{ totalRowCount }} 行
        </div>
        <div class="t2sql-table-wrap">
          <table class="t2sql-table">
            <thead>
              <tr>
                <th v-for="(col, idx) in result.columns" :key="idx">{{ col }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, ridx) in displayedRows" :key="ridx">
                <td v-for="(col, cidx) in result.columns" :key="cidx">
                  {{ row[col] ?? '' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="answer" class="t2sql-answer">
          <div class="t2sql-answer-label">客服回复</div>
          <div class="t2sql-answer-text">{{ answer }}</div>
        </div>
        <div v-else-if="result.summary" class="t2sql-answer">
          <div class="t2sql-answer-label">摘要</div>
          <div class="t2sql-answer-text">{{ result.summary }}</div>
        </div>
        <div v-if="result.execution_time_ms" class="t2sql-exec">
          执行耗时: {{ result.execution_time_ms }}ms
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.t2sql-view {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 24px;
  height: 100%;
  overflow-y: auto;
}

.t2sql-header {
  flex-shrink: 0;
}
.t2sql-title {
  margin: 0 0 4px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}
.t2sql-hint {
  margin: 0;
  font-size: 13px;
  color: var(--text-secondary);
}

/* 输入区 */
.t2sql-input-area {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-secondary);
}
.t2sql-textarea {
  flex: 1;
  appearance: none;
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  padding: 10px 12px;
  font-family: inherit;
  font-size: 14px;
  line-height: 1.5;
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.85);
  resize: none;
  outline: none;
  transition: all 0.18s ease;
  min-height: 48px;
  max-height: 140px;
}
.t2sql-textarea:focus {
  border-color: var(--accent);
  box-shadow: var(--shadow-focus-ring);
  background: #fff;
}
.t2sql-textarea::placeholder {
  color: var(--text-tertiary);
}
.t2sql-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}
.t2sql-btn {
  appearance: none;
  border: none;
  border-radius: 10px;
  padding: 0 22px;
  height: 40px;
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 600;
  letter-spacing: -0.01em;
  cursor: pointer;
  transition: all 0.18s ease;
}
.t2sql-btn-run {
  background: linear-gradient(135deg, #0071e3 0%, #005bb5 100%);
  color: #fff;
  box-shadow: 0 4px 14px rgba(0, 113, 227, 0.32);
}
.t2sql-btn-run:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 6px 20px rgba(0, 113, 227, 0.4);
}
.t2sql-btn-run:disabled {
  opacity: 0.4;
  cursor: not-allowed;
  box-shadow: none;
}
.t2sql-btn-stop {
  background: var(--bg-secondary);
  color: var(--brand-danger);
  border: 1px solid var(--border-strong);
}
.t2sql-btn-stop:hover {
  background: var(--danger-bg);
  border-color: var(--brand-danger);
}
.t2sql-btn-retry {
  background: var(--accent);
  color: #fff;
  border: 1px solid var(--accent);
  font-size: 13px;
  height: 32px;
  padding: 0 16px;
}
.t2sql-btn-retry:hover {
  background: var(--accent-hover);
}

/* 空状态示例 */
.t2sql-samples {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 0;
}
.t2sql-samples-label {
  font-size: 13px;
  color: var(--text-tertiary);
}
.t2sql-chip {
  appearance: none;
  border: 1px solid var(--border);
  background: rgba(255, 255, 255, 0.7);
  color: var(--text-secondary);
  border-radius: 9999px;
  padding: 4px 12px;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s ease;
  font-family: inherit;
}
.t2sql-chip:hover {
  background: var(--accent-light);
  border-color: var(--accent);
  color: var(--accent);
}

/* 错误区 */
.t2sql-error {
  border: 1px solid rgba(255, 59, 48, 0.25);
  background: rgba(255, 59, 48, 0.04);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.t2sql-error-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.t2sql-error-type {
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-danger);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.t2sql-error-msg {
  font-size: 13px;
  color: var(--text-primary);
  line-height: 1.5;
}
.t2sql-error-actions {
  display: flex;
  gap: 8px;
}

/* trace + SQL 双栏 */
.t2sql-trace-sql {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.t2sql-trace,
.t2sql-sql,
.t2sql-result {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-secondary);
  padding: 10px 12px;
}

.t2sql-trace-toggle,
.t2sql-result-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  background: transparent;
  border: none;
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
  cursor: pointer;
  padding: 0;
  width: 100%;
  text-align: left;
}
.t2sql-trace-arrow {
  font-size: 11px;
  color: var(--text-tertiary);
  width: 12px;
  display: inline-block;
  text-align: center;
}
.t2sql-trace-body {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.t2sql-stage-pill {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.t2sql-stage {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 9999px;
  font-size: 12px;
  background: var(--bg-primary);
  border: 1px solid var(--border);
  color: var(--text-tertiary);
  transition: all 0.18s ease;
}
.t2sql-stage-done {
  background: var(--accent-light);
  border-color: var(--accent);
  color: var(--accent);
}
.t2sql-stage-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.6;
}
.t2sql-stage-done .t2sql-stage-dot {
  opacity: 1;
}
.t2sql-stage-label {
  white-space: nowrap;
}
.t2sql-latency {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: var(--text-tertiary);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.t2sql-latency-total {
  color: var(--text-primary);
  font-weight: 600;
}

/* SQL 框 */
.t2sql-sql-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.t2sql-sql-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}
.t2sql-sql-pre {
  margin: 0;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--text-primary);
  background: var(--bg-primary);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 280px;
  overflow-y: auto;
}

/* 通道 tag — 颜色定义在 global.css,这里只控制布局 */
.t2sql-channel {
  display: inline-block;
  padding: 1px 8px;
  font-size: 11px;
  font-weight: 500;
  border-radius: 4px;
  letter-spacing: 0.02em;
  text-transform: uppercase;
}

/* 结果区 */
.t2sql-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.t2sql-result-count {
  margin-left: auto;
  font-size: 12px;
  color: var(--text-tertiary);
  font-weight: 400;
}
.t2sql-truncate-warn {
  font-size: 12px;
  color: var(--brand-warning);
  background: rgba(255, 159, 10, 0.08);
  border: 1px solid rgba(255, 159, 10, 0.2);
  border-radius: 6px;
  padding: 4px 10px;
}
.t2sql-table-wrap {
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.t2sql-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.t2sql-table th,
.t2sql-table td {
  padding: 8px 12px;
  text-align: left;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}
.t2sql-table th {
  background: var(--bg-primary);
  color: var(--text-secondary);
  font-weight: 600;
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.02em;
  position: sticky;
  top: 0;
}
.t2sql-table tbody tr:hover {
  background: var(--accent-light);
}
.t2sql-answer {
  background: var(--bg-primary);
  border-radius: 8px;
  padding: 10px 12px;
  border: 1px solid var(--border);
}
.t2sql-answer-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
  margin-bottom: 4px;
  letter-spacing: 0.02em;
}
.t2sql-answer-text {
  font-size: 13.5px;
  color: var(--text-primary);
  line-height: 1.6;
}
.t2sql-exec {
  font-size: 12px;
  color: var(--text-tertiary);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
