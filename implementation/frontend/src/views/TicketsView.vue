<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, labels, timeText } from '../api'
import { categories, type Ticket } from '../api/schema'
import { newRequestId } from '../api/http'
import { session } from '../session'
import { useTask, useAccountCleanup, privateGuard, afterWrite } from '../composables'
import { ticketDraft } from '../drafts'
const route = useRoute(), router = useRouter()
const staff = computed(() => route.path.startsWith('/staff/'))
const base = computed(() => staff.value ? '/staff/tickets' : '/tickets')
const { busy, error, run } = useTask(), write = useTask()
const items = ref<Omit<Ticket,'description'|'replies'>[]>([]), detail = ref<Ticket | null>(null), page = ref(1), total = ref(0), compose = ref(false)
const form = ticketDraft, reply = ref(''), assignee = ref('')
let pending: { fingerprint: string; id: string } | null = null
let loadVersion = 0
import { alerts, syncAlerts } from '../ticketAlerts'
import { decode, json, demoMode, errorText } from '../api/http'
import { nextTick, onUnmounted } from 'vue'
import { z } from 'zod'
const area = computed(() => staff.value ? 'staff' : 'mine')
const dots = computed(() => alerts[area.value])
const group = ref(''), search = ref(''), category = ref('')
const options = z.array(z.object({id:z.string(), display_name:z.string(), roles:z.array(z.string())}))
const candidates = ref<z.infer<typeof options>>([])
const isAdmin = computed(() => session.user?.roles.includes('admin'))
function authorize(id:string, category:string) {
  router.push({path:'/admin/users',query:{ticket:id,category}})
}
const canAssign = computed(() => !!detail.value && (isAdmin.value || alerts.dispatch.includes('*') || alerts.dispatch.includes(detail.value.category)))
const scopeName = (codes:string[]) => codes.includes('*') ? '全部分类' :
  codes.map(c => categories[c as keyof typeof categories]).join('、') || '无'
