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
  ElDrawer,
  ElForm,
  ElFormItem,
  ElPopover,
  ElEmpty,
  ElCard,
  ElTag,
  ElTable,
  ElTableColumn,
  ElTabs,
  ElTabPane,
  ElAlert,
  ElSelect,
  ElOption,
  ElUpload,
} from 'element-plus'
// 只引入基础样式,组件样式由按需自动 tree-shake
import 'element-plus/theme-chalk/base.css'
// 按需引入: ElMessageBox / ElMessage 等命令式组件的样式不会自动注入,需手动引入
import 'element-plus/theme-chalk/el-message-box.css'
import 'element-plus/theme-chalk/el-message.css'
import 'element-plus/theme-chalk/el-button.css'
import 'element-plus/theme-chalk/el-input.css'
import 'element-plus/theme-chalk/el-overlay.css'

// 加载全局设计系统 (白色调)
import './assets/styles/global.css'

const app = createApp(App)
const pinia = createPinia()

// P0-修复: 全局 errorHandler 兜底,防止子组件 throw 时 <router-view> 白屏。
// 报错时弹出 ElMessage.toast 而非无声崩溃。
app.config.errorHandler = (err, instance, info) => {
  // eslint-disable-next-line no-console
  console.error('[Vue Global Error]', err, info)
  try {
    ElMessage.error(`组件错误: ${err?.message || String(err)}`)
  } catch (_) {
    /* ElMessage 不可用时忽略 */
  }
}

// P0-修复: 全局未处理 Promise rejection 兜底(异步组件 throw 不走 errorHandler)
window.addEventListener('unhandledrejection', (event) => {
  // eslint-disable-next-line no-console
  console.error('[Unhandled Promise Rejection]', event.reason)
  try {
    ElMessage.error(`异步错误: ${event.reason?.message || String(event.reason)}`)
  } catch (_) {
    /* ignore */
  }
})

// 关键: 先装 Pinia,再装 router(否则 router 守卫里 useStore 拿不到)
app.use(pinia)

// P0-修复: 路由守卫跑之前,先 restoreSession(localStorage → currentUser)。
// 否则守卫的"未登录"判定会早于 init,导致未登录用户也能进 ChatView。
// 这里同步阻塞到 store 初始化完成,再走 router 安装。
import { useUserStore } from './stores/userStore.js'
const userStore = useUserStore()
await userStore.init()

app.use(router)

// P0-拦截: 任何 API 401 → 自动清 localStorage + 跳 /login。
// agent.js 里的 checkStatus 派发 'yunxi:auth-401' 事件,这里响应。
window.addEventListener('yunxi:auth-401', async () => {
  try {
    if (userStore.currentUser) {
      // 静默登出(避免弹窗),然后跳 /login
      await userStore.logout({ silent: true })
    }
  } catch (_) { /* ignore */ }
  // 强制跳登录页(无论当前在哪) —— 使用已导入的 router 实例,而非 useRouter()
  try {
    if (router.currentRoute.value.path !== '/login') {
      router.replace('/login')
    }
  } catch (_) { /* router 不可用时忽略 */ }
})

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
app.use(ElDrawer)
app.use(ElForm)
app.use(ElFormItem)
app.use(ElPopover)
app.use(ElEmpty)
app.use(ElCard)
app.use(ElTag)
app.use(ElTable)
app.use(ElTableColumn)
app.use(ElTabs)
app.use(ElTabPane)
app.use(ElAlert)
app.use(ElSelect)
app.use(ElOption)
app.use(ElUpload)

// 移除暗色主题,切换为默认(白色)主题
document.documentElement.classList.remove('dark')

app.mount('#app')
