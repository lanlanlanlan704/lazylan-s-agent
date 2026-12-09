<script setup>
// 登录页：调用 POST /api/v1/auth/login，成功后回大屏，登录态可保持 7 天。
// 深色科技大屏风，与数字孪生/IOC 大屏视觉统一。样式与注册页共用 auth.css。
//
// 身份 Tab（学生 / 教师 / 游客）只是**输入引导**，不是权限：
//   - 学生、教师、管理员都是校内账号，后端查 users 表，靠 role 字段区分；
//   - 游客查 visitors 表（手机号）；
//   - 最终看到哪个界面，一律以后端返回的 role 为准，选错 Tab 不会登不进去。
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ensureUser, login } from '../../api/index'

const router = useRouter()
const route = useRoute()

// 从忘记密码页跳回来时，带上手机号并自动切到游客
const phoneFromReset = typeof route.query.phone === 'string' ? route.query.phone : ''

const ROLES = [
  { key: 'student', label: '学生', accountLabel: '学号', placeholder: '请输入学号' },
  { key: 'teacher', label: '教师', accountLabel: '工号', placeholder: '请输入工号' },
  { key: 'visitor', label: '游客', accountLabel: '手机号', placeholder: '请输入手机号' }
]

const role = ref(
  route.query.role === 'admin'
    ? 'admin'
    : route.query.visitor === '1' || phoneFromReset
      ? 'visitor'
      : 'student'
)

const username = ref(phoneFromReset)
const password = ref('')
const loading = ref(false)
const errorMsg = ref('')
// 校内账号点了「忘记密码」后的提示：没有手机号，只能找管理员
const adminHint = ref('')

const isVisitor = computed(() => role.value === 'visitor')
const isAdmin = computed(() => role.value === 'admin')
const currentRole = computed(() => ROLES.find((r) => r.key === role.value) || null)
// 账号一栏的标题：管理员复用「账号」
const accountLabel = computed(() => (isAdmin.value ? '账号' : currentRole.value ? currentRole.value.accountLabel : '账号'))
const accountPlaceholder = computed(() =>
  isAdmin.value ? '请输入管理员账号' : currentRole.value ? currentRole.value.placeholder : '请输入账号'
)

function switchRole(key) {
  if (role.value === key) return
  role.value = key
  errorMsg.value = ''
  adminHint.value = ''
  password.value = ''
}

// 管理员入口弱化：不占一级 Tab，点小字才切过去
function enterAdmin() {
  switchRole('admin')
}

// 忘记密码：只有游客能自助重置（手机号 + 验证码），校内账号只能找管理员
function handleForgot() {
  if (isVisitor.value) {
    adminHint.value = ''
    router.push('/forgot')
    return
  }
  adminHint.value = '校内账号（学号 / 工号）没有绑定手机号，请联系管理员重置密码'
}

async function handleLogin() {
  errorMsg.value = ''
  adminHint.value = ''

  if (!username.value.trim()) {
    errorMsg.value = `请输入${accountLabel.value}`
    return
  }
  if (!password.value) {
    errorMsg.value = '请输入密码'
    return
  }

  loading.value = true
  try {
    const res = await login(username.value.trim(), password.value, isVisitor.value ? 'visitor' : 'user')
    if (res.code === 0) {
      // 把角色写进内存，大屏据此切换界面；后端返回的 role 才是准的
      await ensureUser()
      const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : ''
      router.push(redirect || '/profile')
    } else {
      // 后端返回业务错误（如账号密码错误 code=1003）
      errorMsg.value = res.message || '登录失败'
      // 输的是手机号却选了学生/教师 Tab：提示切到游客，避免用户以为是密码错
      if (!isVisitor.value && /^1\d{10}$/.test(username.value.trim())) {
        errorMsg.value = '这是一串手机号。校外访客请切到「游客」Tab 登录'
      }
    }
  } catch (e) {
    errorMsg.value = '网络异常，请稍后重试'
  } finally {
    loading.value = false
  }
}

