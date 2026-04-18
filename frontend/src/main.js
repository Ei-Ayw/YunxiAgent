/**
 * 模块: main.js
 *
 * 功能描述: Vue 应用入口文件。
 * 已升级为 Phase 4: Premium Light Theme.
 */
import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { createPinia } from 'pinia'

// Element Plus 组件库及样式
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'

// 加载全局设计系统 (白色调)
import './assets/styles/global.css'

const app = createApp(App)

app.use(createPinia())
app.use(router)
app.use(ElementPlus)

// 移除暗色主题，切换为默认（白色）主题
document.documentElement.classList.remove('dark')

app.mount('#app')
