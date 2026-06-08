/**
 * 模块: router/index.js
 *
 * 功能描述: 路由配置。
 * P0-2 修复:
 *   - 全部路由使用 () => import(...) 动态 import,实现懒加载
 *   - 加 catch-all 404 路由
 *   - 加 beforeEach 守卫:未登录跳 /login
 */
import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  {
    path: '/',
    name: 'chat',
    component: () => import('../views/ChatView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/LoginView.vue'),
  },
  // 404 兜底路由
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('../views/NotFoundView.vue'),
  },
]

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
})

// 路由守卫:未登录跳 /login (Vue Router 4 推荐 return 而非 next())
router.beforeEach(async (to) => {
  const requiresAuth = to.matched.some((r) => r.meta?.requiresAuth)
  if (!requiresAuth) return true
  // 动态 import userStore,避免循环依赖
  try {
    const { useUserStore } = await import('../stores/userStore.js')
    const u = useUserStore()
    if (!u.currentUser) {
      return { path: '/login', query: { redirect: to.fullPath } }
    }
    return true
  } catch (_) {
    // userStore import 失败时,放行由 App.vue 的 init 处理
    return true
  }
})

export default router
