/**
 * 模块: main.js
 *
 * 功能描述: Vue 应用入口文件。
 * 注册全局插件（Pinia 状态管理、Vue Router 路由、Element Plus 组件库），
 * 加载自定义全局样式并启用暗色主题模式。
 */
import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { createPinia } from 'pinia'

// Element Plus 组件库及样式
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'

// 项目自定义全局样式（暗色主题、玻璃拟物化等）
import './assets/styles/global.css'

const app = createApp(App)

// 注册全局插件
app.use(createPinia())
app.use(router)
app.use(ElementPlus)

// 启用 Element Plus 暗色主题
document.documentElement.classList.add('dark')

// 挂载应用
app.mount('#app')
