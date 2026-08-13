<template>
  <main class="auth-page">
    <section class="auth-panel" aria-labelledby="reset-title">
      <router-link class="back-link" to="/login">返回登录</router-link>
      <h1 id="reset-title">找回密码</h1>
      <p class="subtitle">{{ stepDescription }}</p>

      <div class="steps" aria-label="重置进度">
        <span v-for="number in 3" :key="number" :class="{ active: step >= number }">{{ number }}</span>
      </div>

      <form v-if="step === 1" @submit.prevent="sendCode">
        <label for="reset-email">邮箱</label>
        <input id="reset-email" v-model.trim="email" type="email" autocomplete="email" placeholder="请输入注册邮箱" required />
        <MessageState />
        <button type="submit" :disabled="loading">{{ loading ? '发送中...' : '发送验证码' }}</button>
      </form>

      <form v-else-if="step === 2" @submit.prevent="verifyCode">
        <label for="reset-code">6 位验证码</label>
        <input id="reset-code" v-model.trim="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]{6}" placeholder="请输入邮件中的验证码" required />
        <MessageState />
        <button type="submit" :disabled="loading">{{ loading ? '验证中...' : '验证验证码' }}</button>
        <button class="text-button" type="button" :disabled="loading" @click="sendCode">重新发送</button>
      </form>

      <form v-else @submit.prevent="submitPassword">
        <label for="new-password">新密码</label>
        <input id="new-password" v-model="newPassword" type="password" autocomplete="new-password" placeholder="至少 8 位，含字母、数字和特殊字符" required />
        <label for="confirm-password">确认新密码</label>
        <input id="confirm-password" v-model="confirmPassword" type="password" autocomplete="new-password" placeholder="再次输入新密码" required />
        <MessageState />
        <button type="submit" :disabled="loading">{{ loading ? '重置中...' : '重置密码' }}</button>
      </form>
    </section>
  </main>
</template>

<script setup>
import { computed, defineComponent, h, ref } from 'vue'
import { useRouter } from 'vue-router'
import { resetPassword, sendPasswordResetCode, verifyPasswordResetCode } from '../api/auth'

const router = useRouter()
const step = ref(1)
const email = ref('')
const code = ref('')
const resetToken = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const loading = ref(false)
const error = ref('')
const success = ref('')

const stepDescription = computed(() => [
  '验证码将发送到你的注册邮箱',
  `验证码已发送至 ${email.value}`,
  '设置一个新的登录密码'
][step.value - 1])

const MessageState = defineComponent(() => () => [
  error.value ? h('p', { class: 'error', role: 'alert' }, error.value) : null,
  success.value ? h('p', { class: 'success', role: 'status' }, success.value) : null
])

function clearMessage() {
  error.value = ''
  success.value = ''
}

async function sendCode() {
  clearMessage()
  loading.value = true
  try {
    await sendPasswordResetCode(email.value)
    step.value = 2
    success.value = '验证码已发送，请检查邮箱'
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function verifyCode() {
  clearMessage()
  loading.value = true
  try {
    const result = await verifyPasswordResetCode(email.value, code.value)
    resetToken.value = result.reset_token
    step.value = 3
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function submitPassword() {
  clearMessage()
  if (newPassword.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  loading.value = true
  try {
    await resetPassword(resetToken.value, newPassword.value, confirmPassword.value)
    router.replace({ path: '/login', query: { reset: 'success' } })
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.auth-page { min-height: 100vh; display: grid; place-items: center; padding: 24px; background: #f4f6f8; }
.auth-panel { width: min(100%, 420px); padding: 36px; background: #fff; border: 1px solid #e2e7ec; border-radius: 8px; box-shadow: 0 12px 32px rgba(20, 32, 45, 0.08); }
.back-link { color: #4f46e5; font-size: 14px; text-decoration: none; }
h1 { margin: 22px 0 6px; color: #1f2937; font-size: 26px; letter-spacing: 0; }
.subtitle { min-height: 21px; margin: 0 0 22px; color: #64748b; font-size: 14px; }
.steps { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 26px; }
.steps span { display: grid; place-items: center; height: 4px; overflow: hidden; color: transparent; background: #dbe2e8; }
.steps span.active { background: #4f46e5; }
form { display: grid; gap: 10px; }
label { margin-top: 4px; color: #374151; font-size: 14px; font-weight: 600; }
input { width: 100%; min-height: 44px; padding: 10px 13px; border: 1px solid #d7dee5; border-radius: 6px; background: #fff; color: #111827; font-size: 14px; outline: none; }
input:focus { border-color: #4f46e5; box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.12); }
button { min-height: 44px; margin-top: 8px; border: 0; border-radius: 6px; background: #4f46e5; color: #fff; font-size: 15px; font-weight: 600; cursor: pointer; }
button:disabled { cursor: not-allowed; opacity: 0.6; }
.text-button { margin-top: 0; background: transparent; color: #4f46e5; font-size: 14px; }
.error, .success { margin: 2px 0; font-size: 13px; }
.error { color: #dc2626; }
.success { color: #047857; }
@media (max-width: 480px) { .auth-panel { padding: 28px 22px; } }
</style>
