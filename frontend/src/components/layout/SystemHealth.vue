<template>
  <div class="system-health">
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
          <span class="srv-tools">{{ srv.toolCount }} tools</span>
        </div>
        <el-tag size="mini" type="success" ghost>Connected</el-tag>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useChatStore } from '../../stores/chatStore'
import { fetchMcpStatus } from '../../api/agent'

const chatStore = useChatStore()
const lastMetrics = computed(() => chatStore.lastMetrics)
const isConnected = ref(true)
const mcpServers = ref([])

let pollTimer = null

const fetchMCPStatus = async () => {
  try {
    const data = await fetchMcpStatus()
    mcpServers.value = data.servers || []
    isConnected.value = true
  } catch (error) {
    console.error('获取MCP状态失败', error)
    isConnected.value = false
  }
}

onMounted(() => {
  fetchMCPStatus()
  // P1-4: 每 30 秒刷新一次 MCP 状态,保存 timer 句柄
  pollTimer = setInterval(fetchMCPStatus, 30000)
})

onUnmounted(() => {
  // P1-4: 组件卸载时清理定时器,避免内存泄漏
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
})
</script>

<style scoped>
.system-health {
  padding: 16px;
  background: rgba(255, 255, 255, 0.6);
  backdrop-filter: blur(10px);
  border-radius: 12px;
  border: 1px solid rgba(0, 0, 0, 0.05);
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
  color: #1d1d1f;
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
  color: #86868b;
  margin-bottom: 4px;
}

.value {
  font-family: 'Syne', sans-serif;
  font-size: 18px;
  font-weight: 700;
  color: #1d1d1f;
}

.value small {
  font-size: 10px;
  margin-left: 2px;
}

.text-primary {
  color: #0071e3;
}

.section-title {
  font-size: 12px;
  font-weight: 600;
  color: #1d1d1f;
  margin-bottom: 10px;
  border-top: 1px solid rgba(0, 0, 0, 0.05);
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
  color: #86868b;
}
</style>
