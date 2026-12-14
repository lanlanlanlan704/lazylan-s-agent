<script setup>
// 游客注册页：复用登录页的视觉（auth.css），调用 POST /api/v1/auth/register。
// 游客是校外人员，单独用手机号 + 验证码注册，存在 visitors 表里；校内账号由管理员添加。
// 验证码目前走模拟通道：后端会把码放在 mock_code 里返回，页面上直接提示，方便演示。
import { onBeforeUnmount, ref } from 'vue'
import { useRouter } from 'vue-router'
import { register, sendVisitorCode } from '../../../api/index'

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
  if (!password.value) return '请输入密码'
  if (password.value.length < 6) return '密码至少 6 位'
  if (password.value !== confirm.value) return '两次输入的密码不一致'
  return ''
}

async function handleRegister() {
  errorMsg.value = validate()
  if (errorMsg.value) return

  loading.value = true
  try {
    const res = await register(phone.value.trim(), password.value, code.value.trim())
    if (res.code === 0) {
      // 注册即登录，直接进个人空间
      router.push('/profile')
    } else {
      errorMsg.value = res.message || '注册失败'
    }
  } catch (e) {
    errorMsg.value = '网络异常，请稍后重试'
  } finally {
    loading.value = false
  }
}

function handleKeyup(e) {
  if (e.key === 'Enter') handleRegister()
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
          <h1>游客注册</h1>
          <p>智慧浙科 · 办公 Agent</p>
        </div>
      </div>

      <div class="form">
        <div class="field">
          <label>手机号</label>
          <input
            v-model="phone"
            type="tel"
            placeholder="请输入 11 位手机号"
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
          <label>密码</label>
          <input
            v-model="password"
            type="password"
            placeholder="至少 6 位"
            autocomplete="new-password"
            @keyup="handleKeyup"
          />
        </div>
        <div class="field">
          <label>确认密码</label>
          <input
            v-model="confirm"
            type="password"
            placeholder="再输入一次密码"
            autocomplete="new-password"
            @keyup="handleKeyup"
          />
        </div>

        <p v-if="errorMsg" class="error">{{ errorMsg }}</p>

        <button class="submit" :disabled="loading" @click="handleRegister">
          {{ loading ? '注册中…' : '注 册' }}
        </button>
      </div>

      <div class="hint">游客账号用手机号登录，校内账号由管理员开通</div>
      <button class="switch" @click="router.push('/login')">已有账号？去登录</button>
    </div>
  </div>
</template>

<style scoped src="../auth.css"></style>
