<template>
  <div class="sql-card">
    <header>
      <span class="badge">SQL</span>
      <span class="meta">{{ row_count }} 行 · {{ exec_ms }}ms</span>
    </header>
    <pre class="sql">{{ sql }}</pre>
    <table v-if="rows && rows.length">
      <thead>
        <tr><th v-for="c in columns" :key="c">{{ c }}</th></tr>
      </thead>
      <tbody>
        <tr v-for="(r, i) in rows" :key="i">
          <td v-for="(v, j) in r" :key="j">{{ v }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
defineProps({
  sql: String, columns: Array, rows: Array,
  exec_ms: Number, row_count: Number,
});
</script>

<style scoped>
.sql-card { border: 1px solid #d2d2d7; border-radius: 10px;
            padding: 10px; margin: 8px 0; background: #fafafa; }
.badge { background: #0071e3; color: #fff; padding: 2px 6px;
         border-radius: 4px; font-size: 11px; }
.sql { background: #1d1d1f; color: #f5f5f7; padding: 8px;
       border-radius: 6px; overflow-x: auto; font-size: 12px; }
table { width: 100%; border-collapse: collapse; margin-top: 8px; }
th, td { border-bottom: 1px solid #e5e5ea; padding: 4px 8px; text-align: left; }
th { font-size: 11px; color: #6e6e73; }
</style>