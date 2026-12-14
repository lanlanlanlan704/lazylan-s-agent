<script setup>
// 忘记密码页：游客用手机号 + 短信验证码重置密码。
// 调用 POST /api/v1/auth/visitor/code 取码，再调 POST /api/v1/auth/password/reset。
// 只有游客账号绑定了手机号；校内师生账号请联系管理员处理。
// 视觉与登录 / 注册页共用 auth.css。
import { onBeforeUnmount, ref } from 'vue'
import { useRouter } from 'vue-router'
import { resetPassword, sendVisitorCode } from '../../../api/index'

const router = useRouter()

// 11 位手机号，1 开头，第二位 3-9
const PHONE_RE = /^1[3-9]\d{9}$/

const phone = ref('')
const code = ref('')
const password = ref('')
const confirm = ref('')
const loading = ref(false)
const sending = ref(false)
const countdown = ref(0)
const demoCode = ref('')
const errorMsg = ref('')
const done = ref(false)

let timer = null

function startCountdown(seconds) {
  countdown.value = seconds
  clearInterval(timer)
  timer = setInterval(() => {
    countdown.value -= 1
    if (countdown.value <= 0) clearInterval(timer)
  }, 1000)
}

onBeforeUnmount(() => clearInterval(timer))

async function handleSendCode() {
  const value = phone.value.trim()
  if (!PHONE_RE.test(value)) {
    errorMsg.value = '请先填写 11 位手机号'
    return
  }

  errorMsg.value = ''
  sending.value = true
  try {
    const res = await sendVisitorCode(value)
    if (res.code === 0) {
      // 模拟通道：后端把验证码一起返回，直接显示出来
      demoCode.value = res.data.mock_code || ''
      startCountdown(res.data.cooldown || 60)
    } else {
      errorMsg.value = res.message || '验证码发送失败'
    }
  } catch (e) {
    errorMsg.value = '网络异常，请稍后重试'
  } finally {
    sending.value = false
  }
}

function validate() {
  const value = phone.value.trim()
  if (!value) return '请输入手机号'
  if (!PHONE_RE.test(value)) return '请输入 11 位手机号'
  if (!code.value.trim()) return '请输入验证码'
  if (!/^\d{6}$/.test(code.value.trim())) return '验证码是 6 位数字'
  if (!password.value) return '请输入新密码'
  if (password.value.length < 6) return '新密码至少 6 位'
  if (password.value !== confirm.value) return '两次输入的密码不一致'
  return ''
}

async function handleReset() {
  errorMsg.value = validate()
  if (errorMsg.value) return

  loading.value = true
  try {
    const res = await resetPassword(
      phone.value.trim(),
      code.value.trim(),
      password.value
    )
    if (res.code === 0) {
      done.value = true
    } else {
      errorMsg.value = res.message || '重置失败'
    }
  } catch (e) {
    errorMsg.value = '网络异常，请稍后重试'
  } finally {
    loading.value = false
  }
}

function handleKeyup(e) {
  if (e.key === 'Enter') handleReset()
}

// 重置成功后回登录页，顺手把手机号带过去并勾上游客登录
function goLogin() {
  router.push({ path: '/login', query: { visitor: '1', phone: phone.value.trim() } })
}
</script>

<template>
  <div class="login-page">
    <!-- 背景科技光效 -->
    <div class="bg-grid"></div>
    <div class="bg-glow glow-1"></div>
    <div class="bg-glow glow-2"></div>

    <div class="login-card">
      <div class="brand">
        <div class="brand-icon">浙</div>
        <div class="brand-text">
          <h1>忘记密码</h1>
          <p>智慧浙科 · 办公 Agent</p>
        </div>
      </div>

      <!-- 重置成功：只留一个回登录的入口 -->
      <div v-if="done" class="form">
        <p class="success">密码已重置，请用新密码重新登录。</p>
        <button class="submit" @click="goLogin">去登录</button>
      </div>

      <div v-else class="form">
        <div class="field">
          <label>手机号</label>
          <input
            v-model="phone"
            type="tel"
            placeholder="请输入注册时用的 11 位手机号"
            autocomplete="tel"
            maxlength="11"
            @keyup="handleKeyup"
          />
        </div>

        <div class="field">
          <label>验证码</label>
          <div class="code-row">
            <input
              v-model="code"
              type="text"
              inputmode="numeric"
              placeholder="6 位数字"
              maxlength="6"
              @keyup="handleKeyup"
            />
            <button
              class="code-btn"
              type="button"
              :disabled="sending || countdown > 0"
              @click="handleSendCode"
            >
              {{ countdown > 0 ? `${countdown}s 后重发` : '获取验证码' }}
            </button>
          </div>
          <p v-if="demoCode" class="demo-code">演示验证码：{{ demoCode }}</p>
        </div>

        <div class="field">
          <label>新密码</label>
          <input
            v-model="password"
            type="password"
            placeholder="至少 6 位"
            autocomplete="new-password"
            @keyup="handleKeyup"
          />
        </div>
        <div class="field">
          <label>确认新密码</label>
          <input
            v-model="confirm"
            type="password"
            placeholder="再输入一次新密码"
            autocomplete="new-password"
            @keyup="handleKeyup"
          />
        </div>

        <p v-if="errorMsg" class="error">{{ errorMsg }}</p>

        <button class="submit" :disabled="loading" @click="handleReset">
          {{ loading ? '重置中…' : '重置密码' }}
        </button>
      </div>

      <div class="hint">只支持游客手机号账号；校内师生账号请联系管理员</div>
      <button class="switch" @click="router.push('/login')">想起密码了？返回登录</button>
    </div>
  </div>
</template>

<style scoped src="../auth.css"></style>

<style scoped>
/* 重置成功提示：沿用登录页的深色底，用绿色区分成功态 */
.success {
  margin: 4px 0 18px;
  padding: 12px 14px;
  font-size: 13px;
  line-height: 1.6;
  color: #86efac;
  background: rgba(34, 197, 94, 0.12);
  border: 1px solid rgba(34, 197, 94, 0.35);
  border-radius: 8px;
}
</style>
