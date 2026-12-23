<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { api, labels, timeText } from '../api'
import { categories, type AdminRow as Knowledge } from '../api/schema'
import { useTask, useAccountCleanup, privateGuard, afterWrite } from '../composables'
const { busy, error, run } = useTask(), write = useTask()
const items = ref<Knowledge[]>([]), total = ref(0), page = ref(1), q = ref(''), dialog = ref(false), editing = ref<string | null>(null)
const form = reactive({ title: '', content: '', source_name:'', source_url:'', visibility_scope:'PUBLIC', category:'GENERAL' })
const fileInput = ref<HTMLInputElement>()
async function load() { const valid = privateGuard(), data = await api.adminList(page.value, q.value); if (valid()) { items.value = data.items; total.value = data.total } }
onMounted(() => run(load))
useAccountCleanup(() => { items.value = []; total.value = 0 }, () => { dialog.value = false; Object.assign(form, { title: '', content: '', source_name:'', source_url:'', visibility_scope:'PUBLIC', category:'GENERAL' }); editing.value = null })
const mode = ref<'web'|'file'|'text'>('web')
const url = ref('')
function preview() {
  write.run(async () => {
    const valid = privateGuard()
    const result = await api.previewUrl(url.value.trim())
    if (!valid() || !dialog.value) return
    Object.assign(form, result)
    mode.value='text'
  })
}
const attachment = ref<File>()
function edit(row?:Knowledge, file?:File) { write.run(async()=>{
  const item = row ? await api.adminDetail(row.id) : null
  editing.value = item?.id || null
  mode.value = file ? 'file' : 'text'
  url.value=''
  attachment.value = file
  Object.assign(form,{title:item?.title || file?.name || '',content:item?.content || '',source_name:item?.source_name || file?.name || '',source_url:item?.source_url || '',category:item?.category || 'GENERAL',visibility_scope:item?.visibility_scope || 'PUBLIC'})
  if (!row && !file) mode.value='web'
  dialog.value = true
}) }
function save() { write.run(async () => { if (!form.title.trim() || (mode.value==="text" && !form.content.trim()) || !form.source_name.trim()) throw new Error('请填写标题、正文和资料来源。'); if(mode.value === "file" && attachment.value) await api.upload(attachment.value,{...form,content:""}); else await api.saveKnowledge(editing.value,{...form,source_url:form.source_url || null}); dialog.value = false; await afterWrite(load) }) }
function action(item: Knowledge, kind: 'publish' | 'disable') { write.run(async () => {
  try { await ElMessageBox.confirm(`确认${kind === 'publish' ? '发布' : '停用'}“${item.title}”？`, '知识状态变更', { confirmButtonText: '确认', cancelButtonText: '取消' }) } catch { return }
  await api.knowledgeAction(item.id, kind); await afterWrite(load)
}) }
function upload(event: Event) {
  const input = event.target as HTMLInputElement, file = input.files?.[0]
  if (!file) return
  input.value = ''
  if (!/\.(txt|md|pdf|doc|docx)$/i.test(file.name)) { write.error.value='请选择文本、Markdown、PDF 或 Word 文件。'; return }
  if (file.size > 10 * 1024 * 1024) { write.error.value='文件不能超过 10 MB。'; return }
  edit(undefined,file)
}
</script>
<template><div class="page-heading"><div><span class="eyebrow">KNOWLEDGE MANAGEMENT</span><h1>知识管理</h1><p>维护资料、追踪索引状态，控制知识的发布与停用。</p></div><div class="row"><input ref="fileInput" hidden type="file" accept=".txt,.md,.pdf,.doc,.docx" @change="upload"><el-button :loading="write.busy.value" @click="fileInput?.click()">上传文件</el-button><el-button type="primary" @click="edit()">＋ 新增知识</el-button></div></div><el-alert v-if="error || write.error.value" :title="error || write.error.value" type="error" :closable="false" /><section class="card" v-loading="busy"><form class="searchbar" @submit.prevent="page = 1; run(load)"><el-input v-model="q" placeholder="搜索知识标题或正文" /><el-button type="primary" native-type="submit" :loading="busy">搜索</el-button><el-button :loading="busy" @click="run(load)">刷新状态</el-button></form><el-table :data="items" empty-text="暂无知识"><el-table-column prop="title" label="知识标题" min-width="200" /><el-table-column label="发布 / 索引" min-width="170"><template #default="{ row }"><div class="tags"><el-tag>{{ labels[row.publish_status] }}</el-tag><el-tag :type="row.index_status === 'READY' ? 'success' : 'warning'">{{ labels[row.index_status] }}</el-tag></div></template></el-table-column><el-table-column label="版本 / 更新时间" min-width="170"><template #default="{ row }"><span>v{{ row.current_version }}</span><small class="block muted">{{ timeText(row.updated_at) }}</small></template></el-table-column><el-table-column label="操作" min-width="190"><template #default="{ row }"><el-button text :disabled="write.busy.value" @click="edit(row)">编辑</el-button><el-button v-if="row.publish_status !== 'PUBLISHED'" text type="primary" :disabled="write.busy.value" @click="action(row, 'publish')">发布</el-button><el-button v-else text type="danger" :disabled="write.busy.value" @click="action(row, 'disable')">停用</el-button></template></el-table-column></el-table><p class="muted">发布状态与索引状态分别展示；先发布，再建立索引，索引就绪后参与问答。</p><el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" /></section><el-dialog v-model="dialog" :title="editing ? '编辑知识' : '新增知识'" width="min(760px, 94vw)" :show-close="!write.busy.value" :close-on-press-escape="!write.busy.value" :close-on-click-modal="false"><el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" /><el-radio-group v-if="!editing" v-model="mode" :disabled="write.busy.value" style="margin-bottom:18px" @change="write.error.value=''">
  <el-radio-button value="web">网页导入</el-radio-button>
  <el-radio-button value="file">上传文件</el-radio-button>
  <el-radio-button value="text">手动填写</el-radio-button>
