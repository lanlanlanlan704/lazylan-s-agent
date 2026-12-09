<script setup>
// 根组件：统一顶栏框架，承载个人空间与跨路由常驻 AI 助手。
import { useRoute, useRouter } from 'vue-router'
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, watch } from 'vue'
import { ensureSession, fetchAvatarUrl, fetchMe, logout } from './api/index'

// AI 助手：挂在框架层（与 /profile 等页面共用同一个实例），
// 这样 Agent 跳页或切换弹窗时浮窗和对话都不会中断。懒加载，不拖慢首屏。
const AiAssistant = defineAsyncComponent(() => import('./views/agent/AiAssistant.vue'))

const route = useRoute()
const router = useRouter()

// 登录/注册/忘记密码等认证页为独立全屏页，不套框架顶栏
const isLogin = computed(() => ['login', 'register', 'forgot'].includes(route.name))
const isStandalone = computed(() => isLogin.value || route.meta.standalone === true)

// 顶栏实时时钟
const now = ref('')
let timer = null

function updateClock() {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  now.value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

// 顶栏右上角的个人空间菜单
const currentUser = ref(null)
// 是否已登录：未登录时大屏仍可看，顶栏只显示「登录」
const loggedIn = ref(false)
const menuOpen = ref(false)
const userMenuRef = ref(null)

// 顶栏模块导航：个人空间。AI 助手是页面右下角的悬浮入口，不占顶栏。
const NAV_ITEMS = [
  { name: 'profile', label: '个人空间', path: '/profile', needLogin: true }
]
const navItems = computed(() => NAV_ITEMS.filter((item) => !item.needLogin || loggedIn.value))
const activeNav = computed(() => route.name)

function goNav(item) {
  if (route.name !== item.name) router.push(item.path)
}

const ROLE_LABELS = { admin: '管理员', teacher: '教师', student: '学生', visitor: '游客' }
const roleLabel = computed(() => ROLE_LABELS[currentUser.value?.role] || '')

// 游客的账号就是手机号，显示时打码中间四位
const displayName = computed(() => {
  // 菜单里优先显示档案姓名，没有档案再退回账号（游客手机号打码）
  const profileName = currentUser.value?.profile?.name
  if (profileName) return profileName
  const name = currentUser.value?.username || ''
  if (currentUser.value?.role === 'visitor' && /^\d{11}$/.test(name)) {
    return `${name.slice(0, 3)}****${name.slice(7)}`
  }
  return name
})

const avatarText = computed(() => (displayName.value || '我').slice(0, 1).toUpperCase())

// 头像从 /auth/avatar/me 取（后端会回退角色默认图）；取不到就显示账号首字
const avatarSrc = ref('')
const avatarFailed = ref(false)
const showAvatarImage = computed(() => !!avatarSrc.value && !avatarFailed.value)

async function loadAvatar() {
  const url = await fetchAvatarUrl()
  if (avatarSrc.value) URL.revokeObjectURL(avatarSrc.value)
  avatarSrc.value = url || ''
  avatarFailed.value = false
}

function toggleUserMenu() {
  menuOpen.value = !menuOpen.value
}

// 进个人空间：先收起菜单再跳转
function goProfile() {
  menuOpen.value = false
  router.push('/profile')
}

// 点菜单以外的区域收起
function handleDocumentClick(event) {
  if (!menuOpen.value) return
  if (userMenuRef.value?.contains(event.target)) return
  menuOpen.value = false
}

// Esc 收起菜单（不拦截其他组件的 Esc）
function handleKeydown(event) {
  if (event.key === 'Escape' && menuOpen.value) menuOpen.value = false
}

// 取当前账号：先确认登录态。未登录时页面照样能用，只是顶栏显示「登录」
async function loadCurrentUser() {
  const ok = await ensureSession()
  loggedIn.value = ok
  if (!ok) {
    currentUser.value = null
    if (avatarSrc.value) URL.revokeObjectURL(avatarSrc.value)
    avatarSrc.value = ''
    return
  }
  if (currentUser.value) return
  const res = await fetchMe()
  if (res.code === 0) {
    currentUser.value = res.data
    await loadAvatar()
  }
}

onMounted(() => {
  updateClock()
  timer = setInterval(updateClock, 1000)
  document.addEventListener('mousedown', handleDocumentClick)
  document.addEventListener('keydown', handleKeydown)
  // 个人空间换了头像后，顶栏跟着刷新
  window.addEventListener('avatar-updated', loadAvatar)
})

// App 不会因为路由切换而重新挂载，所以监听"是否进入大屏框架"来取账号：
// 登录页/全屏页跳过，切到大屏时补一次
watch(
  isStandalone,
  (standalone) => {
    if (!standalone) loadCurrentUser()
  },
  { immediate: true }
)

onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('mousedown', handleDocumentClick)
  document.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('avatar-updated', loadAvatar)
})

