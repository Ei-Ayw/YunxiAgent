<script setup>
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <div class="not-found">
    <div class="not-found-card">
      <h1>404</h1>
      <p>您访问的页面不存在。</p>
      <el-button type="primary" @click="router.push('/')">返回对话</el-button>
    </div>
  </div>
</template>

<style scoped>
.not-found {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100vh;
  background: var(--bg-secondary);
}
.not-found-card {
  text-align: center;
  padding: 40px 60px;
  background: #fff;
  border-radius: 12px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
}
.not-found-card h1 {
  font-size: 64px;
  margin: 0 0 12px;
  color: var(--accent);
}
.not-found-card p {
  margin: 0 0 24px;
  color: var(--text-secondary);
}
</style>