</el-radio-group>
<div v-if="mode==='web'">
  <el-input v-model="url" placeholder="粘贴公开网页的网址" clearable maxlength="500" @keyup.enter="preview"/>
  <p class="muted">自动提取标题、来源和正文，核对后保存为草稿。</p>
</div>
<div v-if="mode==='file'">
  <el-button @click="fileInput?.click()">{{attachment?.name || '选择文件'}}</el-button>
  <p class="muted">支持 Markdown、Word、PDF 和纯文本，最大 10 MB。发布后自动识别扫描版 PDF。</p>
</div>
<el-form v-if="mode==='text' || (mode==='file' && attachment)" label-position="top"><el-form-item label="标题"><el-input v-model="form.title" maxlength="200" /></el-form-item><el-form-item label="来源名称"><el-input v-model="form.source_name" maxlength="200" /></el-form-item><el-form-item label="来源网址（选填）"><el-input v-model="form.source_url" maxlength="500" /></el-form-item><el-form-item label="分类"><el-select v-model="form.category"><el-option v-for="(label,key) in categories" :key="key" :label="label" :value="key" /></el-select></el-form-item><el-form-item label="可见范围"><el-select v-model="form.visibility_scope"><el-option label="公开" value="PUBLIC" /><el-option label="登录可见" value="AUTHENTICATED" /><el-option label="学生" value="STUDENT"/><el-option label="工作人员" value="STAFF"/><el-option label="管理员" value="ADMIN"/></el-select></el-form-item><el-form-item v-if="mode==='text'" label="知识正文"><el-input v-model="form.content" type="textarea" :rows="10" maxlength="200000" placeholder="可输入普通文字或 Markdown" /></el-form-item></el-form><template #footer><el-button :disabled="write.busy.value" @click="dialog = false">取消</el-button><el-button v-if="mode==='web'" type="primary" :disabled="!url.trim()" :loading="write.busy.value" @click="preview">提取正文</el-button>
<el-button v-else type="primary" :disabled="mode==='file' && !attachment" :loading="write.busy.value" @click="save">保存</el-button></template></el-dialog></template>
