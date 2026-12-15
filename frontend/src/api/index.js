// 公共：对后端接口的统一封装。各页面调用后端时从这里取函数，不要自己写 fetch 散落各处。
//
// 登录态采用「access token + refresh token」：
//   - access token 只放内存，请求时通过 Authorization 头带上（页面刷新即丢失，防 XSS 读取）
//   - refresh token 在后端下发的 HttpOnly Cookie 里，前端读不到也无需处理
//   - 页面刷新后，第一次请求会先用 Cookie 换新的 access token，实现持久化登录

const BASE = '/api/v1'

// access token 只保存在内存里
let accessToken = ''
// 当前登录用户（含 role）。登录 / 取用户信息时写入，登出时清空。
// 各页面靠它决定"显示哪个角色的界面"，避免各页面各查一次 /auth/me。
let currentUser = null
// 并发请求共用同一个刷新过程，避免同时发起多次 /auth/refresh
let refreshPromise = null

export function getToken() {
  return accessToken
}

// 当前登录用户对象（未登录为 null）
export function getUser() {
  return currentUser
}

// 当前角色：admin / teacher / student / visitor，未登录返回空串
export function getUserRole() {
  return currentUser ? currentUser.role || '' : ''
}

// 登录态变化时广播一个事件：页面据此在原地切换角色界面，
// 不用整页刷新（退出登录后回到未登录的六卡布局）。
function notifyAuthChanged() {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('auth-changed', { detail: { role: getUserRole() } }))
  }
}

// 保证"角色已知"：有 token 但没有用户信息时补一次 /auth/me。
// 页面刷新后内存里的 currentUser 会丢，必须靠它补回来。
export async function ensureUser() {
  if (currentUser) return currentUser
  if (!(await ensureSession())) return null
  const body = await fetchMe()
  return body && body.code === 0 ? currentUser : null
}

