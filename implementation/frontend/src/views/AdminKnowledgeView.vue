<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, labels, timeText } from '../api'
import type { Knowledge } from '../api/schema'
import { useTask, useAccountCleanup, privateGuard, afterWrite } from '../composables'
const { busy, error, run } = useTask(), write = useTask()
const items = ref<Knowledge[]>([]), total = ref(0), page = ref(1), q = ref(''), dialog = ref(false), editing = ref<string | null>(null)
const form = reactive({ title: '', content: '', source: '', visibility: 'PUBLIC' as 'PUBLIC' | 'AUTHENTICATED' })
const fileInput = ref<HTMLInputElement>()
async function load() { const valid = privateGuard(), data = await api.knowledge(page.value, q.value, true); if (valid()) { items.value = data.items; total.value = data.total } }
onMounted(() => run(load))
useAccountCleanup(() => { items.value = []; total.value = 0 }, () => { dialog.value = false; Object.assign(form, { title: '', content: '', source: '', visibility: 'PUBLIC' }); editing.value = null })
function edit(item?: Knowledge) { editing.value = item?.id || null; Object.assign(form, item ? { title: item.title, content: item.content, source: item.source, visibility: item.visibility } : { title: '', content: '', source: '', visibility: 'PUBLIC' }); dialog.value = true; write.error.value = '' }
function save() { write.run(async () => { if (!form.title.trim() || !form.content.trim() || !form.source.trim()) throw new Error('请填写标题、正文和资料来源。'); await api.saveKnowledge(editing.value, form); dialog.value = false; await afterWrite(load) }) }
function action(item: Knowledge, kind: 'publish' | 'disable') { write.run(async () => {
  try { await ElMessageBox.confirm(`确认${kind === 'publish' ? '发布' : '停用'}“${item.title}”？`, '知识状态变更', { confirmButtonText: '确认', cancelButtonText: '取消' }) } catch { return }
  await api.knowledgeAction(item.id, kind); await afterWrite(load)
}) }
function upload(event: Event) {
  const input = event.target as HTMLInputElement, file = input.files?.[0]
  if (!file) return
  write.run(async () => {
    if (!/\.(txt|md|pdf|docx)$/i.test(file.name)) throw new Error('当前前端仅选择 TXT、Markdown、PDF、DOCX；后端最终限制待对接确认。')
    if (file.size > 10 * 1024 * 1024) throw new Error('文件超过当前前端的 10MB 保护上限。最终上传限制待对接确认。')
    await api.upload(file); ElMessage.success('文件已接收。解析和索引状态请刷新查看。'); await afterWrite(load)
  }).finally(() => { input.value = '' })
}
</script>
<template><div class="page-heading"><div><span class="eyebrow">KNOWLEDGE MANAGEMENT</span><h1>知识管理</h1><p>维护资料、追踪索引状态，控制知识的发布与停用。</p></div><div class="row"><input ref="fileInput" hidden type="file" accept=".txt,.md,.pdf,.docx" @change="upload"><el-button :loading="write.busy.value" @click="fileInput?.click()">上传文件</el-button><el-button type="primary" @click="edit()">＋ 新增知识</el-button></div></div><el-alert v-if="error || write.error.value" :title="error || write.error.value" type="error" :closable="false" /><section class="card" v-loading="busy"><form class="searchbar" @submit.prevent="page = 1; run(load)"><el-input v-model="q" placeholder="搜索知识标题或正文" /><el-button type="primary" native-type="submit" :loading="busy">搜索</el-button><el-button :loading="busy" @click="run(load)">刷新状态</el-button></form><el-table :data="items" empty-text="暂无知识"><el-table-column prop="title" label="知识标题" min-width="200" /><el-table-column label="发布 / 索引" min-width="170"><template #default="{ row }"><div class="tags"><el-tag>{{ labels[row.status] }}</el-tag><el-tag :type="row.index_status === 'READY' ? 'success' : 'warning'">{{ labels[row.index_status] }}</el-tag></div></template></el-table-column><el-table-column label="版本 / 更新时间" min-width="170"><template #default="{ row }"><span>v{{ row.version }}</span><small class="block muted">{{ timeText(row.updated_at) }}</small></template></el-table-column><el-table-column label="操作" min-width="190"><template #default="{ row }"><el-button text :disabled="write.busy.value" @click="edit(row)">编辑</el-button><el-button v-if="row.status !== 'PUBLISHED'" text type="primary" :disabled="write.busy.value || row.index_status !== 'READY'" @click="action(row, 'publish')">发布</el-button><el-button v-else text type="danger" :disabled="write.busy.value" @click="action(row, 'disable')">停用</el-button></template></el-table-column></el-table><p class="muted">发布状态与索引状态分别展示；索引就绪后才允许发布。</p><el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" /></section><el-dialog v-model="dialog" :title="editing ? '编辑知识' : '新增知识'" width="min(760px, 94vw)" :close-on-click-modal="false"><el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" /><el-form label-position="top"><el-form-item label="标题"><el-input v-model="form.title" maxlength="200" /></el-form-item><el-form-item label="来源名称或网址"><el-input v-model="form.source" maxlength="2000" /></el-form-item><el-form-item label="可见范围"><el-select v-model="form.visibility"><el-option label="公开" value="PUBLIC" /><el-option label="登录可见" value="AUTHENTICATED" /></el-select></el-form-item><el-form-item label="知识正文（Markdown）"><el-input v-model="form.content" type="textarea" :rows="10" maxlength="100000" /></el-form-item></el-form><template #footer><el-button :disabled="write.busy.value" @click="dialog = false">取消</el-button><el-button type="primary" :loading="write.busy.value" @click="save">保存</el-button></template></el-dialog></template>
