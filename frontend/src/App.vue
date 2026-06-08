<!--
  组件: App.vue

  功能描述: 根组件。已适配 Phase 6: 多用户初始化逻辑。
  P0-1 修复: 监听 chatStore.errorMessage，使用 ElMessage 提示用户并自动清空。
-->
<script setup>
import { onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useUserStore } from './stores/userStore'
import { useChatStore } from './stores/chatStore'

const userStore = useUserStore()
const chatStore = useChatStore()

onMounted(async () => {
  // 核心初始化:从 localStorage 恢复会话(若有 token)。
  // 注: main.js 里 app.use(router) 之前已经 await userStore.init() 过一次,
  // 这里再次 init 是 idempotent 兜底 — 防止以后有人把 main.js 里的 init 挪走。
  await userStore.init()
})

// P0-1: 全局错误监听 - 将 store 中静默写入的 errorMessage 转为可见的 toast
watch(
  () => chatStore.errorMessage,
  (msg) => {
    if (!msg) return
    ElMessage.error({
      message: msg,
      duration: 5000,
      showClose: true,
    })
    // 消费后立刻清空，避免下次重复弹出
    chatStore.errorMessage = ''
  }
)
</script>

<template>
  <el-config-provider>
    <router-view></router-view>
  </el-config-provider>
</template>

<style>
/* App 顶级不做限制，全局样式见 assets/styles/global.css */
</style>
