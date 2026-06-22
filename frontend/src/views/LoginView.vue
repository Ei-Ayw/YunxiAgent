<!--
  视图: LoginView.vue

  功能描述: 登录/注册页(改进版)。
  - 登录:username + password
  - 注册:username + password + display_name(可选)
  - 错误状态 / 倒计时 / 重定向保留 / 密码可见切换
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
const username = ref('demo')
const password = ref('123456')
const displayName = ref('')
const showPassword = ref(false)
const isSubmitting = ref(false)
const submitCountdown = ref(0)
let countdownTimer = null

const submitLabel = computed(() => (mode.value === 'login' ? '登录' : '注册并登录'))
const switchLabel = computed(() =>
  mode.value === 'login' ? '还没有账号?去注册' : '已有账号?去登录'
)
const tagline = computed(() =>
  mode.value === 'login' ? '登录后开始与 Yunxi 对话' : '创建账号即可拥有自己的 Agent'
)

// 已被路由守卫跳转过来的,redirect 参数带回原目标(防开放重定向)
const redirectPath = computed(() => {
  const r = route.query.redirect
  let path = Array.isArray(r) ? r[0] || '/' : r || '/'
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) {
    path = '/'
  }
  return path
})

// 若已有 token,直接进主页
onMounted(() => {
  if (userStore.currentUser?.id) {
    router.replace(redirectPath.value)
  }
})

const _validateForm = () => {
  const name = username.value.trim()
  if (!name) { ElMessage.warning('请输入用户名'); return null }
  if (name.length < 2) { ElMessage.warning('用户名至少 2 个字符'); return null }
  if (name.length > 32) { ElMessage.warning('用户名最多 32 个字符'); return null }
  const pw = password.value
  if (!pw) { ElMessage.warning('请输入密码'); return null }
  if (pw.length < 6) { ElMessage.warning('密码至少 6 个字符'); return null }
  if (pw.length > 64) { ElMessage.warning('密码最多 64 个字符'); return null }
  if (mode.value === 'register') {
    const dn = displayName.value.trim()
    if (dn && dn.length > 32) { ElMessage.warning('显示名最多 32 个字符'); return null }
  }
  return { username: name, password: pw, displayName: displayName.value.trim() }
}

const _startCountdown = (sec) => {
  submitCountdown.value = sec
  if (countdownTimer) clearInterval(countdownTimer)
  countdownTimer = setInterval(() => {
    if (submitCountdown.value <= 1) {
      clearInterval(countdownTimer)
      countdownTimer = null
      submitCountdown.value = 0
    } else {
      submitCountdown.value -= 1
    }
  }, 1000)
}

const onSwitchMode = () => {
  mode.value = mode.value === 'login' ? 'register' : 'login'
  isSubmitting.value = false
  submitCountdown.value = 0
  // 切换模式时清空密码(注册新账号不应该继承登录态的密码)
  password.value = ''
}

const onSubmit = async () => {
  const v = _validateForm()
  if (!v) return
  isSubmitting.value = true
  try {
    if (mode.value === 'login') {
      await userStore.login(v.username, v.password)
    } else {
      await userStore.register(v.username, v.password, v.displayName)
    }
    try {
      await chatStore.refreshSessionList()
    } catch (e) {
      console.error('加载会话列表失败:', e)
    }
    ElMessage.success(mode.value === 'login' ? `欢迎回来,${userStore.currentUser.username}` : `账号创建成功,欢迎 ${userStore.currentUser.username}`)
    router.replace(redirectPath.value)
  } catch (e) {
    const msg = e?.response?.data?.detail?.error || e?.message || (mode.value === 'login' ? '登录失败' : '注册失败')
    ElMessage.error(msg)
    // 429/500 触发 3 秒倒计时避免重复点击
    if (e?.response?.status === 429 || e?.response?.status >= 500) {
      _startCountdown(3)
    }
  } finally {
    isSubmitting.value = false
  }
}