// 退出登录：通知后端作废会话（清 refresh Cookie），回到登录页
async function handleLogout() {
  menuOpen.value = false
  // 清掉缓存的账号与登录态，换人登录时才会重新拉 /auth/me
  loggedIn.value = false
  currentUser.value = null
  avatarFailed.value = false
  if (avatarSrc.value) URL.revokeObjectURL(avatarSrc.value)
  avatarSrc.value = ''
  await logout()
  if (route.name !== 'login') router.push('/login')
}
</script>

<template>
  <!-- 登录页 / 全屏独占页（meta.standalone）：不套框架顶栏 -->
  <div v-if="isStandalone" class="app app-fullscreen">
    <router-view />
  </div>

  <!-- 主框架：顶栏 + 主视图 + 全局 AI 助手 -->
  <div v-else class="screen">
    <header class="screen-header">
      <div class="header-left">
        <span class="logo-dot"></span>
        <span class="title">智慧浙科 · 办公 Agent</span>
        <nav class="header-nav">
          <button
            v-for="item in navItems"
            :key="item.name"
            class="nav-item"
            :class="{ active: activeNav === item.name }"
            @click="goNav(item)"
          >
            {{ item.label }}
          </button>
        </nav>
      </div>
      <div class="header-right">
        <span class="clock">{{ now }}</span>

        <!-- 未登录：只给一个登录入口，大屏照样能看 -->
        <button v-if="!loggedIn" class="login-entry" @click="router.push('/login')">登录</button>

        <!-- 已登录：个人空间入口，点开是下拉菜单 -->
        <div v-else class="user-menu" ref="userMenuRef">
          <button class="user-trigger" :class="{ active: menuOpen }" @click="toggleUserMenu">
            <img
              v-if="showAvatarImage"
              class="avatar"
              :src="avatarSrc"
              alt=""
              @error="avatarFailed = true"
            />
            <span v-else class="avatar">{{ avatarText }}</span>
            <!-- 角色徽标：一眼看出当前是学生 / 教师 / 管理员 / 游客 -->
            <span v-if="roleLabel" class="role-pill" :data-role="currentUser?.role">{{ roleLabel }}</span>
            <span class="user-entry">个人空间</span>
            <span class="caret">▾</span>
          </button>

          <div v-if="menuOpen" class="user-dropdown">
            <div class="user-info">
              <span class="user-name">{{ displayName || '未登录' }}</span>
              <span v-if="roleLabel" class="user-role">{{ roleLabel }}</span>
            </div>
            <button class="menu-item" @click="goProfile">个人空间</button>
            <button class="menu-item danger" @click="handleLogout">退出登录</button>
          </div>
        </div>
      </div>
    </header>

    <main class="screen-body">
      <router-view />
    </main>

    <!-- 右侧悬浮 AI 助手：跨路由常驻，界面动作跳页时对话不中断 -->
    <AiAssistant />
  </div>
</template>

<style>
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, "Microsoft YaHei", sans-serif; background: #0a0e1a; }
.app { min-height: 100vh; }
.app-fullscreen { height: 100vh; overflow: hidden; }

/* ===== 大屏整体框架 ===== */
.screen {
  display: flex;
  flex-direction: column;
  height: 100vh;
  overflow: hidden;
  background: #0a0e1a;
}

