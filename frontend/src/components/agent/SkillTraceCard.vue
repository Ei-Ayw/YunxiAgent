<template>
  <div class="skill-card">
    <h5>技能路由</h5>
    <p v-if="!hits.length" class="empty">本轮未命中技能</p>
    <ul v-else>
      <li v-for="h in hits" :key="h.name">
        <span class="name">{{ h.name }}</span>
        <span class="score">{{ (h.score ?? 0).toFixed(2) }}</span>
      </li>
    </ul>
  </div>
</template>

<script setup>
defineProps({ hits: { type: Array, default: () => [] } });
</script>

<style scoped>
.skill-card { border: 1px dashed #d2d2d7; border-radius: 8px; padding: 8px;
              font-size: 12px; background: #fafafa; }
.empty { color: #888; }
li { display: flex; justify-content: space-between; padding: 2px 0; }
.name { font-weight: 500; }
.score { color: #6e6e73; }
</style>