const handoff = computed(() => assignee.value === session.user?.id ? session.user : candidates.value.find(u => u.id === assignee.value))
const candidateError = ref('')
const timeline = computed(() => {
  const history = detail.value?.events ?? []
  const replies = detail.value?.replies ?? []
  const records = history.map(e => ({
    id:e.id, at:e.created_at, who:e.actor_display_name,
    text:e.event_type === 'ASSIGNED'
      ? (e.previous_handler ? '改派：'+e.previous_handler : e.next_handler === e.actor_display_name ? '认领' : '分派（原处理人未记录）') + ' → ' + (e.next_handler || '未记录')
      : eventLabels[e.event_type] || '处理'
  }))
  for (const r of replies) {
    const match = records.find(e => e.text === '回复' && e.at === r.created_at && e.who === r.author_display_name)
    if (match) match.text = '回复：'+r.content
    else records.push({id:r.id,at:r.created_at,who:r.author_display_name,text:'回复：'+r.content})
  }
  return records.sort((a,b) => Date.parse(a.at)-Date.parse(b.at))
})
const eventLabels:Record<string,string> = { CREATED:'提交', ASSIGNED:'分派', REPLIED:'回复', CLOSED:'关闭' }
function query() {
  if (!staff.value) return ''
  const params = new URLSearchParams({group:group.value, category:category.value, q:search.value})
  if (['ASSIGNED','REPLIED','CLOSED'].includes(group.value)) {
    params.set('assigned_to_me','true')
    params.set('status',group.value)
  }
  return params.toString()
}
function filter() { page.value = 1; run(load,true) }
async function load(quiet = false) {
  const version = ++loadVersion, valid = privateGuard()
  const current = () => valid() && version === loadVersion
  if (!quiet) { detail.value = null; items.value = []; candidates.value = [] }
  try {
    if (!quiet) await syncAlerts()
    if (!current()) return
    if (!route.params.id) {
      const data = await api.tickets(page.value, staff.value, query())
      if (current()) {
        items.value = data.items
        total.value = data.total
        if (!data.items.length && page.value > 1) filter()
      }
      return
    }
    const value = await api.ticket(String(route.params.id),staff.value)
    if (!current()) return
    if (detail.value?.assignee_id !== value.assignee_id) assignee.value = ''
    detail.value = value
    await nextTick()
    const event = value.events?.slice(-1)[0]
    if (event && current() && !document.hidden && dots.value[value.id] === 'red') {
      await decode(z.object({ok:z.boolean()}),'/tickets/'+encodeURIComponent(value.id)+'/read',
        json('POST',{event_id:event.id,workspace:area.value}))
      if (current()) await syncAlerts()
    }
    if (current() && route.hash === '#dispatch') {
      await nextTick()
      document.getElementById('dispatch')?.scrollIntoView({block:'center'})
    }
    if (current() && staff.value && canAssign.value && value.status !== 'CLOSED' && !demoMode) {
      try {
        const people = await decode(options,'/staff/tickets/assignees?category='+encodeURIComponent(value.category))
        if (current()) {
          candidates.value = people.filter(u => u.id !== value.assignee_id && u.id !== session.user?.id)
          candidateError.value = ''
        }
      } catch {
        if (current()) {
          candidateError.value = '人员列表加载失败'
          candidates.value = []
          assignee.value = ''
        }
      }
    } else if (current()) candidates.value = []
  } catch(e) {
    if (current()) {
      detail.value = null; items.value = []; total.value = 0; candidates.value = []
      reply.value = ''; assignee.value = ''
      throw e
    }
  }
}
function refresh() {
  if (busy.value || write.busy.value || !session.user) return
  load(true).then(() => { error.value = '' }).catch(e => {error.value = errorText(e)})
}
window.addEventListener('tickets-sync',refresh)
onUnmounted(() => { loadVersion++; window.removeEventListener('tickets-sync',refresh) })
watch(() => route.fullPath, () => {
  if (route.query.compose === '1' && !staff.value) {
    compose.value = true
    if (form.conversation_id && form.answer_id) {
      const valid = privateGuard(), original = JSON.stringify(form)
      write.run(async () => {
        try {
          const d = await api.draft({ conversation_id:form.conversation_id, answer_id:form.answer_id })
          if (valid() && compose.value && original === JSON.stringify(form)) {
            Object.assign(form, {title:d.suggested_title.slice(0,200), confirmed_question:d.suggested_question.slice(0,4000),
              category:d.suggested_category, description:d.context_preview.map(t=>[t.question,t.answer].filter(Boolean).join('\n')).join('\n').slice(0,4000)})
          }
        } catch { if(valid()) ElMessage.info('摘要暂不可用，可直接填写工单。') }
      })
    }
  }
  reply.value = ''; assignee.value = ''; group.value = ''; category.value = ''; search.value = ''; filter()
}, { immediate: true })
useAccountCleanup(() => { loadVersion++; candidates.value = []; items.value = []; detail.value = null; total.value = 0 }, () => { compose.value = false; form.title = ''; form.description = ''; form.answer_id = ''; form.conversation_id = ''; form.confirmed_question = ''; form.category = 'GENERAL'; pending = null; reply.value = ''; assignee.value = '' })
function create() { write.run(async () => {
  if (!form.title.trim() || !form.confirmed_question.trim()) throw new Error('请填写工单标题和问题说明。')
  const fingerprint = JSON.stringify(form)
  if (!pending || pending.fingerprint !== fingerprint) pending = { fingerprint, id: newRequestId() }
  const result = await api.createTicket({ ...form, answer_id:form.answer_id || undefined, conversation_id:form.conversation_id || undefined, description:form.description.trim() || undefined, request_id: pending.id })
  compose.value = false; form.title = ''; form.description = ''; form.answer_id = ''; form.conversation_id = ''; form.confirmed_question = ''; form.category = 'GENERAL'; pending = null
  ElMessage.success('工单已提交。'); await router.push('/tickets/' + encodeURIComponent(result.id))
}) }
function action(kind: 'assign' | 'reply' | 'close') { write.run(async () => {
  if (!detail.value) return
  if (kind === 'reply' && !reply.value.trim()) throw new Error('请填写回复内容。')

  if (kind === 'close') {
    try { await ElMessageBox.confirm('确认关闭此工单？', '关闭工单', { confirmButtonText: '确认关闭', cancelButtonText: '取消', type: 'warning' }) } catch { return }
  }
  const valid = privateGuard()
  const ticket = detail.value
  if (kind === 'assign' && assignee.value) {
    if (!handoff.value) throw new Error('请重新选择处理人')
    const msg = (ticket.assignee_display_name || '未分派') + ' → ' + handoff.value.display_name
    try { await ElMessageBox.confirm(msg + (ticket.status === 'REPLIED' ? '。改派后回到已分派，保留原回复。' : ''), '确认处理人') }
    catch { assignee.value = ''; return }
  }
  if (!valid() || ticket.id !== detail.value?.id) return
  loadVersion++
  const value = await api.ticketAction(detail.value.id, kind, kind === 'reply' ? { content: reply.value } : kind === 'assign' ? { assignee_id: assignee.value.trim() || undefined } : {}).catch(async e => { await run(load,true); throw e })
  if (!valid() || ticket.id !== route.params.id) return
  detail.value = value; reply.value = ''; assignee.value = ''; await afterWrite(() => load(true).then(syncAlerts))
}) }
</script>
<template>
<div class="page-heading">
<div>
<span class="eyebrow">{{ staff ? 'STAFF WORKSPACE' : 'MY TICKETS' }}</span>
<h1>{{ staff ? '工单处理' : '我的工单' }}</h1>
<p>{{ staff ? '跟进授权范围内的问题，让每一条咨询得到回应。' : '记录仍未解决的问题，查看工作人员的处理结果。' }}</p>
</div>
<div class="row">
<el-button v-if="detail" @click="router.push(base)">返回列表</el-button>
<el-button v-else :loading="busy" @click="run(load)">刷新列表</el-button>
<el-button v-if="!staff" type="primary" @click="compose = true">＋ 提交工单</el-button>
</div>
</div>
<el-alert v-if="error" :title="error" type="error" :closable="false" />
<el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" />
<section class="card" v-loading="busy">
<template v-if="detail">
<div class="row between">
<h2>{{ detail.title }}</h2>
<el-tag>{{ labels[detail.status] }}</el-tag>
</div>
<p class="muted">{{ detail.id }} · {{ timeText(detail.created_at) }}</p>
<p class="pre-wrap">{{ categories[detail.category] }} · {{ detail.confirmed_question }}</p>
<p class="pre-wrap">{{ detail.description }}</p>
<p>当前处理人：{{ detail.assignee_display_name || '未分派' }}</p>
<article v-for="(turn,i) in detail.context_snapshot" :key="i" class="reply">
  <strong>随单问答 · {{turn.question}}</strong>
