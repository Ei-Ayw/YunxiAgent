<!--
  组件: App.vue

  功能描述: 根组件。
  作为应用的顶级容器，配置 Element Plus 全局设置，
  并挂载路由视图。
-->
<script setup>
</script>

<template>
  <el-config-provider>
    <router-view></router-view>
  </el-config-provider>
</template>

<style>
/* App 顶级不做限制，全局样式见 assets/styles/global.css */
</style>
