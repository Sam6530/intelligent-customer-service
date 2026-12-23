<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, labels } from '../api'
import type { Conversation, Answer } from '../api/schema'
import { newRequestId } from '../api/http'
import { session } from '../session'
import { useTask, useAccountCleanup, privateGuard } from '../composables'
import SafeMarkdown from '../components/SafeMarkdown.vue'
import SourceLink from '../components/SourceLink.vue'
import { questionDraft, ticketDraft } from '../drafts'
const router = useRouter(), route = useRoute()
const { busy, error, run } = useTask()
const question = questionDraft, conversation = ref<Conversation | null>(null), thread = ref<HTMLElement>()
const pending = ref<{ question: string; request_id: string } | null>(null)
const feedbackTarget = ref<Answer | null>(null), helpful = ref(true), comment = ref('')
const feedbackTask = useTask()
const recent = ref<Omit<Conversation, 'turns'>[]>([])
const recentPage = ref(1), recentTotal = ref(0), recentError = ref(false)
const drafts = new Map<string, string>()
let recentVersion = 0
async function refreshRecent(page = 1) {
  const version = ++recentVersion, valid = privateGuard()
  if (!session.user) return
  loadingRecent.value = true
  recentError.value = false
  try {
    const data = await api.conversations(page)
    if (valid() && version === recentVersion) {
      recent.value = page === 1 ? data.items : recent.value.concat(data.items)
      recentTotal.value = data.total
      recentPage.value = page
    }
  } catch {
    if (valid() && version === recentVersion) recentError.value = true
  } finally {
    if (version === recentVersion) loadingRecent.value = false
  }
}
const historyOpen = ref(window.innerWidth > 700)
function ifSmallClose() {
  if (window.innerWidth <= 700) historyOpen.value = false
}
const loadingRecent = ref(false)
const historyGroups = computed(() => {
  const today = new Date()
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  const groups = new Map<string, { label: string, items: typeof recent.value }>()
  for (const item of recent.value) {
    const date = new Date(item.updated_at)
    const key = date.toDateString()
    const label = key === today.toDateString() ? '今天'
      : key === yesterday.toDateString() ? '昨天'
      : date.getMonth() + 1 + '月' + date.getDate() + '日'
    if (!groups.has(key)) groups.set(key, { label, items: [] })
    groups.get(key)!.items.push(item)
  }
  return groups
})
function enter(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  if (!event.repeat && !busy.value && question.value.trim()) send()
}
watch(() => session.user?.id, id => {
  if (id) void refreshRecent()
}, { immediate: true })
let loadVersion = 0
let creatingRoute = false
function canNavigate() {
  if (!busy.value || !session.user || creatingRoute) return true
  ElMessage.info('当前请求仍在处理中，请稍候。')
  return false
}
onBeforeRouteLeave(canNavigate)
onBeforeRouteUpdate(canNavigate)
async function load() {
  const version = ++loadVersion
  conversation.value = null
  if (!route.params.id || !session.user) return
  const valid = privateGuard(), data = await api.conversation(String(route.params.id))
  if (valid() && version === loadVersion) conversation.value = data
}
watch(() => route.params.id, (id, old) => {
  if (busy.value) return
  if (old !== undefined || id) {
    if (question.value) drafts.set(String(old || ''), question.value)
    else drafts.delete(String(old || ''))
    question.value = drafts.get(String(id || '')) || ''
  }
  pending.value = null
  feedbackTarget.value = null
  comment.value = ''
  run(load)
}, { immediate: true })
useAccountCleanup(() => { recentVersion++; recent.value = []; recentTotal.value = 0; drafts.clear(); loadVersion++; conversation.value = null; feedbackTarget.value = null }, () => { question.value = ''; pending.value = null; comment.value = ''; router.replace('/chat') })
function send() { run(async () => {
  if (!session.user) { ElMessage.info('请先登录，问题会保留在当前页面。'); return }
  const text = question.value.trim()
  if (!text) return
  const valid = privateGuard()
  if (!pending.value || pending.value.question !== text) pending.value = { question: text, request_id: newRequestId() }
  if (route.params.id && !conversation.value) throw new Error('会话未加载，请刷新页面后重试。')
  if (!conversation.value) {
    const created = await api.createConversation()
    if (!valid()) return
    drafts.delete('')
    conversation.value = {...created, turns:[]}
    // replace 后保留同一个组件、输入和正在进行的提交。
    creatingRoute = true
    try { await router.replace('/chat/' + encodeURIComponent(created.id)) }
    finally { creatingRoute = false }
  }
  const request = pending.value || { question: text, request_id: newRequestId() }
  pending.value = request
  const result = await api.ask(conversation.value!.id, request.question, request.request_id)
  if (!valid()) return
  if (!conversation.value!.turns.some(m => m.question_id === result.question_id)) conversation.value!.turns.push(result)
  question.value = ''; pending.value = null
  drafts.delete(conversation.value!.id)
  void refreshRecent()
  await nextTick(); thread.value?.scrollIntoView({ behavior: 'smooth', block: 'end' })
}) }
function openFeedback(answer: Answer) { feedbackTarget.value = answer; helpful.value = true; comment.value = ''; feedbackTask.error.value = '' }
function saveFeedback() { feedbackTask.run(async () => { if (!feedbackTarget.value) return; await api.feedback(feedbackTarget.value.answer_id, helpful.value, comment.value); feedbackTarget.value = null; ElMessage.success('反馈已保存，谢谢你的帮助。') }) }
function transfer(answer: Answer | null, q: string) { Object.assign(ticketDraft, { answer_id: answer?.answer_id || '', conversation_id: conversation.value?.id || '', confirmed_question:q, category:'GENERAL', title:q.slice(0,100), description:'' }); router.push({ path: '/tickets', query: { compose: '1' } }) }
</script>
<template>
<el-alert v-if="error" :title="error" type="error" :closable="false" /><div v-if="error && pending && !busy && session.user" class="row"><el-button @click="question = pending.question; send()">重试原问题</el-button><el-button @click="transfer(null, pending.question)">直接转人工工单</el-button></div><section class="chat-panel chat-shell">
  <aside v-if="session.user" class="chat-sidebar" :class="{collapsed: !historyOpen}">
    <div class="side-top">
      <strong v-if="historyOpen">历史会话</strong>
      <button type="button" class="side-switch" :aria-expanded="historyOpen"
        :aria-label="historyOpen ? '收起侧边栏' : '展开侧边栏'" :title="historyOpen ? '收起侧边栏' : '展开侧边栏'"
        @click="historyOpen = !historyOpen">
        <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <rect x="2" y="3" width="16" height="14" rx="2"/><path d="M7 3v14"/>
        </svg>
      </button>
    </div>
    <button type="button" class="new-chat" :disabled="busy" title="新咨询" aria-label="新咨询"
      @click="router.push('/chat'); conversation = null; pending = null; question = ''; ifSmallClose()">
      <span aria-hidden="true">＋</span><span v-if="historyOpen">新咨询</span>
    </button>
    <template v-if="historyOpen">
  <nav class="history-list" aria-label="历史会话">
    <div v-for="[key, group] in historyGroups" :key="key">
      <h3>{{ group.label }}</h3>
      <RouterLink v-for="item in group.items" :key="item.id" :to="'/chat/' + encodeURIComponent(item.id)"
        @click="ifSmallClose()">{{ item.title }}</RouterLink>
    </div>
    <p v-if="loadingRecent" class="muted">加载中…</p>
    <el-button v-else-if="recentError" text @click="refreshRecent(recent.length ? recentPage + 1 : 1)">加载失败，点击重试</el-button>
    <p v-else-if="!recent.length" class="muted">还没有咨询记录</p>
    <el-button v-else-if="recent.length < recentTotal" text @click="refreshRecent(recentPage + 1)">加载更多</el-button>
  </nav>
      <RouterLink class="all-history" to="/history">全部咨询历史 →</RouterLink>
    </template>
  </aside>
  <div class="chat-body"><div v-if="!conversation?.turns.length" class="chat-welcome"><div class="assistant-symbol">问</div><h2>从一个校园问题开始</h2><p>回答会附上来源。资料不足时，我会明确告诉你。</p><div class="suggestions"><button @click="question = '校园卡丢了应该怎么办？'">校园卡丢了应该怎么办？ <span>↗</span></button><button @click="question = '图书馆借的书怎么续借？'">图书馆借的书怎么续借？ <span>↗</span></button><button @click="router.push('/knowledge')">先看看办事指南 <span>↗</span></button></div><div class="quiet-note">请勿输入密码、证件号码等敏感信息。</div></div><div v-else class="messages" aria-live="polite"><article v-for="message in conversation.turns" :key="message.question_id" class="message-pair"><div class="question-bubble">{{ message.question }}</div><div class="answer-block"><div class="answer-heading"><span class="mini-symbol">问</span><strong>校园事务助手</strong><el-tag :type="message.status === 'ANSWERED' ? 'success' : 'warning'" size="small">{{ labels[message.status] }}</el-tag></div><SafeMarkdown :text="message.answer" /><div v-if="message.citations.length" class="citations"><h4>参考来源</h4><details v-for="citation in message.citations" :key="citation.chunk_id"><summary>{{ citation.title }} · 版本 {{ citation.version }}</summary><p>{{ citation.excerpt }}</p><SourceLink :source="citation.source" /><p class="muted">引用为回答时的资料快照；当前有效性请查看最新指南。{{ citation.source_current_status_label ? '记录状态：' + (labels[citation.source_current_status_label] || citation.source_current_status_label) : '' }}</p><RouterLink :to="'/knowledge/' + encodeURIComponent(citation.knowledge_id)">查看最新资料</RouterLink></details></div><div class="row answer-actions"><el-button text @click="openFeedback(message)">评价回答</el-button><el-button text @click="transfer(message, message.question)">仍未解决，转工单 →</el-button></div></div></article><div ref="thread"></div></div><div v-if="busy" class="thinking" role="status">正在查询资料，请稍候…</div><form class="composer" @submit.prevent="send"><el-input v-model="question" @keydown="enter" type="textarea" :rows="3" :maxlength="2000" resize="none" placeholder="输入你的校园事务问题…" aria-label="咨询问题" :disabled="busy" /><div class="composer-bottom"><span>{{ session.user ? '回车发送，Shift + 回车换行' : '登录后即可提问；也可以先浏览知识库' }}</span><el-button type="primary" native-type="submit" :loading="busy" :disabled="!question.trim()">发送问题 ↑</el-button></div></form></div></section><el-dialog :model-value="!!feedbackTarget" title="这次回答有帮助吗？" width="min(480px, 92vw)" @close="feedbackTarget = null"><el-alert v-if="feedbackTask.error.value" :title="feedbackTask.error.value" type="error" :closable="false" /><el-radio-group v-model="helpful"><el-radio-button :value="true">有帮助</el-radio-button><el-radio-button :value="false">没解决问题</el-radio-button></el-radio-group><el-input v-model="comment" class="spaced" type="textarea" :rows="3" maxlength="500" placeholder="补充建议（选填）" /><template #footer><el-button @click="feedbackTarget = null">取消</el-button><el-button type="primary" :loading="feedbackTask.busy.value" @click="saveFeedback">提交反馈</el-button></template></el-dialog></template>

