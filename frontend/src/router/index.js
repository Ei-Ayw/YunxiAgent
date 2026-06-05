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

// 路由守卫:未登录跳 /login
router.beforeEach((to, from, next) => {
  // 简易判定:首次访问时 userStore.currentUser 尚未初始化
  // 依赖调用方在 App.vue 中先 await userStore.init()
  const requiresAuth = to.matched.some((r) => r.meta?.requiresAuth)
  if (!requiresAuth) {
    return next()
  }
  // 动态 import userStore,避免循环依赖
  import('../stores/userStore.js').then(({ useUserStore }) => {
    const u = useUserStore()
    if (!u.currentUser) {
      return next({ path: '/login', query: { redirect: to.fullPath } })
    }
    return next()
  }).catch(() => next())
})

export default router