// 回车也可触发登录
function handleKeyup(e) {
  if (e.key === 'Enter') handleLogin()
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
          <h1>智慧浙科 · 办公 Agent</h1>
          <p>ZUST Smart Campus Office Agent</p>
        </div>
      </div>

      <!-- 身份选择：三个一级 Tab，管理员走右下角小入口 -->
      <div v-if="!isAdmin" class="role-tabs">
        <button
          v-for="r in ROLES"
          :key="r.key"
          type="button"
          class="role-tab"
          :class="{ active: role === r.key }"
          @click="switchRole(r.key)"
        >{{ r.label }}</button>
      </div>

      <div class="form">
        <!-- 管理员模式：顶上有返回三个身份 Tab 的提示 -->
        <div v-if="isAdmin" class="admin-mode">
          <span>管理员登录</span>
          <button type="button" class="admin-back" @click="switchRole('student')">返回</button>
        </div>

        <div class="field">
          <label>{{ accountLabel }}</label>
          <input
            v-model="username"
            type="text"
            :placeholder="accountPlaceholder"
            autocomplete="username"
            @keyup="handleKeyup"
          />
        </div>
        <div class="field">
          <label>密码</label>
          <input
            v-model="password"
            type="password"
            placeholder="请输入密码"
            autocomplete="current-password"
            @keyup="handleKeyup"
          />
        </div>

        <p v-if="errorMsg" class="error">{{ errorMsg }}</p>

        <button class="submit" :disabled="loading" @click="handleLogin">
          {{ loading ? '登录中…' : '登 录' }}
        </button>
      </div>

      <!-- 忘记密码：游客可用手机号自助重置，校内账号提示联系管理员 -->
      <button class="switch" @click="handleForgot">
        {{ isVisitor ? '忘记密码？用手机号重置' : '忘记密码？校内账号请联系管理员' }}
      </button>
      <p v-if="adminHint" class="admin-hint">{{ adminHint }}</p>

      <!-- 游客才有注册入口 -->
      <button v-if="isVisitor" class="switch" @click="router.push('/register')">没有账号？游客注册</button>

      <!-- 管理员入口：弱化的一行小字 -->
      <button v-if="!isAdmin" class="admin-entry" type="button" @click="enterAdmin">管理员登录</button>
    </div>
  </div>
</template>

<style scoped src="./auth.css"></style>

<style scoped>
/* 身份切换 Tab */
.role-tabs {
  display: flex;
  gap: 6px;
  margin: 4px 0 18px;
  padding: 4px;
  background: rgba(15, 23, 42, 0.6);
  border: 1px solid rgba(56, 130, 246, 0.22);
  border-radius: 10px;
}
.role-tab {
  flex: 1;
  padding: 8px 0;
  font-size: 13px;
  color: #94a3b8;
  background: transparent;
  border: none;
  border-radius: 7px;
  cursor: pointer;
  transition: all 0.18s;
}
.role-tab:hover { color: #cbd5e1; }
.role-tab.active {
  color: #e0f2fe;
  background: linear-gradient(135deg, rgba(56, 189, 248, 0.28), rgba(34, 211, 238, 0.18));
  box-shadow: inset 0 0 0 1px rgba(56, 189, 248, 0.45);
}

/* 管理员模式提示条 */
.admin-mode {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
  padding: 7px 12px;
  font-size: 12px;
  color: #c4b5fd;
  background: rgba(139, 92, 246, 0.1);
  border: 1px solid rgba(139, 92, 246, 0.32);
  border-radius: 8px;
}
.admin-back {
  font-size: 12px;
  color: #a5b4fc;
  background: transparent;
  border: none;
  cursor: pointer;
}
.admin-back:hover { color: #e0e7ff; }

/* 校内账号点「忘记密码」后的提示：弱化的说明文字，不抢登录按钮的注意力 */
.admin-hint {
  margin: 8px 0 0;
  padding: 8px 12px;
  font-size: 12px;
  line-height: 1.6;
  color: #fbbf24;
  text-align: center;
  background: rgba(251, 191, 36, 0.08);
  border: 1px solid rgba(251, 191, 36, 0.28);
  border-radius: 8px;
}

.switch.subtle { opacity: 0.75; }

/* 管理员入口：右下角小字，弱化到不干扰普通用户 */
.admin-entry {
  display: block;
  margin: 14px 0 0 auto;
  padding: 2px 0;
  font-size: 11px;
  color: #475569;
  background: transparent;
  border: none;
  cursor: pointer;
  transition: color 0.2s;
}
.admin-entry:hover { color: #94a3b8; }
</style>