<script setup>
// 管理员用户管理面板：只负责模板与样式，状态与请求在 useAdminUsers.js。
import { onMounted } from 'vue'
import { useAdminUsers } from './useAdminUsers'
import DepartmentSelect from './DepartmentSelect.vue'

const props = defineProps({
  currentUserId: { type: String, default: '' }
})

const {
  ROLE_TABS,
  activeRole,
  counts,
  departments,
  departmentError,
  items,
  loading,
  error,
  notice,
  noticeOk,
  canCreate,
  formOpen,
  formMode,
  formBusy,
  formError,
  form,
  confirmOpen,
  confirmBusy,
  confirmError,
  confirmKind,
  confirmText,
  roleLabel,
  statusText,
  extraText,
  formatTime,
  isSelf,
  load,
  switchTab,
  openCreate,
  openEdit,
  closeForm,
  submitForm,
  askReset,
  askDelete,
  closeConfirm,
  confirmAction
} = useAdminUsers(props.currentUserId)

onMounted(() => load())
</script>

<template>
  <section class="admin-users">
    <header class="admin-head">
      <div>
        <h2>用户管理</h2>
        <p>按类型分开查看全部账号，可修改档案、重置密码或删除</p>
      </div>
      <button v-if="canCreate" class="add-btn" @click="openCreate">＋ 新增用户</button>
    </header>

    <p v-if="notice" class="notice" :class="{ bad: !noticeOk }">{{ notice }}</p>

    <div class="tabs">
      <button
        v-for="tab in ROLE_TABS"
        :key="tab.role"
        class="tab"
        :class="{ active: activeRole === tab.role }"
        @click="switchTab(tab.role)"
      >
        {{ tab.label }}<span class="tab-count">{{ counts[tab.role] || 0 }}</span>
      </button>
    </div>

    <div v-if="loading" class="state">加载中…</div>
    <div v-else-if="error" class="state bad">{{ error }}</div>
    <div v-else-if="items.length === 0" class="state">该类型下还没有账号</div>

    <div v-else class="table-wrap">
      <table class="user-table">
        <thead>
          <tr>
            <th>账号</th>
            <th>姓名</th>
            <th>年级 / 职称</th>
            <th>学院</th>
            <th>状态</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.user_id">
            <td>
              <div class="account">{{ item.username }}</div>
              <div class="sub">{{ item.user_id }} · {{ roleLabel(item.role) }}</div>
            </td>
            <td>{{ item.name || '—' }}</td>
            <td>{{ extraText(item) }}</td>
            <td>{{ item.department || '—' }}</td>
            <td>
              <span class="status" :class="{ off: item.status === 'disabled' }">
                {{ statusText(item.status) }}
              </span>
            </td>
            <td class="time">{{ formatTime(item.created_at) }}</td>
            <td class="actions">
              <button v-if="item.role !== 'admin'" class="link" @click="openEdit(item)">编辑</button>
              <button
                class="link"
                :disabled="isSelf(item)"
                :title="isSelf(item) ? '请在「修改个人信息」里改自己的密码' : '重置密码'"
                @click="askReset(item)"
              >
                重置密码
              </button>
              <button
                class="link danger"
                :disabled="isSelf(item)"
                :title="isSelf(item) ? '不能删除当前登录的账号' : '删除账号'"
                @click="askDelete(item)"
              >
                删除
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 新增 / 编辑弹窗 -->
    <div v-if="formOpen" class="modal-mask" @click.self="closeForm">
      <div class="modal">
        <header class="modal-head">
          <h3>{{ formMode === 'create' ? '新增用户' : '编辑用户' }}</h3>
          <button class="modal-close" @click="closeForm">✕</button>
        </header>

        <div class="form-grid">
          <label class="field">
            <span>类型</span>
            <select v-if="formMode === 'create'" v-model="form.role">
              <option value="admin">管理员</option>
              <option value="teacher">教师</option>
              <option value="student">学生</option>
            </select>
            <div v-else class="readonly">{{ roleLabel(form.role) }}</div>
          </label>

          <label class="field">
            <span>账号（学号 / 工号 / 手机号）</span>
            <input
              v-model="form.username"
              type="text"
              :readonly="formMode === 'edit'"
              placeholder="例如 222608854006 / t100"
            />
          </label>

          <template v-if="form.role !== 'visitor'">
            <label class="field">
              <span>姓名</span>
              <input v-model="form.name" type="text" placeholder="必填" />
            </label>

            <label v-if="form.role === 'student'" class="field">
              <span>年级</span>
              <input v-model="form.grade" type="text" placeholder="例如 2026级" />
            </label>

            <label v-if="form.role === 'teacher'" class="field">
              <span>职称</span>
              <input v-model="form.title" type="text" placeholder="例如 副教授" />
            </label>

            <label class="field">
              <span>学院</span>
              <DepartmentSelect
                v-model="form.department"
                :options="departments"
                :allow-empty="false"
                placeholder="请选择学院"
              />
              <p v-if="departmentError" class="field-hint bad">{{ departmentError }}</p>
            </label>
          </template>

          <label v-else class="field">
            <span>状态</span>
            <select v-model="form.status">
              <option value="normal">正常</option>
              <option value="disabled">停用</option>
            </select>
          </label>
        </div>

        <p v-if="formError" class="form-msg">{{ formError }}</p>
        <p v-else-if="formMode === 'create'" class="form-hint">
          初始密码为 123456，首次登录后请提醒对方修改。
        </p>

        <div class="modal-actions">
          <button class="ghost" :disabled="formBusy" @click="closeForm">取消</button>
          <button class="primary" :disabled="formBusy" @click="submitForm">
            {{ formBusy ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 重置 / 删除确认 -->
    <div v-if="confirmOpen" class="modal-mask" @click.self="closeConfirm">
      <div class="modal confirm-modal">
        <header class="modal-head">
          <h3>{{ confirmKind === 'reset' ? '重置密码' : '删除账号' }}</h3>
          <button class="modal-close" @click="closeConfirm">✕</button>
        </header>

        <p class="confirm-text">{{ confirmText }}</p>
        <p v-if="confirmError" class="form-msg">{{ confirmError }}</p>

        <div class="modal-actions">
          <button class="ghost" :disabled="confirmBusy" @click="closeConfirm">取消</button>
          <button
            :class="confirmKind === 'delete' ? 'danger-btn' : 'primary'"
            :disabled="confirmBusy"
            @click="confirmAction"
          >
            {{ confirmBusy ? '处理中…' : confirmKind === 'delete' ? '确认删除' : '确认重置' }}
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.admin-users {
  margin-top: 28px;
  padding: 24px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(56, 130, 246, 0.22);
  border-radius: 14px;
}
.admin-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}
.admin-head h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: #e2e8f0;
  letter-spacing: 1px;
}
.admin-head p {
  margin: 6px 0 0;
  font-size: 12px;
  color: #64748b;
}
.add-btn {
  padding: 8px 16px;
  font-size: 13px;
  color: #bfdbfe;
  background: rgba(37, 99, 235, 0.16);
  border: 1px solid rgba(56, 130, 246, 0.42);
  border-radius: 8px;
  cursor: pointer;
  white-space: nowrap;
}
.add-btn:hover {
  background: rgba(37, 99, 235, 0.3);
}

