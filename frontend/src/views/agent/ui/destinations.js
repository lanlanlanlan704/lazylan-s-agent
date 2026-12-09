// 目的地清单（"怎么到达的一半"）：id → 路由、打开器、要滚动到的元素。
//
// 另外一半在后端 backend/app/agent/ui/catalog.py：标题、位置文字、可见角色都在那边，
// 两边靠 id 对齐（后端有一条测试校验 id 一致）。新增一个"去哪里"：
// 后端清单加一行，这里加一条，页面元素加 data-agent-target 属性，不用写新工具。

// open：目标页登记在 registry 里的打开器名（可选；没有就直接滚动过去）
// focus：到达后滚动到的元素（对应 data-agent-target 的值）。
//        弹窗类目的地要把标记放在弹窗本身上：标记在入口卡片上的话，
//        弹窗没打开元素也在页面上，会被误判成"已经可见"而跳过打开。
// focusInput：到达后把光标放进 focus 元素里的第一个输入框（密码这类位置用）
export const DESTINATIONS = [
  // 个人空间：内容都在弹窗里，靠打开器弹出对应弹窗
  { id: 'profile.password', route: '/profile', open: 'editor', focus: 'profile.password', focusInput: true },
  { id: 'profile.avatar', route: '/profile', open: 'editor', focus: 'profile.avatar' },
  { id: 'profile.timetable', route: '/profile', open: 'timetable', focus: 'profile.timetable' },
  { id: 'profile.teaching', route: '/profile', open: 'teaching', focus: 'profile.teaching' },
  { id: 'profile.files', route: '/profile', open: 'files', focus: 'profile.files' },
  { id: 'profile.memories', route: '/profile', focus: 'profile.memories' },
  { id: 'profile.admin_users', route: '/profile', focus: 'profile.admin_users' },
  { id: 'profile.knowledge_files', route: '/profile', focus: 'profile.knowledge_files' },

  // 助手自身：打开文件列表，不跳路由（page 指定"由助手登记"而不是按当前路由找）
  { id: 'assistant.files', page: 'assistant', open: 'assistant.files' }
]

export function destinationById(id) {
  return DESTINATIONS.find((item) => item.id === id) || null
}
