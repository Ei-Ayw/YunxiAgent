<!--
  组件: App.vue
  
  功能描述: 根组件。已适配 Phase 6: 多用户初始化逻辑。
-->
<script setup>
import { onMounted } from 'vue'
import { useUserStore } from './stores/userStore'

const userStore = useUserStore()

onMounted(async () => {
  // 核心初始化：加载用户列表与当前选中的 User
  await userStore.init()
})
</script>

<template>
  <el-config-provider>
    <router-view></router-view>
  </el-config-provider>
</template>

<style>
/* App 顶级不做限制，全局样式见 assets/styles/global.css */
</style>