<p>{{turn.answer}}</p>
</article>
<el-divider />
<h3>处理记录</h3>
<article v-for="entry in timeline" :key="entry.id" class="reply">
  <strong>{{ entry.who }}</strong> · {{ timeText(entry.at) }}
  <p class="pre-wrap">{{ entry.text }}</p>
</article>
<p v-if="detail.resolution_note">结单说明：{{detail.resolution_note}}</p>
<template v-if="staff && session.user">
<el-divider />
<div id="dispatch" v-if="detail.status !== 'CLOSED'">
<h3>工单分派</h3>
<el-button v-if="isAdmin" link type="primary" @click="authorize(detail.id,detail.category)">为工作人员授权</el-button>
<el-form label-position="top">
<div class="row">
  <el-button v-if="detail.status === 'OPEN'" :loading="write.busy.value" @click="assignee = ''; action('assign')">{{isAdmin?'我来接管':'我来认领'}}</el-button>
  <template v-if="canAssign">
    <el-button v-if="detail.assignee_id && detail.assignee_id !== session.user.id"
      :loading="write.busy.value" @click="assignee=session.user.id; action('assign')">改派给我</el-button>
    <el-select v-model="assignee" style="width:280px" filterable clearable placeholder="选择处理人">
      <el-option v-for="u in candidates" :key="u.id" :value="u.id"
        :label="(u.id===session.user.id ? '改派给我 · ' : '')+u.display_name+' · '+(u.roles.includes('admin')?'管理员':'工作人员')+' · '+u.id.slice(-6)" />
    </el-select>
    <el-button :disabled="!handoff || assignee===session.user.id" :loading="write.busy.value" @click="action('assign')">{{detail.status==='OPEN'?'确认分派':'确认改派'}}</el-button>
    <p v-if="candidateError">{{candidateError}} <el-button @click="run(load)">重试</el-button></p>
    <p v-else-if="!candidates.length">{{isAdmin?'暂无其他处理人，可先为工作人员授权，或自行接管。':'暂无其他处理人，请联系管理员授权。'}}</p>
  </template>
