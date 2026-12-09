// 前端路由配置：认证页与个人空间（全局挂载 AI 助手）。

import { createRouter, createWebHistory } from 'vue-router'
import { ensureSession } from '../api/index'

const routes = [
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/login/index.vue'),
    meta: { public: true } // 公开页面，无需登录
  },
  {
    path: '/register',
    name: 'register',
    component: () => import('../views/login/register/index.vue'),
    meta: { public: true, standalone: true } // 公开页面 + 全屏独占，不套顶栏框架
  },
  {
    // 游客忘记密码：手机号 + 验证码重置，公开页面
    path: '/forgot',
    name: 'forgot',
    component: () => import('../views/login/forgot/index.vue'),
    meta: { public: true, standalone: true }
  },
  {
    // 个人空间：需要登录，套在框架顶栏里，挂载全局 AI 助手
    path: '/profile',
    name: 'profile',
    component: () => import('../views/profile/index.vue')
  },
  // 默认跳到个人空间（未登录会被守卫引导至登录页）
  { path: '/', redirect: '/profile' }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// 导航守卫：未登录时，访问非公开页面一律跳登录页。
// access token 只存内存，页面刷新后会先尝试用 refresh Cookie 续期。
router.beforeEach(async (to) => {
  if (to.meta.public) return true
  const ok = await ensureSession()
  return ok ? true : { path: '/login' }
})

export default router