.screen-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 56px;
  padding: 0 20px;
  background: linear-gradient(180deg, #0f1b33, #0a0e1a);
  border-bottom: 1px solid rgba(56, 130, 246, 0.3);
  flex-shrink: 0;
}
.header-left { display: flex; align-items: center; gap: 10px; }
.logo-dot {
  width: 10px; height: 10px; border-radius: 50%;
  background: #22d3ee; box-shadow: 0 0 8px #22d3ee;
}
.title {
  font-size: 18px; font-weight: 600; color: #e2e8f0; letter-spacing: 2px;
}
/* 模块导航：和标题同一行，选中项高亮 */
.header-nav {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-left: 18px;
  flex-shrink: 0;
  white-space: nowrap;
}
.nav-item {
  padding: 6px 14px;
  font-size: 13px;
  color: #94a3b8;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 16px;
  cursor: pointer;
  transition: all 0.2s;
  white-space: nowrap;
  flex-shrink: 0;
}
.nav-item:hover { color: #e2e8f0; background: rgba(56, 130, 246, 0.12); }
.nav-item.active {
  color: #38bdf8;
  background: rgba(56, 130, 246, 0.18);
  border-color: rgba(56, 130, 246, 0.45);
}

.header-right { display: flex; align-items: center; gap: 16px; }
.clock { font-size: 14px; color: #94a3b8; font-variant-numeric: tabular-nums; }

/* 未登录时的登录入口 */
.login-entry {
  padding: 7px 18px;
  font-size: 13px;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.7);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 20px;
  cursor: pointer;
  transition: all 0.2s;
}
.login-entry:hover {
  color: #fff;
  border-color: #38bdf8;
  background: rgba(37, 99, 235, 0.2);
}

/* 个人空间菜单 */
.user-menu { position: relative; }
.user-trigger {
  display: flex; align-items: center; gap: 8px;
  padding: 5px 10px 5px 6px;
  font-size: 13px; color: #cbd5e1;
  white-space: nowrap;
  background: rgba(30, 41, 59, 0.7);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 20px; cursor: pointer; transition: all 0.2s;
}
.user-entry { white-space: nowrap; }

/* 角色徽标：四种角色各一个颜色，和"个人空间"文字区分开 */
.role-pill {
  padding: 1px 7px;
  font-size: 11px;
  line-height: 16px;
  border-radius: 999px;
  border: 1px solid currentColor;
  white-space: nowrap;
}
.role-pill[data-role='student'] { color: #38bdf8; }
.role-pill[data-role='teacher'] { color: #2dd4bf; }
.role-pill[data-role='admin'] { color: #c4b5fd; }
.role-pill[data-role='visitor'] { color: #fbbf24; }

/* 窄屏只留头像，避免顶栏被挤爆 */
@media (max-width: 720px) {
  .user-entry { display: none; }
}
.user-trigger:hover,
.user-trigger.active {
  color: #fff; border-color: #38bdf8; background: rgba(37, 99, 235, 0.2);
}
.avatar {
  width: 24px; height: 24px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  font-size: 12px; font-weight: 600; color: #fff;
  background: linear-gradient(135deg, #2563eb, #06b6d4);
}
img.avatar { object-fit: cover; background: #1e293b; }
.caret { font-size: 10px; color: #94a3b8; }

.user-dropdown {
  position: absolute; right: 0; top: calc(100% + 8px); z-index: 30;
  min-width: 168px; padding: 6px;
  background: rgba(15, 23, 42, 0.98);
  border: 1px solid rgba(100, 116, 139, 0.45);
  border-radius: 8px;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
}
.user-info {
  display: flex; flex-direction: column; gap: 3px;
  padding: 8px 10px 10px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.25);
}
.user-name { font-size: 13px; color: #e2e8f0; }
.user-role { font-size: 11px; color: #64748b; }
.menu-item {
  width: 100%; margin-top: 6px; padding: 8px 10px;
  font-size: 13px; text-align: left; color: #cbd5e1;
  background: transparent; border: none; border-radius: 6px; cursor: pointer;
  transition: background 0.2s;
}
.menu-item:hover { background: rgba(37, 99, 235, 0.25); color: #fff; }
.menu-item.danger { color: #fca5a5; }
.menu-item.danger:hover { background: rgba(127, 29, 29, 0.4); color: #fff; }

.screen-body { flex: 1; overflow: hidden; position: relative; }
</style>
