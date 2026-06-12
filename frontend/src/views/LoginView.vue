<!--
  视图: LoginView.vue

  功能描述: 登录/注册页。
  - 表单内可切换"登录"和"注册"两种模式
  - 简化版后端:仅凭 username 颁发 JWT,无密码
  - Apple 风格:大留白 / 圆角 / 渐变文字 / 居中卡片
-->
<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore } from '../stores/userStore'
import { useChatStore } from '../stores/chatStore'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const chatStore = useChatStore()

const mode = ref('login')  // 'login' | 'register'
const username = ref('')
const isSubmitting = ref(false)

const submitLabel = computed(() => (mode.value === 'login' ? '登录' : '创建账号'))
const switchLabel = computed(() =>
  mode.value === 'login' ? '还没有账号?去注册' : '已有账号?去登录'
)
const tagline = computed(() =>
  mode.value === 'login' ? '登录后开始与 Yunxi 对话' : '取个名字,即可开启你的 Agent'
)

// 已被路由守卫跳转过来的,redirect 参数带回原目标
const redirectPath = computed(() => {
  const r = route.query.redirect
  let path = Array.isArray(r) ? r[0] || '/' : r || '/'
  // 防止开放重定向攻击：只允许内部路径
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) {
    path = '/'
  }
  return path
})

// 若已有 token,直接进主页(避免无意义重输)
onMounted(() => {
  if (userStore.currentUser?.id) {
    router.replace(redirectPath.value)
  }
})

const onSwitchMode = () => {
  mode.value = mode.value === 'login' ? 'register' : 'login'
  isSubmitting.value = false
}

const onSubmit = async () => {
  const name = username.value.trim()
  if (!name) {
    ElMessage.warning('请输入用户名')
    return
  }
  if (name.length < 2) {
    ElMessage.warning('用户名至少 2 个字符')
    return
  }
  isSubmitting.value = true
  try {
    if (mode.value === 'login') {
      await userStore.login(name)
    } else {
      await userStore.register(name)
    }
    // 登录后加载该用户的会话列表
    try {
      await chatStore.refreshSessionList()
    } catch (e) {
      // 加载会话列表失败不应阻塞登录流程
      console.error('加载会话列表失败:', e)
    }
    username.value = ''
    router.replace(redirectPath.value)
  } catch (e) {
    ElMessage.error(e?.message || '登录失败,请重试')
  } finally {
    isSubmitting.value = false
  }
}
</script>

<template>
  <div class="login-view">
    <div class="login-card glass-surface">
      <div class="brand-row">
        <div class="brand-mark">Y</div>
        <h1 class="brand-title accent-gradient-text">Yunxi Agent</h1>
      </div>
      <p class="tagline">{{ tagline }}</p>

      <form class="login-form" @submit.prevent="onSubmit">
        <label class="field">
          <span class="field-label">用户名</span>
          <input
            v-model="username"
            class="field-input"
            type="text"
            placeholder="如 alice / 设计师-小王"
            autocomplete="username"
            autofocus
            maxlength="32"
            :disabled="isSubmitting"
          />
        </label>

        <button class="primary-btn" type="submit" :disabled="isSubmitting">
          <span v-if="!isSubmitting">{{ submitLabel }}</span>
          <span v-else class="loading">
            <svg class="spin" width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <circle cx="7" cy="7" r="5" stroke="currentColor" stroke-width="1.8"
                stroke-dasharray="22" stroke-dashoffset="8" stroke-linecap="round" fill="none"/>
            </svg>
            {{ mode === 'login' ? '正在登录…' : '正在创建…' }}
          </span>
        </button>

        <button type="button" class="switch-btn" :disabled="isSubmitting" @click="onSwitchMode">
          {{ switchLabel }}
        </button>
      </form>

      <p class="hint">当前为简化版鉴权,凭用户名即可登录;生产环境会接密码 + 邮箱验证。</p>
    </div>
  </div>
</template>

<style scoped>
.login-view {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  background:
    radial-gradient(ellipse at top, #e8f1ff 0%, transparent 50%),
    radial-gradient(ellipse at bottom right, #fff1f6 0%, transparent 50%),
    var(--bg-primary);
  padding: 24px;
}

.login-card {
  width: 100%;
  max-width: 420px;
  padding: 56px 48px 44px;
  border-radius: 22px;
  box-shadow: var(--shadow-lg);
  text-align: center;
}

.brand-row {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-bottom: 10px;
}

.brand-mark {
  width: 40px;
  height: 40px;
  border-radius: 12px;
  background: linear-gradient(135deg, #0071e3 0%, #5e5ce6 100%);
  color: #fff;
  font-weight: 700;
  font-size: 22px;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 4px 12px rgba(0, 113, 227, 0.32);
  font-family: -apple-system, BlinkMacSystemFont, 'DM Sans', sans-serif;
}

.brand-title {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.025em;
  font-family: -apple-system, BlinkMacSystemFont, 'DM Sans', sans-serif;
}

.tagline {
  margin: 0 0 32px;
  color: var(--text-secondary);
  font-size: 14.5px;
  letter-spacing: -0.01em;
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: left;
}

.field-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  letter-spacing: 0.02em;
  text-transform: uppercase;
  padding-left: 4px;
}

.field-input {
  appearance: none;
  width: 100%;
  height: 46px;
  padding: 0 16px;
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.85);
  font-size: 15px;
  font-family: inherit;
  color: var(--text-primary);
  letter-spacing: -0.01em;
  transition: all 0.18s ease;
}

.field-input:hover {
  border-color: rgba(0, 0, 0, 0.18);
}

.field-input:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 4px rgba(0, 113, 227, 0.14);
  background: #fff;
}

.field-input::placeholder {
  color: var(--text-tertiary);
}

.primary-btn {
  margin-top: 6px;
  height: 48px;
  border: none;
  border-radius: 12px;
  background: linear-gradient(135deg, #0071e3 0%, #005bb5 100%);
  color: #fff;
  font-size: 15.5px;
  font-weight: 600;
  font-family: inherit;
  letter-spacing: -0.01em;
  cursor: pointer;
  transition: all 0.18s ease;
  box-shadow: 0 4px 14px rgba(0, 113, 227, 0.32);
}

.primary-btn:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 6px 20px rgba(0, 113, 227, 0.4);
}

.primary-btn:active:not(:disabled) {
  transform: translateY(0);
  box-shadow: 0 2px 8px rgba(0, 113, 227, 0.3);
}

.primary-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.loading {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  justify-content: center;
}

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.switch-btn {
  margin-top: 4px;
  background: none;
  border: none;
  color: var(--accent);
  font-size: 13.5px;
  cursor: pointer;
  padding: 6px 8px;
  font-family: inherit;
  letter-spacing: -0.01em;
  border-radius: 6px;
  transition: background 0.15s ease;
}

.switch-btn:hover:not(:disabled) {
  background: var(--accent-light);
}

.switch-btn:disabled {
  color: var(--text-tertiary);
  cursor: not-allowed;
}

.hint {
  margin: 24px 0 0;
  font-size: 11.5px;
  color: var(--text-tertiary);
  line-height: 1.5;
  letter-spacing: -0.01em;
}
</style>
