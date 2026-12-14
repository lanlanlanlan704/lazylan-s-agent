<script setup>
// 工具调用卡片：显示模型正在调用哪个工具、结果是成功还是失败。

const props = defineProps({
  tool: { type: Object, required: true }
})

const LABELS = {
  read_document: '读取文档',
  list_documents: '列出文件',
  docx_replace_paragraph: '修改段落',
  docx_insert_paragraph: '插入段落',
  docx_delete_paragraph: '删除段落',
  docx_set_table_cell: '修改表格单元格',
  docx_replace_text: '替换文字',
  xlsx_set_cell: '修改单元格',
  xlsx_replace_text: '替换表格文字',
  xlsx_append_row: '追加一行',
  pdf_read_text: '读取 PDF',
  // 生成类
  docx_create: '新建 Word',
  docx_add_section: '写入段落',
  docx_add_sections: '写入多个章节',
  docx_add_table: '写入表格',
  xlsx_create: '新建 Excel',
  xlsx_write_block: '写入数据块',
  // 演示文稿：走 ppt-master
  pptx_skill_doc: '查阅 PPT 流程',
  pptx_skill_run: '执行 ppt-master',
  pptx_write_file: '写页面文件',
  pptx_export_file: '导出 PPT',
  // 改已有 PPT（保留原版式）
  pptx_edit_open: '打开 PPT 工作区',
  pptx_edit_summary: '读页面清单',
  pptx_edit_read_page: '读页面',
  pptx_edit_write_page: '写回页面',
  pptx_edit_check: '质检页面',
  pptx_edit_export: '导出修改后的 PPT',
  // 排课与选课
  schedule_list_courses: '查看课程',
  schedule_query: '查询课表',
  schedule_my_teaching: '我的任教课程',
  schedule_add_entry: '新增排课',
  schedule_auto_plan: '自动排课',
  schedule_export_excel: '导出课表',
  schedule_import_students: '导入学生名单',
  schedule_import_choices: '导入选课意愿',
  schedule_student_info: '查看学生学分',
  schedule_course_demand: '查看课程容量',
  schedule_my_timetable: '我的课表',
  schedule_my_courses: '我的选课',
  schedule_enroll: '选课',
  schedule_enroll_many: '批量选课',
  schedule_drop: '退课',
  // 知识库 / 联网 / 记忆 / 历史 / 录取 / 天气
  search_knowledge: '检索知识库',
  search_web: '联网搜索',
  remember: '记录记忆',
  list_sessions: '翻阅会话目录',
  search_history: '搜索历史对话',
  read_session_summary: '查看会话摘要',
  read_history: '查阅历史原文',
  admission_scores: '查询录取分数',
  get_weather: '查询实时天气',
  get_forecast: '查询天气预报',
  // 界面动作：导航卡片另有单独展示，这里只给个名字
  open_ui: '定位界面位置'
}

function label(name) {
  return LABELS[name] || name
}
</script>

<template>
  <div class="tool-card" :class="{ ok: tool.ok === true, failed: tool.ok === false }">
    <span class="tool-dot" />
    <span class="tool-name">{{ label(tool.name) }}</span>
    <span class="tool-status">{{ tool.summary || '正在执行…' }}</span>
  </div>
</template>

<style scoped>
.tool-card {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  font-size: 12px;
  color: #94a3b8;
  background: rgba(30, 41, 59, 0.6);
  border: 1px solid rgba(100, 116, 139, 0.3);
  border-radius: 8px;
}
.tool-dot {
  width: 6px; height: 6px; border-radius: 50%;
  background: #64748b;
  animation: pulse 1.2s infinite;
}
.tool-card.ok .tool-dot { background: #22c55e; animation: none; }
.tool-card.failed .tool-dot { background: #ef4444; animation: none; }
.tool-name { color: #cbd5e1; }
.tool-status { color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
</style>
