<script setup>
import { useRouter } from 'vue-router'
import { useUserStore } from '../stores/userStore'

const router = useRouter()
const userStore = useUserStore()

const onLogin = () => {
  // 简易版登录:直接以默认用户身份进入对话页
  userStore.init().then(() => {
    router.push('/')
  })
}
</script>

<template>
  <div class="login-view">
    <div class="login-card">
      <h2>云溪 Agent</h2>
      <p>请登录后开始对话</p>
      <el-button type="primary" size="large" @click="onLogin">进入对话</el-button>
    </div>
  </div>
</template>

<style scoped>
.login-view {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100vh;
  background: var(--bg-secondary);
}
.login-card {
  text-align: center;
  padding: 48px 64px;
  background: #fff;
  border-radius: 12px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
}
.login-card h2 {
  margin: 0 0 8px;
  font-size: 28px;
  color: var(--text-primary);
}
.login-card p {
  margin: 0 0 24px;
  color: var(--text-secondary);
}
</style>
