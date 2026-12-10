<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, labels, timeText } from '../api'
import type { Ticket } from '../api/schema'
import { newRequestId } from '../api/http'
import { session } from '../session'
import { useTask, useAccountCleanup, privateGuard, afterWrite } from '../composables'
import { ticketDraft } from '../drafts'
const route = useRoute(), router = useRouter()
const staff = computed(() => route.path.startsWith('/staff/'))
const base = computed(() => staff.value ? '/staff/tickets' : '/tickets')
const { busy, error, run } = useTask(), write = useTask()
const items = ref<Ticket[]>([]), detail = ref<Ticket | null>(null), page = ref(1), total = ref(0), compose = ref(false)
const form = ticketDraft, reply = ref(''), assignee = ref('')
let pending: { fingerprint: string; id: string } | null = null
let loadVersion = 0
async function load() {
  const version = ++loadVersion, valid = privateGuard()
  detail.value = null
  if (route.params.id) { const value = await api.ticket(String(route.params.id), staff.value); if (valid() && version === loadVersion) detail.value = value }
  else { const data = await api.tickets(page.value, staff.value); if (valid() && version === loadVersion) { items.value = data.items; total.value = data.total } }
}
watch(() => route.fullPath, () => {
  if (route.query.compose === '1' && !staff.value) {
    compose.value = true
  }
  reply.value = ''; assignee.value = ''; run(load, true)
}, { immediate: true })
useAccountCleanup(() => { loadVersion++; items.value = []; detail.value = null; total.value = 0 }, () => { compose.value = false; form.title = ''; form.description = ''; form.answer_id = ''; pending = null; reply.value = ''; assignee.value = '' })
function create() { write.run(async () => {
  if (!form.title.trim() || !form.description.trim()) throw new Error('请填写工单标题和问题说明。')
  const fingerprint = JSON.stringify(form)
  if (!pending || pending.fingerprint !== fingerprint) pending = { fingerprint, id: newRequestId() }
  const result = await api.createTicket({ ...form, request_id: pending.id })
  compose.value = false; form.title = ''; form.description = ''; form.answer_id = ''; pending = null
  ElMessage.success('工单已提交。'); await router.push('/tickets/' + encodeURIComponent(result.id))
}) }
function action(kind: 'assign' | 'reply' | 'close') { write.run(async () => {
  if (!detail.value) return
  if (kind === 'reply' && !reply.value.trim()) throw new Error('请填写回复内容。')
  if (kind === 'assign' && !assignee.value.trim()) throw new Error('请填写获授权的工作人员 ID。')
  if (kind === 'close') {
    try { await ElMessageBox.confirm('确认关闭此工单？', '关闭工单', { confirmButtonText: '确认关闭', cancelButtonText: '取消', type: 'warning' }) } catch { return }
  }
  const valid = privateGuard()
  const value = await api.ticketAction(detail.value.id, kind, kind === 'reply' ? { content: reply.value } : kind === 'assign' ? { assignee_id: assignee.value.trim() } : {})
  if (!valid()) return
  detail.value = value; reply.value = ''; await afterWrite(async () => {})
}) }
</script>
<template><div class="page-heading"><div><span class="eyebrow">{{ staff ? 'STAFF WORKSPACE' : 'MY TICKETS' }}</span><h1>{{ staff ? '工单处理' : '我的工单' }}</h1><p>{{ staff ? '跟进授权范围内的问题，让每一条咨询得到回应。' : '记录仍未解决的问题，查看工作人员的处理结果。' }}</p></div><div class="row"><el-button v-if="detail" @click="router.push(base)">返回列表</el-button><el-button v-else :loading="busy" @click="run(load)">刷新列表</el-button><el-button v-if="!staff" type="primary" @click="compose = true">＋ 提交工单</el-button></div></div><el-alert v-if="error" :title="error" type="error" :closable="false" /><el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" /><section class="card" v-loading="busy"><template v-if="detail"><div class="row between"><h2>{{ detail.title }}</h2><el-tag>{{ labels[detail.status] }}</el-tag></div><p class="muted">{{ detail.id }} · {{ timeText(detail.created_at) }}</p><p class="pre-wrap">{{ detail.description }}</p><el-divider /><h3>处理记录</h3><el-empty v-if="!detail.replies.length" description="工作人员尚未回复" /><article v-for="r in detail.replies" :key="r.id" class="reply"><strong>{{ r.author_name }}</strong><small class="muted"> · {{ timeText(r.created_at) }}</small><p class="pre-wrap">{{ r.content }}</p></article><template v-if="staff && session.user"><el-divider /><p>当前处理人：{{ detail.assignee_id || '未分派' }}</p><div v-if="detail.status !== 'CLOSED'"><el-form label-position="top"><el-form-item label="分派给工作人员（ID）"><div class="row full"><el-input v-model="assignee" placeholder="工作人员 ID" /><el-button :loading="write.busy.value" @click="action('assign')">分派</el-button></div></el-form-item><el-form-item label="回复用户"><el-input v-model="reply" type="textarea" :rows="4" maxlength="8000" /></el-form-item></el-form><div class="row"><el-button type="primary" :loading="write.busy.value" @click="action('reply')">发送回复</el-button><el-button :loading="write.busy.value" @click="action('close')">关闭工单</el-button></div></div></template></template><template v-else><el-table :data="items" empty-text="暂无工单"><el-table-column label="问题" min-width="200"><template #default="{ row }"><RouterLink :to="base + '/' + encodeURIComponent(row.id)">{{ row.title }}</RouterLink></template></el-table-column><el-table-column label="状态" width="110"><template #default="{ row }"><el-tag>{{ labels[row.status] }}</el-tag></template></el-table-column><el-table-column label="提交时间" min-width="160"><template #default="{ row }">{{ timeText(row.created_at) }}</template></el-table-column></el-table><el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" /></template></section><el-dialog v-model="compose" title="提交工单 · 请确认问题内容" width="min(620px, 94vw)" :close-on-click-modal="false"><el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" /><p class="muted">请核对内容后再提交。工作人员将看到你确认的问题及上下文。</p><el-form label-position="top"><el-form-item label="问题标题"><el-input v-model="form.title" maxlength="100" /></el-form-item><el-form-item label="问题说明与必要上下文"><el-input v-model="form.description" type="textarea" :rows="7" maxlength="8000" /></el-form-item></el-form><template #footer><el-button :disabled="write.busy.value" @click="compose = false">取消</el-button><el-button type="primary" :loading="write.busy.value" @click="create">确认并提交</el-button></template></el-dialog></template>