const onForgotPassword = () => {
  ElMessage.info('请联系管理员重置密码(简化版鉴权不开放自助找回)')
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

      <!-- 演示账号提示(客户演示模式) -->
      <div v-if="mode === 'login'" class="demo-hint">
        <span class="demo-hint-icon">💡</span>
        <span class="demo-hint-text">
          演示账号已预填,直接点击
          <strong>登录</strong>
          即可
        </span>
      </div>

      <form class="login-form" @submit.prevent="onSubmit" autocomplete="on">
        <label class="field">
          <span class="field-label">用户名</span>
          <input
            v-model="username"
            class="field-input"
            type="text"
            placeholder="2-32 字符,如 alice"
            :autocomplete="mode === 'login' ? 'username' : 'username'"
            :name="mode === 'login' ? 'username' : 'username'"
            autofocus
            maxlength="32"
            :disabled="isSubmitting"
            required
          />
        </label>

        <label v-if="mode === 'register'" class="field">
          <span class="field-label">显示名 <span class="optional">(可选,留空=用用户名)</span></span>
          <input
            v-model="displayName"
            class="field-input"
            type="text"
            placeholder="如 设计师小王"
            autocomplete="nickname"
            name="nickname"
            maxlength="32"
            :disabled="isSubmitting"
          />
        </label>

        <label class="field">
          <span class="field-label">密码</span>
          <div class="password-wrap">
            <input
              v-model="password"
              class="field-input password-input"
              :type="showPassword ? 'text' : 'password'"
              :placeholder="mode === 'register' ? '至少 6 个字符' : '请输入密码'"
              :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
              :name="mode === 'login' ? 'current-password' : 'new-password'"
              maxlength="64"
              :disabled="isSubmitting"
              required
            />
            <button
              type="button"
              class="toggle-eye"
              :disabled="isSubmitting"
              @click="showPassword = !showPassword"
              :aria-label="showPassword ? '隐藏密码' : '显示密码'"
            >
              <svg v-if="!showPassword" width="18" height="18" viewBox="0 0 24 24" fill="none"
                stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>
                <circle cx="12" cy="12" r="3"/>
              </svg>
              <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none"
                stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/>
                <line x1="1" y1="1" x2="23" y2="23"/>
              </svg>
            </button>
          </div>
        </label>

        <div v-if="mode === 'login'" class="forgot-row">
          <button type="button" class="link-btn" :disabled="isSubmitting" @click="onForgotPassword">
            忘记密码?
          </button>
        </div>

        <button class="primary-btn" type="submit" :disabled="isSubmitting || submitCountdown > 0">
          <span v-if="!isSubmitting && submitCountdown === 0">{{ submitLabel }}</span>
          <span v-else-if="isSubmitting" class="loading">
            <svg class="spin" width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <circle cx="7" cy="7" r="5" stroke="currentColor" stroke-width="1.8"
                stroke-dasharray="22" stroke-dashoffset="8" stroke-linecap="round" fill="none"/>
            </svg>
            {{ mode === 'login' ? '正在登录…' : '正在创建账号…' }}
          </span>
          <span v-else class="loading">
            操作过快,{{ submitCountdown }}s 后重试
          </span>
        </button>

        <button type="button" class="switch-btn" :disabled="isSubmitting" @click="onSwitchMode">
          {{ switchLabel }}
        </button>
      </form>

      <p class="hint">
        <span v-if="mode === 'login'">登录即视为同意《服务协议》;生产环境会接密码 + 邮箱验证。</span>
        <span v-else>注册后会立即登录;请使用 6+ 字符密码(数字/字母/符号皆可)。</span>
      </p>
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
  padding: 48px 44px 36px;
  border-radius: 22px;
  box-shadow: var(--shadow-lg);
  text-align: center;
}

.brand-row {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-bottom: 8px;
}

.brand-mark {
  width: 38px;
  height: 38px;
  border-radius: 11px;
  background: linear-gradient(135deg, #0071e3 0%, #5e5ce6 100%);
  color: #fff;
  font-weight: 700;
  font-size: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 4px 12px rgba(0, 113, 227, 0.32);
  font-family: -apple-system, BlinkMacSystemFont, 'DM Sans', sans-serif;
}

.brand-title {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.025em;
  font-family: -apple-system, BlinkMacSystemFont, 'DM Sans', sans-serif;
}

.tagline {
  margin: 0 0 16px;
  color: var(--text-secondary);
  font-size: 13.5px;
  letter-spacing: -0.01em;
}

/* 演示账号提示 — 客户演示用 */
.demo-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  margin-bottom: 20px;
  background: rgba(0, 113, 227, 0.08);
  border: 1px solid rgba(0, 113, 227, 0.2);
  border-radius: 10px;
  font-size: 13px;
  color: var(--accent);
}
.demo-hint-icon {
  font-size: 16px;
  flex-shrink: 0;
}
.demo-hint-text strong {
  font-weight: 600;
  margin: 0 2px;
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  text-align: left;
}

.field-label {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--text-secondary);
  letter-spacing: 0.02em;
  text-transform: uppercase;
  padding-left: 4px;
  display: flex;
  align-items: center;
  gap: 6px;
}

.optional {
  font-size: 10.5px;
  color: var(--text-tertiary);
  text-transform: none;
  font-weight: 400;
  letter-spacing: 0;
}

.field-input {
  appearance: none;
  width: 100%;
  height: 44px;
  padding: 0 14px;
  border: 1px solid var(--border-strong);
  border-radius: 11px;
  background: rgba(255, 255, 255, 0.85);
  font-size: 14.5px;
  font-family: inherit;
  color: var(--text-primary);
  letter-spacing: -0.01em;
  transition: all 0.18s ease;
  box-sizing: border-box;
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

.field-input:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.password-wrap {
  position: relative;
}

.password-input {
  padding-right: 44px;
}

.toggle-eye {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  background: none;
  border: none;
  color: var(--text-secondary);
  cursor: pointer;
  padding: 6px 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  transition: all 0.15s ease;
}

.toggle-eye:hover:not(:disabled) {
  color: var(--accent);
  background: var(--accent-light);
}

.toggle-eye:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.forgot-row {
  display: flex;
  justify-content: flex-end;
  margin-top: -2px;
}

.link-btn {
  background: none;
  border: none;
  color: var(--accent);
  font-size: 12.5px;
  cursor: pointer;
  padding: 4px 6px;
  font-family: inherit;
  border-radius: 4px;
  transition: background 0.15s ease;
}

.link-btn:hover:not(:disabled) {
  background: var(--accent-light);
}

.primary-btn {
  margin-top: 4px;
  height: 46px;
  border: none;
  border-radius: 11px;
  background: linear-gradient(135deg, #0071e3 0%, #005bb5 100%);
  color: #fff;
  font-size: 15px;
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
  margin-top: 2px;
  background: none;
  border: none;
  color: var(--accent);
  font-size: 13px;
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
  margin: 20px 0 0;
  font-size: 11px;
  color: var(--text-tertiary);
  line-height: 1.5;
  letter-spacing: -0.01em;
}
</style>
