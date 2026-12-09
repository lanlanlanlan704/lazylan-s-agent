<script setup>
// 管理员知识库文件面板：只负责模板与样式，状态与请求在 useKnowledgeFiles.js。
import { onMounted } from 'vue'
import { useKnowledgeFiles } from './useKnowledgeFiles'
import DepartmentSelect from './DepartmentSelect.vue'

const {
  ROLE_OPTIONS,
  departments,
  departmentError,
  items,
  loading,
  uploading,
  retrying,
  error,
  notice,
  noticeOk,
  editing,
  editForm,
  savingEdit,
  auditLogs,
  auditOpen,
  auditLoading,
  rebuildTask,
  form,
  totalChunks,
  load,
  chooseFile,
  toggleRole,
  submit,
  remove,
  retry,
  startEdit,
  cancelEdit,
  toggleEditRole,
  saveEdit,
  toggleAudit,
  rebuild,
  statusText,
  versionText,
  statusLabel,
  summaryText,
  warningsText,
  truncatedNotice,
  confirmTruncate,
  groups,
  rolesText,
  formatSize,
  formatTime
} = useKnowledgeFiles()

onMounted(() => load())
</script>

<template>
  <section class="knowledge-files">
    <header class="admin-head">
      <div>
        <h2>知识库文件</h2>
        <p>上传制度、手册等文件，入库后对话与文档生成会直接引用</p>
      </div>
      <div class="head-actions">
        <button class="ghost-btn" :disabled="loading" @click="load">刷新</button>
        <button class="ghost-btn" :disabled="rebuildTask?.status === 'running'" @click="rebuild">
          {{ rebuildTask?.status === 'running' ? '重建中…' : '重建索引' }}
        </button>
      </div>
    </header>

    <p v-if="rebuildTask" class="hint">
      重建进度：{{ rebuildTask.processed }} / {{ rebuildTask.total || '…' }}
      <span v-if="rebuildTask.failed">（失败 {{ rebuildTask.failed }}）</span>
    </p>

    <p v-if="notice" class="notice" :class="{ bad: !noticeOk }">{{ notice }}</p>
    <p v-if="error" class="notice bad">{{ error }}</p>
    <p v-if="truncatedNotice.pending" class="notice bad">
      {{ truncatedNotice.message }}
      <button class="ghost-btn" @click="confirmTruncate">确认截断入库</button>
      <button class="ghost-btn" @click="truncatedNotice.pending = false">取消</button>
    </p>

    <form class="upload-row" @submit.prevent="submit">
      <label class="file-pick">
        <input type="file" accept=".docx,.pdf,.xlsx,.md,.txt" @change="chooseFile" />
        <span>{{ form.file ? form.file.name : '选择文件（docx / pdf / xlsx / md / txt）' }}</span>
      </label>
      <input v-model="form.title" class="title-input" placeholder="展示标题（默认取文件名）" />
      <DepartmentSelect
        v-model="form.department"
        :options="departments"
        placeholder="全校公开"
        class="dept-field"
      />
      <div class="role-picks">
        <label v-for="item in ROLE_OPTIONS" :key="item.role">
          <input
            type="checkbox"
            :checked="form.roles.includes(item.role)"
            @change="toggleRole(item.role)"
          />
          {{ item.label }}
        </label>
      </div>
      <button class="add-btn" type="submit" :disabled="uploading">
        {{ uploading ? '上传中…' : '上传入库' }}
      </button>
    </form>
    <p v-if="departmentError" class="hint bad">{{ departmentError }}</p>
    <details class="version-box" :open="form.versionOpen" @toggle="form.versionOpen = $event.target.open">
      <summary>版本信息（培养方案 / 制度修订时填写）</summary>
      <div class="version-grid">
        <select v-model="form.groupId" class="title-input">
          <option value="">文档族：自动（按标题派生）</option>
          <option v-for="group in groupOptions" :key="group.doc_group_id" :value="group.doc_group_id">
            {{ group.title }}（{{ group.doc_group_id }}）
          </option>
        </select>
        <input v-model="form.versionLabel" class="title-input" placeholder="版次标签，如 2026级 / 2024版" />
        <input v-model="form.grades" class="title-input" placeholder="适用年级，如 2024级,2025级（留空 = 全年级）" />
        <label>生效自 <input v-model="form.effectiveFrom" type="date" /></label>
        <label>生效至 <input v-model="form.effectiveTo" type="date" /></label>
        <label>
          替换方式
          <select v-model="form.replaceMode">
            <option value="parallel">并行新增（多年级并存）</option>
            <option value="supersede">替代旧版（同适用范围）</option>
            <option value="overwrite">勘误替换（错传文件）</option>
          </select>
        </label>
        <input
          v-if="form.replaceMode === 'overwrite'"
          v-model="form.replaceDocId"
          class="title-input"
          placeholder="被替换的 doc_id（file-xxxxxxxx）"
        />
      </div>
    </details>
    <p class="hint">学院留空 = 全校公开；不勾选可见角色 = 所有登录用户可见。上传后会立即解析并计算向量。</p>

    <details v-if="groups.length" class="version-box">
      <summary>版本时间线（{{ groups.length }} 个文档族）</summary>
      <table class="file-table">
        <thead>
          <tr>
            <th>文档族</th>
            <th>版本</th>
            <th>适用年级</th>
            <th>生效窗口</th>
            <th>状态</th>
            <th>块数</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="group in groups" :key="group.doc_group_id">
            <tr v-for="(v, index) in group.versions" :key="v.doc_id">
              <td v-if="index === 0" :rowspan="group.versions.length">
                {{ group.title }}
                <div class="muted">{{ group.doc_group_id }}</div>
              </td>
              <td>{{ v.version_label || `v${v.version_no}` }}</td>
              <td>{{ (v.applicable_grades || []).join('、') || '全年级' }}</td>
              <td>{{ v.effective_from || '不限' }}~{{ v.effective_to || '至今' }}</td>
              <td>
                <span class="status" :class="v.lifecycle_status">{{ statusLabel(v.lifecycle_status) }}</span>
              </td>
              <td>{{ v.chunk_count }}</td>
            </tr>
          </template>
        </tbody>
      </table>
    </details>

    <div v-if="loading" class="empty">加载中…</div>
    <div v-else-if="items.length === 0" class="empty">还没有导入任何文件</div>
    <table v-else class="file-table">
      <thead>
        <tr>
          <th>标题</th>
          <th>文件</th>
          <th>类型</th>
          <th>状态</th>
          <th>块数</th>
          <th>大小</th>
          <th>学院</th>
          <th>可见范围</th>
          <th>版本</th>
          <th>清洗</th>
          <th>导入时间</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <template v-for="item in items" :key="item.doc_id">
          <tr>
            <td>{{ item.title }}</td>
            <td class="muted">{{ item.filename }}</td>
            <td>{{ item.source_type }}</td>
            <td>
              <span class="status" :class="item.status">{{ statusText(item.status) }}</span>
              <div v-if="item.last_error" class="error-text" :title="item.last_error">
                {{ item.last_error }}
              </div>
            </td>
            <td>{{ item.chunk_count }}</td>
            <td>{{ formatSize(item.size) }}</td>
            <td class="muted">{{ item.department_name || '全校' }}</td>
            <td class="muted">{{ rolesText(item.roles) }}</td>
            <td class="muted">
              <div>{{ versionText(item) || '—' }}</div>
              <span v-if="item.version" class="status" :class="item.version.lifecycle_status">
                {{ statusLabel(item.version.lifecycle_status) }}
              </span>
            </td>
            <td class="muted">
              <div>{{ summaryText(item) }}</div>
              <div v-if="warningsText(item)" class="error-text" :title="warningsText(item)">
                告警
              </div>
            </td>
            <td class="muted">{{ formatTime(item.created_at) }}</td>
            <td>
              <button class="ghost-btn retry-btn" @click="startEdit(item)">编辑</button>
              <button
                v-if="item.status === 'failed'"
                class="ghost-btn retry-btn"
                :disabled="retrying === item.doc_id"
                @click="retry(item.doc_id)"
              >
                {{ retrying === item.doc_id ? '重试中…' : '重试' }}
              </button>
              <button class="danger-btn" @click="remove(item.doc_id)">删除</button>
            </td>
          </tr>
          <tr v-if="editing === item.doc_id" class="edit-row">
            <td colspan="12">
              <div class="edit-grid">
                <input v-model="editForm.title" class="title-input" placeholder="展示标题" />
                <input v-model="editForm.versionLabel" class="title-input" placeholder="版次标签" />
                <input v-model="editForm.grades" class="title-input" placeholder="适用年级，如 2024级" />
                <label>生效自 <input v-model="editForm.effectiveFrom" type="date" /></label>
                <label>生效至 <input v-model="editForm.effectiveTo" type="date" /></label>
                <label>
                  状态
                  <select v-model="editForm.lifecycleStatus">
                    <option value="">不变</option>
                    <option value="published">现行</option>
                    <option value="archived">归档</option>
                    <option value="deprecated">废止</option>
                  </select>
                </label>
                <DepartmentSelect
                  v-model="editForm.department"
                  :options="departments"
                  placeholder="全校公开"
                  class="dept-field"
                />
                <div class="role-picks">
                  <label v-for="roleItem in ROLE_OPTIONS" :key="roleItem.role">
                    <input
                      type="checkbox"
                      :checked="editForm.roles.includes(roleItem.role)"
                      @change="toggleEditRole(roleItem.role)"
                    />
                    {{ roleItem.label }}
                  </label>
                </div>
                <button class="add-btn" :disabled="savingEdit" @click="saveEdit(item.doc_id)">
                  {{ savingEdit ? '保存中…' : '保存' }}
                </button>
                <button class="ghost-btn" @click="cancelEdit">取消</button>
              </div>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
    <p v-if="items.length" class="summary">
      共 {{ items.length }} 篇，{{ totalChunks }} 个块
    </p>

    <div class="audit-section">
      <button class="ghost-btn" @click="toggleAudit">
        {{ auditOpen ? '收起审计日志' : '查看审计日志' }}
      </button>
      <div v-if="auditOpen" class="audit-list">
        <p v-if="auditLoading" class="hint">加载中…</p>
        <p v-else-if="auditLogs.length === 0" class="hint">暂无审计记录</p>
        <ul v-else>
          <li v-for="log in auditLogs" :key="log.id">
            <span class="muted">{{ formatTime(log.created_at) }}</span>
            <strong>{{ log.action }}</strong>
            <span>{{ log.doc_id }}</span>
            <span class="muted">{{ log.detail }}</span>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.knowledge-files {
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
  color: #94a3b8;
}
.ghost-btn {
  padding: 8px 14px;
  font-size: 13px;
  color: #93c5fd;
  background: transparent;
  border: 1px solid rgba(56, 130, 246, 0.35);
  border-radius: 8px;
  cursor: pointer;
  white-space: nowrap;
}
.ghost-btn:hover {
  background: rgba(37, 99, 235, 0.16);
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
.upload-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 14px;
  background: rgba(2, 6, 23, 0.45);
  border: 1px solid rgba(56, 130, 246, 0.16);
  border-radius: 10px;
}
.file-pick {
  position: relative;
  flex: 1 1 260px;
  min-width: 220px;
  padding: 9px 12px;
  font-size: 12px;
  color: #94a3b8;
  background: rgba(15, 23, 42, 0.9);
  border: 1px dashed rgba(56, 130, 246, 0.35);
  border-radius: 8px;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-pick input {
  position: absolute;
  inset: 0;
  opacity: 0;
  cursor: pointer;
}
.title-input {
  flex: 1 1 200px;
  min-width: 160px;
  padding: 9px 12px;
  font-size: 13px;
  color: #e2e8f0;
  background: rgba(15, 23, 42, 0.9);
  border: 1px solid rgba(56, 130, 246, 0.25);
  border-radius: 8px;
  outline: none;
}
.title-input:focus {
  border-color: rgba(56, 130, 246, 0.6);
}
.dept-field {
  flex: 1 1 180px;
  min-width: 150px;
}
.role-picks {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: #cbd5e1;
}
.role-picks label {
  display: flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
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
.add-btn:hover:not(:disabled) {
  background: rgba(37, 99, 235, 0.3);
}
.add-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.hint {
  margin: 8px 0 16px;
  font-size: 12px;
  color: #94a3b8;
}
.hint.bad {
  color: #fca5a5;
}
.empty {
  padding: 24px 0;
  text-align: center;
  font-size: 13px;
  color: #94a3b8;
}
.file-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.file-table th {
  padding: 8px 10px;
  text-align: left;
  font-weight: 500;
  color: #94a3b8;
  border-bottom: 1px solid rgba(56, 130, 246, 0.2);
  white-space: nowrap;
}
.file-table td {
  padding: 10px;
  color: #cbd5e1;
  border-bottom: 1px solid rgba(56, 130, 246, 0.1);
}
.file-table .muted {
  color: #94a3b8;
}
.status {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
}
.status.indexed {
  color: #86efac;
  background: rgba(34, 197, 94, 0.12);
}
.status.failed {
  color: #fca5a5;
  background: rgba(220, 38, 38, 0.12);
}
.status.pending {
  color: #fde68a;
  background: rgba(234, 179, 8, 0.12);
}
/* 版本生命周期：与索引状态同形不同色 */
.status.published {
  color: #86efac;
  background: rgba(34, 197, 94, 0.12);
}
.status.archived {
  color: #cbd5e1;
  background: rgba(148, 163, 184, 0.16);
}
.status.deprecated {
  color: #fca5a5;
  background: rgba(220, 38, 38, 0.12);
}

/* 版本信息 / 版本时间线的折叠区：块内控件需要显式配色，
   否则 <summary>、<label> 和日期输入框会落到浏览器默认的深字白底。 */
.version-box {
  margin: 4px 0 14px;
  padding: 10px 12px;
  background: rgba(2, 6, 23, 0.42);
  border: 1px solid rgba(56, 130, 246, 0.16);
  border-radius: 10px;
}
.version-box > summary {
  font-size: 13px;
  color: #cbd5e1;
  cursor: pointer;
  user-select: none;
}
.version-box > summary:hover {
  color: #e2e8f0;
}
.version-box[open] > summary {
  margin-bottom: 12px;
}
.version-grid {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: #94a3b8;
}
.version-grid label {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  color: #94a3b8;
}
.version-grid input[type='date'],
.version-grid select {
  padding: 7px 10px;
  font-size: 12px;
  color: #e2e8f0;
  background: rgba(15, 23, 42, 0.92);
  border: 1px solid rgba(56, 130, 246, 0.25);
  border-radius: 8px;
  outline: none;
}
.version-grid input[type='date']:focus,
.version-grid select:focus {
  border-color: rgba(56, 130, 246, 0.6);
}
/* 日期控件的图标要与深色背景协调 */
.version-grid input[type='date']::-webkit-calendar-picker-indicator {
  filter: invert(0.75);
  cursor: pointer;
}
.error-text {
  max-width: 220px;
  margin-top: 4px;
  overflow: hidden;
  font-size: 11px;
  color: #fca5a5;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.retry-btn {
  margin-right: 6px;
  font-size: 12px;
}
.danger-btn {
  padding: 5px 10px;
  font-size: 12px;
  color: #fca5a5;
  background: transparent;
  border: 1px solid rgba(248, 113, 113, 0.35);
  border-radius: 6px;
  cursor: pointer;
}
.danger-btn:hover {
  background: rgba(220, 38, 38, 0.16);
}
.summary {
  margin: 12px 0 0;
  font-size: 12px;
  color: #94a3b8;
  text-align: right;
}
.head-actions {
  display: flex;
  gap: 8px;
}
.edit-row td {
  padding: 12px;
  background: rgba(56, 130, 246, 0.06);
}
.edit-grid {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: #94a3b8;
}
.edit-grid .title-input {
  min-width: 180px;
}
.edit-grid label {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  color: #94a3b8;
}
.edit-grid input[type='date'],
.edit-grid select {
  padding: 7px 10px;
  font-size: 12px;
  color: #e2e8f0;
  background: rgba(15, 23, 42, 0.92);
  border: 1px solid rgba(56, 130, 246, 0.25);
  border-radius: 8px;
  outline: none;
}
.edit-grid input[type='date']:focus,
.edit-grid select:focus {
  border-color: rgba(56, 130, 246, 0.6);
}
.edit-grid input[type='date']::-webkit-calendar-picker-indicator {
  filter: invert(0.75);
  cursor: pointer;
}
.audit-section {
  margin-top: 18px;
}
.audit-list {
  max-height: 260px;
  margin-top: 10px;
  overflow: auto;
  font-size: 12px;
}
.audit-list ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.audit-list li {
  display: flex;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px solid rgba(56, 130, 246, 0.1);
}
@media (max-width: 720px) {
  .file-table {
    display: block;
    overflow-x: auto;
    white-space: nowrap;
  }
}
</style>