<style scoped>
.new-chat { display:flex; align-items:center; justify-content:center; gap:6px; border:1px solid #cadfd4; border-radius:9px; padding:9px 0; background:white; color:#17634d; font:inherit; font-size:14px; cursor:pointer; margin-bottom:16px }
.new-chat:hover { background:#e4f3ef }
.new-chat:disabled { opacity:.5; cursor:wait }
.new-chat span:first-child { font-size:18px; line-height:18px }
.chat-body .messages { flex:1 1 0; min-height:155px; max-height:none }
.chat-body .chat-welcome { margin:auto 0; overflow-y:auto; min-height:150px }
.chat-body .composer { flex-shrink:0 }
.chat-shell { display:flex; position:relative; height:calc(100dvh - 168px); min-height:460px }
.chat-body { flex:1; min-width:0; display:flex; flex-direction:column }
.chat-body .composer { margin-top:auto }
.chat-sidebar { flex:0 0 clamp(205px,23%,275px); min-width:0; display:flex; flex-direction:column; background:#f6f8f6; border-right:1px solid #e5ebe6; padding:12px }
.chat-sidebar.collapsed { flex:0 0 48px; padding:12px 6px; box-sizing:border-box }
.side-top { display:flex; justify-content:space-between; align-items:center; padding-left:10px; font-size:15px; margin-bottom:12px }
.collapsed .side-top { padding:0; justify-content:center }
.side-switch { display:grid; place-items:center; background:transparent; color:#466354; width:34px; height:34px; border:0; border-radius:8px; cursor:pointer }
.side-switch:hover { background:#e2ece5 }
.history-list { display:block; flex:1 1 0; min-height:0; margin:0; overflow-y:auto; overflow-x:hidden }
@media(max-width:700px) {
  .chat-sidebar:not(.collapsed) { position:absolute; inset:0 auto 0 0; width:min(285px,85%); z-index:5; box-shadow:6px 0 18px #26452c16 }
  .chat-sidebar.collapsed { flex-basis:38px; padding-inline:2px }
}
.history-list h3 { font-size:13px; color:#627771; font-weight:500; margin:16px 10px 4px }
.history-list div:first-child h3 { margin-top:0 }
.history-list a { display:block; padding:8px 10px; line-height:21px; border-radius:9px; color:#243e38; text-decoration:none; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; font-size:15px }
.history-list a:hover { background:#f3f7f5 }
.history-list a.router-link-exact-active { background:#e4f3ef; color:#125c49 }
.all-history { display:block; text-align:left; padding:14px 10px 0; border-top:1px solid #e1eae7; color:#146b56; text-decoration:none; font-size:14px }
.question-bubble { white-space:pre-wrap }
</style>
