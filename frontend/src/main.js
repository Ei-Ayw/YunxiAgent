/**
 * 模块: main.js
 *
 * 功能描述: Vue 应用入口文件。
 * P0-5 修复: 改为按需注册 ElementPlus 组件,避免整包引入
 */
import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { createPinia } from 'pinia'

// P0-5: ElementPlus 按需引入
import {
  ElButton,
  ElInput,
  ElMessage,
  ElMessageBox,
  ElConfigProvider,
  ElTooltip,
  ElIcon,
  ElAvatar,
  ElDropdown,
  ElDropdownMenu,
  ElDropdownItem,
  ElDialog,
  ElForm,
  ElFormItem,
  ElPopover,
  ElEmpty,
} from 'element-plus'
// 只引入基础样式,组件样式由按需自动 tree-shake
import 'element-plus/theme-chalk/base.css'

// 加载全局设计系统 (白色调)
import './assets/styles/global.css'

const app = createApp(App)

app.use(createPinia())
app.use(router)

// P0-5: 按需注册组件
app.use(ElConfigProvider)
app.use(ElButton)
app.use(ElInput)
app.use(ElMessage)
app.use(ElMessageBox)
app.use(ElTooltip)
app.use(ElIcon)
app.use(ElAvatar)
app.use(ElDropdown)
app.use(ElDropdownMenu)
app.use(ElDropdownItem)
app.use(ElDialog)
app.use(ElForm)
app.use(ElFormItem)
app.use(ElPopover)
app.use(ElEmpty)

// 移除暗色主题,切换为默认(白色)主题
document.documentElement.classList.remove('dark')

app.mount('#app')
