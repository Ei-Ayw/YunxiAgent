<template>
  <div class="system-health glass-surface">
    <div class="health-header">
      <span class="title">系统状态监控</span>
      <el-tag :type="isConnected ? 'success' : 'danger'" size="small" effect="dark">
        {{ isConnected ? '运行中' : '连接断开' }}
      </el-tag>
    </div>

    <div class="metrics-grid">
      <div class="metric-item">
        <span class="label">模型响应 (First Token)</span>
        <span class="value">{{ lastMetrics?.first_token_ms || 0 }}<small>ms</small></span>
      </div>
      <div class="metric-item">
        <span class="label">LLM 总耗时</span>
        <span class="value">{{ lastMetrics?.llm_latency_ms || 0 }}<small>ms</small></span>
      </div>
      <div class="metric-item">
        <span class="label">工具执行耗时</span>
        <span class="value text-primary">{{ lastMetrics?.tools_latency_ms || 0 }}<small>ms</small></span>
      </div>
      <div class="metric-item">
        <span class="label">推理轮数</span>
        <span class="value">{{ lastMetrics?.turn || 0 }}</span>
      </div>
    </div>

    <div class="mcp-status" v-if="mcpServers.length > 0">
      <div class="section-title">MCP 活跃服务</div>
      <div v-for="srv in mcpServers" :key="srv.name" class="srv-item">
        <div class="srv-info">
          <span class="srv-name">{{ srv.name }}</span>
          <span class="srv-tools">{{ srv.tool_count }} tools</span>
        </div>
        <el-tag size="mini" type="success" ghost>Connected</el-tag>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useChatStore } from '../../stores/chatStore'
import { useUserStore } from '../../stores/userStore'
import { fetchMcpStatus } from '../../api/agent'

const chatStore = useChatStore()
const userStore = useUserStore()
const lastMetrics = computed(() => chatStore.lastMetrics)
const isConnected = ref(true)
const mcpServers = ref([])

let pollTimer = null

const fetchMCPStatus = async () => {
  try {
    const data = await fetchMcpStatus()
    // P0-修复: 兼容后端返回数组或 { servers: [...] } 两种格式
    const servers = Array.isArray(data) ? data : (data?.servers || [])
    mcpServers.value = servers
    isConnected.value = true
  } catch (error) {
    console.error('获取MCP状态失败', error)
    isConnected.value = false
    // 失败时清空服务器列表，避免显示旧数据
    mcpServers.value = []
  }
}

// 抽屉打开时才轮询,关闭即停,避免无谓的后端请求
const startPolling = () => {
  if (pollTimer) return
  fetchMCPStatus()
  pollTimer = setInterval(fetchMCPStatus, 30000)
}
const stopPolling = () => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onMounted(() => {
  // P0-修复: 无论抽屉是否打开，先获取一次状态，避免首次打开时无数据
  fetchMCPStatus()
  if (userStore.isSettingsOpen) startPolling()
})
watch(() => userStore.isSettingsOpen, (open) => {
  if (open) startPolling()
  else stopPolling()
})

onUnmounted(() => {
  // 组件卸载时清理定时器,避免内存泄漏
  stopPolling()
})
</script>

<style scoped>
.system-health {
  /* 与主 App 视觉一致：使用统一 glass-surface 工具类 */
  padding: var(--radius-md);
  border-radius: var(--radius-md);
  font-family: 'DM Sans', -apple-system, BlinkMacSystemFont, sans-serif;
}

.health-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.title {
  font-weight: 600;
  font-size: 14px;
  color: var(--text-primary);
}

.metrics-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 20px;
}

.metric-item {
  display: flex;
  flex-direction: column;
}

.label {
  font-size: 11px;
  color: var(--text-secondary);
  margin-bottom: 4px;
}

.value {
  font-family: 'Syne', sans-serif;
  font-size: 18px;
  font-weight: 700;
  color: var(--text-primary);
}

.value small {
  font-size: 10px;
  margin-left: 2px;
}

.text-primary {
  color: var(--accent);
}

.section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 10px;
  border-top: 1px solid var(--border);
  padding-top: 10px;
}

.srv-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 0;
}

.srv-name {
  font-size: 12px;
  font-weight: 500;
  margin-right: 8px;
}

.srv-tools {
  font-size: 10px;
  color: var(--text-secondary);
}
</style>