.notice {
  margin: 0 0 16px;
  padding: 9px 12px;
  font-size: 12px;
  color: #86efac;
  background: rgba(34, 197, 94, 0.1);
  border: 1px solid rgba(34, 197, 94, 0.3);
  border-radius: 8px;
}
.notice.bad {
  color: #fca5a5;
  background: rgba(220, 38, 38, 0.1);
  border-color: rgba(248, 113, 113, 0.32);
}

.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-bottom: 12px;
  margin-bottom: 8px;
  border-bottom: 1px solid rgba(56, 130, 246, 0.16);
}
.tab {
  padding: 7px 14px;
  font-size: 13px;
  color: #94a3b8;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 999px;
  cursor: pointer;
}
.tab:hover {
  color: #cbd5e1;
}
.tab.active {
  color: #dbeafe;
  background: rgba(37, 99, 235, 0.18);
  border-color: rgba(56, 130, 246, 0.45);
}
.tab-count {
  margin-left: 6px;
  font-size: 11px;
  color: #60a5fa;
}

.state {
  padding: 40px 0;
  text-align: center;
  font-size: 13px;
  color: #64748b;
}
.state.bad {
  color: #f87171;
}

.table-wrap {
  overflow-x: auto;
}
.user-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  color: #cbd5e1;
}
.user-table th {
  padding: 10px 12px;
  font-size: 12px;
  font-weight: 500;
  color: #64748b;
  text-align: left;
  white-space: nowrap;
  border-bottom: 1px solid rgba(56, 130, 246, 0.18);
}
.user-table td {
  padding: 12px;
  vertical-align: middle;
  border-bottom: 1px solid rgba(56, 130, 246, 0.1);
}
.account {
  color: #e2e8f0;
  font-weight: 500;
}
.sub {
  margin-top: 4px;
  font-size: 11px;
  color: #475569;
}
.status {
  color: #34d399;
  font-size: 12px;
}
.status.off {
  color: #f87171;
}
.time {
  font-size: 12px;
  color: #64748b;
  white-space: nowrap;
}
.actions {
  white-space: nowrap;
}
.link {
  padding: 4px 6px;
  font-size: 12px;
  color: #60a5fa;
  background: none;
  border: none;
  cursor: pointer;
}
.link:hover {
  text-decoration: underline;
}
.link.danger {
  color: #f87171;
}
.link:disabled {
  color: #475569;
  text-decoration: none;
  cursor: not-allowed;
}

