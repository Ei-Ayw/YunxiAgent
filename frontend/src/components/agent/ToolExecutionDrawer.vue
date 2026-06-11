<template>
  <div class="tool-drawer">
    <h4>工具执行轨迹</h4>
    <p v-if="!events.length" class="empty">暂无工具执行记录</p>
    <ul v-else>
      <li v-for="(e, i) in events" :key="i" :class="['row', e.status]">
        <span class="name">{{ e.tool_name }}</span>
        <span class="latency">{{ Math.round(e.latency_ms) }}ms</span>
        <span class="status" :data-status="e.status">{{ e.status }}</span>
        <details>
          <summary>args</summary>
          <pre>{{ JSON.stringify(e.args, null, 2) }}</pre>
          <summary>output</summary>
          <pre>{{ e.output_excerpt }}</pre>
          <p v-if="e.error" class="err">{{ e.error }}</p>
        </details>
      </li>
    </ul>
  </div>
</template>

<script setup>
defineProps({ events: { type: Array, default: () => [] } });
</script>

<style scoped>
.tool-drawer { font-size: 12px; }
.empty { color: #888; }
.row { display: flex; gap: 8px; align-items: center; padding: 4px 0;
       border-bottom: 1px solid #eee; }
.name { font-weight: 600; }
.status[data-status="ok"] { color: #34c759; }
.status[data-status="error"],
.status[data-status="rejected"] { color: #ff3b30; }
.status[data-status="timeout"] { color: #ff9500; }
pre { font-size: 11px; max-height: 200px; overflow: auto; }
</style>