// 用 refresh Cookie 换新的 access token；成功返回 true
export async function refreshSession() {
  if (refreshPromise) return refreshPromise

  refreshPromise = (async () => {
    try {
      const res = await fetch(`${BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      })
      const body = await res.json()
      if (body && body.code === 0) {
        accessToken = body.data.token
        return true
      }
    } catch (e) {
      // 网络异常按未登录处理
    }
    accessToken = ''
    return false
  })()

  try {
    return await refreshPromise
  } finally {
    refreshPromise = null
  }
}

// 应用启动 / 路由守卫用：已有 token 直接通过，否则尝试用 Cookie 续期
export async function ensureSession() {
  if (accessToken) return true
  return refreshSession()
}

async function send(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...options.headers }
  if (accessToken) {
    headers['Authorization'] = `Bearer ${accessToken}`
  }
  const res = await fetch(`${BASE}${path}`, { ...options, headers })
  return res.json()
}

async function requestWithRetry(path, options, retried) {
  const isAuthEndpoint = path.startsWith('/auth/')

  // 页面刷新后内存中没有 token，先尝试用 Cookie 续期
  if (!accessToken && !isAuthEndpoint) {
    await refreshSession()
  }

  let body = await send(path, options)

  // access token 过期：刷新一次后重试原请求
  if (body && body.code === 1002 && !isAuthEndpoint && !retried) {
    const ok = await refreshSession()
    if (ok) {
      body = await send(path, options)
    }
  }

  // 仍然未登录：清空内存 token 并跳转登录页
  if (body && body.code === 1002 && !isAuthEndpoint) {
    accessToken = ''
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login'
    }
  }

  return body
}

export async function request(path, options = {}) {
  return requestWithRetry(path, options, false)
}

// 登录接口（契约第 6 节）：POST /api/v1/auth/login
// 成功后后端会下发 refresh Cookie，这里只保存内存中的 access token。
// loginType=visitor 时后端查 visitors 表，username 字段传手机号。
export async function login(username, password, loginType = 'user') {
  const body = await request('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password, login_type: loginType })
  })
  if (body && body.code === 0) {
    accessToken = body.data.token
    currentUser = body.data.user || null
    notifyAuthChanged()
  }
  return body
}

// 游客注册验证码（契约 6.5）：POST /api/v1/auth/visitor/code
// 模拟通道下后端会把验证码放在 data.mock_code 里返回，方便演示。
export async function sendVisitorCode(phone) {
  return request('/auth/visitor/code', {
    method: 'POST',
    body: JSON.stringify({ phone })
  })
}

// 注册接口（契约 6.6）：POST /api/v1/auth/register
// 只用于游客（手机号 + 验证码）注册；成功后与登录一致：后端下发 refresh Cookie，这里保存 access token。
export async function register(phone, password, code) {
  const body = await request('/auth/register', {
    method: 'POST',
    body: JSON.stringify({ phone, password, code })
  })
  if (body && body.code === 0) {
    accessToken = body.data.token
  }
  return body
}

// 当前登录用户：顶栏用来显示账号与角色。
// 注意 /auth/ 开头的路径不会自动续期，调用前先 ensureSession()。
export async function fetchMe() {
  const body = await request('/auth/me')
  if (body && body.code === 0) {
    currentUser = body.data
    notifyAuthChanged()
  }
  return body
}

// 修改密码（契约 6.8）：教师 / 学生 / 游客通用
export async function changePassword(oldPassword, newPassword) {
  return request('/auth/password', {
    method: 'POST',
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword })
  })
}

// 忘记密码（契约 6.11）：游客用手机号 + 验证码重置，验证码先调 sendVisitorCode()
export async function resetPassword(phone, code, newPassword) {
  return request('/auth/password/reset', {
    method: 'POST',
    body: JSON.stringify({ phone, code, new_password: newPassword })
  })
}

// 上传头像（契约 6.9）：multipart，不能走 request()（那是 JSON 封装）
export async function uploadAvatar(file) {
  const send = async () => {
    await ensureSession()
    const headers = {}
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    const form = new FormData()
    form.append('file', file)
    return fetch(`${BASE}/auth/avatar`, { method: 'POST', headers, body: form })
  }

  let res = await send()
  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
      body = await res.json()
    }
    return body
  }
  return { code: 5000, message: '上传失败' }
}

// 当前账号头像（契约 6.10）：<img> 带不了 Authorization，取回二进制转成 blob URL。
// 没上传过时后端会回退角色默认图；管理员等没有默认图的返回 code=1004，这里给空串。
export async function fetchAvatarUrl() {
  await ensureSession()
  const token = getToken()
  const headers = token ? { Authorization: `Bearer ${token}` } : {}
  try {
    const res = await fetch(`${BASE}/auth/avatar/me`, { headers, cache: 'no-store' })
    const type = res.headers.get('content-type') || ''
    if (!res.ok || !type.startsWith('image/')) return ''
    return URL.createObjectURL(await res.blob())
  } catch (e) {
    return ''
  }
}

// 我的课表（契约 5.15）：只有学生账号可用，按登录身份（学号）查
export async function fetchMyTimetable() {
  return request('/agent/schedule/mine')
}

// 我的课程（契约 5.16）：只有教师账号可用，按登录身份（工号）查任课课程
export async function fetchMyCourses() {
  return request('/agent/schedule/teacher/mine')
}

// 导出自己的课表（契约 5.16.1）：学生导出已选课表，教师导出任课课表。
// 成功时直接下载 xlsx 并返回 { code: 0 }；名下有课时才返回文件，
// 否则后端返回 JSON 错误壳（如还没选课），原样交给页面提示。
export async function exportMyTimetable() {
  if (!accessToken) await refreshSession()

  async function send() {
    return fetch(`${BASE}/agent/schedule/mine/export`, {
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {}
    })
  }

  let res = await send()
  if (!res.headers.get('content-type')?.includes('spreadsheet')) {
    // 失败时是 JSON 壳：先读出来判断是不是登录过期，过期则续期重试一次
    const body = await res.json().catch(() => null)
    if (body && body.code === 1002 && (await refreshSession())) {
      const retry = await send()
      if (retry.headers.get('content-type')?.includes('spreadsheet')) {
        res = retry
      } else {
        return (await retry.json().catch(() => null)) || { code: 4001, message: '导出失败，请稍后重试', data: null }
      }
    } else {
      return body || { code: 4001, message: '导出失败，请稍后重试', data: null }
    }
  }

  // 文件名从 Content-Disposition 的 filename*=UTF-8''... 里取
  const disposition = res.headers.get('content-disposition') || ''
  const match = disposition.match(/filename\*=UTF-8''([^;]+)/i)
  const filename = match ? decodeURIComponent(match[1]) : '我的课表.xlsx'

  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
  return { code: 0, message: 'ok', data: { filename } }
}

// ---------------------------------------------------------------- 管理员用户管理（契约 6.12–6.16）

// 学院列表（契约 6.17）：用户管理与知识库上传的下拉数据
export async function fetchDepartments() {
  return request('/auth/departments')
}

// 用户列表：role 为空时返回全部类型；counts 始终是四种类型的全量计数
export async function fetchAdminUsers(role = '', page = 1, pageSize = 100) {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (role) params.set('role', role)
  return request(`/auth/admin/users?${params.toString()}`)
}

// 新增管理员 / 教师 / 学生；初始密码由后端统一取默认值
export async function createAdminUser(payload) {
  return request('/auth/admin/users', {
    method: 'POST',
    body: JSON.stringify(payload)
  })
}

// 修改档案信息（学生 / 教师）或游客启停状态
export async function updateAdminUser(userId, payload) {
  return request(`/auth/admin/users/${encodeURIComponent(userId)}`, {
    method: 'PATCH',
    body: JSON.stringify(payload)
  })
}

// 重置密码为默认值，并作废该账号的全部登录态
export async function resetAdminUserPassword(userId) {
  return request(`/auth/admin/users/${encodeURIComponent(userId)}/reset-password`, {
    method: 'POST'
  })
}

// 删除账号，后端会一并清理会话、文档、选课等关联数据
export async function deleteAdminUser(userId) {
  return request(`/auth/admin/users/${encodeURIComponent(userId)}`, {
    method: 'DELETE'
  })
}

// 登出：作废服务端会话并清空内存 token
export async function logout() {
  try {
    await request('/auth/logout', { method: 'POST' })
  } finally {
    accessToken = ''
    currentUser = null
    // 通知页面回到未登录布局（否则退出后还停在刚才的角色界面）
    notifyAuthChanged()
  }
}