.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(2, 6, 23, 0.72);
}
.modal {
  width: min(560px, 100%);
  max-height: 86vh;
  padding: 22px 24px;
  overflow-y: auto;
  background: #0f172a;
  border: 1px solid rgba(56, 130, 246, 0.28);
  border-radius: 16px;
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}
.modal-head h3 {
  margin: 0;
  font-size: 16px;
  color: #e2e8f0;
}
.modal-close {
  font-size: 16px;
  color: #64748b;
  background: none;
  border: none;
  cursor: pointer;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: #94a3b8;
}
.field input,
.field select {
  padding: 9px 10px;
  font-size: 13px;
  color: #e2e8f0;
  background: rgba(15, 23, 42, 0.9);
  border: 1px solid rgba(56, 130, 246, 0.24);
  border-radius: 8px;
  outline: none;
}
.field input:focus,
.field select:focus {
  border-color: rgba(96, 165, 250, 0.6);
}
.field-hint {
  margin: 4px 0 0;
  font-size: 12px;
}
.field-hint.bad {
  color: #fca5a5;
}
.field input[readonly] {
  color: #64748b;
}
.readonly {
  padding: 9px 10px;
  font-size: 13px;
  color: #94a3b8;
  border: 1px dashed rgba(56, 130, 246, 0.24);
  border-radius: 8px;
}
.form-msg {
  margin: 12px 0 0;
  font-size: 12px;
  color: #f87171;
}
.form-hint {
  margin: 12px 0 0;
  font-size: 12px;
  color: #64748b;
}
.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 20px;
}
.ghost,
.primary,
.danger-btn {
  padding: 8px 16px;
  font-size: 13px;
  color: #cbd5e1;
  background: transparent;
  border: 1px solid rgba(56, 130, 246, 0.35);
  border-radius: 8px;
  cursor: pointer;
}
.primary {
  color: #fff;
  background: rgba(37, 99, 235, 0.85);
  border-color: transparent;
}
.danger-btn {
  color: #fff;
  background: rgba(220, 38, 38, 0.85);
  border-color: transparent;
}
.ghost:disabled,
.primary:disabled,
.danger-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.confirm-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.8;
  color: #cbd5e1;
}

@media (max-width: 720px) {
  .admin-head {
    flex-direction: column;
    align-items: flex-start;
  }
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