</div>
<el-form-item v-if="detail.status !== 'OPEN' && (detail.assignee_id === session.user.id || session.user.roles.includes('admin'))" label="回复用户">
<el-input v-model="reply" type="textarea" :rows="4" maxlength="4000" />
</el-form-item>
</el-form>
<div class="row">
<el-button v-if="detail.status !== 'OPEN' && (detail.assignee_id === session.user.id || session.user.roles.includes('admin'))" type="primary" :loading="write.busy.value" @click="action('reply')">发送回复</el-button>
<el-button v-if="detail.status === 'REPLIED' && (detail.assignee_id === session.user.id || session.user.roles.includes('admin'))" :loading="write.busy.value" @click="action('close')">关闭工单</el-button>
</div>
</div>
</template>
</template>
<template v-else>
<template v-if="staff && !route.params.id">
  <p>处理范围：{{scopeName(alerts.handling)}}　分派范围：{{scopeName(alerts.dispatch)}}</p>
  <p v-if="!alerts.handling.length && !error && !busy">尚未配置处理分类，请联系管理员。</p>
  <div class="row">
    <el-select v-model="group" style="width:190px" @change="filter">
      <el-option value="" label="全部可见工单"/>
<el-option value="queue" label="待认领工单"/>
      <el-option value="ASSIGNED" label="我负责的工单"/>
<el-option value="REPLIED" label="我已回复的工单"/>
      <el-option value="CLOSED" label="我已完成的工单"/>
      <el-option v-if="alerts.dispatch.length" value="supervise" label="分类监督"/>
      <el-option v-if="session.user?.roles.includes('admin')" value="gap" label="无工作人员覆盖"/>
    </el-select>
    <el-select v-model="category" style="width:175px" clearable placeholder="全部分类" @change="filter">
      <el-option v-for="code in (alerts.handling.includes('*') ? Object.keys(categories) : alerts.handling)" :key="code" :value="code" :label="scopeName([code])"/>
    </el-select>
    <el-input style="width:200px" v-model="search" placeholder="搜索工单标题" clearable @clear="filter" @keyup.enter="filter"/>
    <el-button @click="filter">查询</el-button>
  </div>
</template>
<el-table v-if="!route.params.id && !error" :data="items" empty-text="暂无工单">
<el-table-column label="问题" min-width="200">
<template #default="{ row }">
<RouterLink :to="base + '/' + encodeURIComponent(row.id)">
<span v-if="dots[row.id]" :style="{color:dots[row.id]==='red'?'#dc3636':'#368eed'}" :title="dots[row.id]==='red'?(staff?'有新工单':'有新进展'):(staff?'待处理':'等待回复')">● </span>{{ row.title }}</RouterLink>
</template>
</el-table-column>
<el-table-column label="分类">
<template #default="{row}">{{scopeName([row.category])}}</template>
</el-table-column>
<el-table-column label="处理人">
<template #default="{row}">{{row.assignee_display_name || '未分派'}}<el-tag v-if="row.uncovered" type="warning">暂无对应工作人员</el-tag>
</template>
</el-table-column>
<el-table-column label="状态" width="110">
<template #default="{ row }">
<el-tag>{{ labels[row.status] }}</el-tag>
</template>
</el-table-column>
<el-table-column v-if="staff && isAdmin" label="操作" fixed="right" width="160">
  <template #default="{row}">
    <div v-if="row.status !== 'CLOSED'">
      <el-button link type="primary" @click="router.push(base+'/'+encodeURIComponent(row.id)+'#dispatch')">{{row.assignee_id?'改派工单':'分派工单'}}</el-button>
      <el-button v-if="row.uncovered" link @click="authorize(row.id,row.category)">授权</el-button>
    </div>
    <span v-else>已关闭</span>
  </template>
</el-table-column>
<el-table-column label="提交时间"  min-width="160">
<template #default="{ row }">{{ timeText(row.created_at) }}</template>
</el-table-column>
</el-table>
<el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" />
</template>
</section>
<el-dialog v-model="compose" title="提交工单 · 请确认问题内容" width="min(620px, 94vw)" :close-on-click-modal="false">
<el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" />
<p class="muted">请核对内容后再提交。工作人员将看到你确认的问题及上下文。</p>
<el-form label-position="top">
<el-form-item label="问题标题">
<el-input v-model="form.title" maxlength="200" />
</el-form-item>
<el-form-item label="分类">
<el-select v-model="form.category">
<el-option v-for="(label,key) in categories" :key="key" :label="label" :value="key" />
</el-select>
</el-form-item>
<el-form-item label="确认问题">
<el-input type="textarea" v-model="form.confirmed_question" maxlength="4000" />
</el-form-item>
<el-form-item label="补充说明（选填）">
<el-input v-model="form.description" type="textarea" :rows="7" maxlength="4000" />
</el-form-item>
</el-form>
<template #footer>
<el-button :disabled="write.busy.value" @click="compose = false">取消</el-button>
<el-button type="primary" :loading="write.busy.value" @click="create">确认并提交</el-button>
</template>
</el-dialog>
</template>
