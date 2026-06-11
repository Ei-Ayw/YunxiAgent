<template>
  <div class="score-panel">
    <a
      v-if="trace_id"
      class="langfuse-link"
      :href="`https://cloud.langfuse.com/trace/${trace_id}`"
      target="_blank" rel="noopener"
    >在 Langfuse 中查看 ↗</a>
    <button :disabled="!trace_id" @click="$emit('rate','up')">👍</button>
    <button :disabled="!trace_id" @click="$emit('rate','down')">👎</button>
    <span v-if="rating" class="rating">已评: {{ rating }}</span>
  </div>
</template>

<script setup>
defineProps({ trace_id: String, rating: String });
defineEmits(["rate"]);
</script>

<style scoped>
.score-panel { display: flex; gap: 6px; align-items: center; font-size: 12px; }
.langfuse-link { color: #0071e3; text-decoration: none; }
button { padding: 2px 6px; border-radius: 4px; border: 1px solid #d2d2d7;
         background: #fff; cursor: pointer; }
button:disabled { opacity: 0.4; cursor: not-allowed; }
.rating { color: #6e6e73; }
</style>