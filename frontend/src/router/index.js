/**
 * 模块: router/index.js
 *
 * 功能描述: 路由配置。
 * P0-2 修复:
 *   - 全部路由使用 () => import(...) 动态 import,实现懒加载
 *   - 加 catch-all 404 路由
 *   - 加 beforeEach 守卫:未登录跳 /login
 * P0-修复: 不再动态 import userStore。main.js 在 app.use(router) 之前已经
 *          await userStore.init() 完了,store 处于 ready 状态,守卫能直接拿到 currentUser。
 */
import { createRouter, createWebHistory } from 'vue-router'
import { useUserStore } from '../stores/userStore.js'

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
// 关键: main.js 已经 await userStore.init() 完毕,这里 useUserStore() 拿到的是
// 真正已恢复的 currentUser,不会再有时序坑。
router.beforeEach((to) => {
  const u = useUserStore()
  const isLoggedIn = !!u.currentUser

  // 已登录用户访问 /login，重定向到首页
  if (to.path === '/login' && isLoggedIn) {
    return { path: '/' }
  }

  const requiresAuth = to.matched.some((r) => r.meta?.requiresAuth)
  if (!requiresAuth) return true

  if (!isLoggedIn) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  return true
})

export default router
