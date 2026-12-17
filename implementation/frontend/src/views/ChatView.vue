<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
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
watch(() => route.params.id, () => { if (busy.value) return; pending.value = null; run(load) }, { immediate: true })
useAccountCleanup(() => { loadVersion++; conversation.value = null; feedbackTarget.value = null }, () => { question.value = ''; pending.value = null; comment.value = ''; router.replace('/chat') })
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
  await nextTick(); thread.value?.scrollIntoView({ behavior: 'smooth', block: 'end' })
}) }
function openFeedback(answer: Answer) { feedbackTarget.value = answer; helpful.value = true; comment.value = ''; feedbackTask.error.value = '' }
function saveFeedback() { feedbackTask.run(async () => { if (!feedbackTarget.value) return; await api.feedback(feedbackTarget.value.answer_id, helpful.value, comment.value); feedbackTarget.value = null; ElMessage.success('反馈已保存，谢谢你的帮助。') }) }
function transfer(answer: Answer | null, q: string) { Object.assign(ticketDraft, { answer_id: answer?.answer_id || '', conversation_id: conversation.value?.id || '', confirmed_question:q, category:'GENERAL', title:q.slice(0,100), description:'' }); router.push({ path: '/tickets', query: { compose: '1' } }) }
</script>
<template><div class="page-heading"><div><span class="eyebrow">YOUR CAMPUS ASSISTANT</span><h1>你好，有什么可以帮你？</h1><p>描述你的问题，我会从校园办事资料中寻找答案。</p></div><el-button :disabled="busy" @click="router.push('/chat'); conversation = null; pending = null; question = ''">＋ 新咨询</el-button></div><el-alert v-if="error" :title="error" type="error" :closable="false" /><div v-if="error && pending && !busy && session.user" class="row"><el-button @click="question = pending.question; send()">重试原问题</el-button><el-button @click="transfer(null, pending.question)">直接转人工工单</el-button></div><section class="chat-panel"><div v-if="!conversation?.turns.length" class="chat-welcome"><div class="assistant-symbol">问</div><h2>从一个校园问题开始</h2><p>回答会附上来源。资料不足时，我会明确告诉你。</p><div class="suggestions"><button @click="question = '校园卡丢了应该怎么办？'">校园卡丢了应该怎么办？ <span>↗</span></button><button @click="question = '图书馆借的书怎么续借？'">图书馆借的书怎么续借？ <span>↗</span></button><button @click="router.push('/knowledge')">先看看办事指南 <span>↗</span></button></div><div class="quiet-note">请勿输入密码、证件号码等敏感信息。</div></div><div v-else class="messages" aria-live="polite"><article v-for="message in conversation.turns" :key="message.question_id" class="message-pair"><div class="question-bubble">{{ message.question }}</div><div class="answer-block"><div class="answer-heading"><span class="mini-symbol">问</span><strong>校园事务助手</strong><el-tag :type="message.status === 'ANSWERED' ? 'success' : 'warning'" size="small">{{ labels[message.status] }}</el-tag></div><SafeMarkdown :text="message.answer" /><div v-if="message.citations.length" class="citations"><h4>参考来源</h4><details v-for="citation in message.citations" :key="citation.chunk_id"><summary>{{ citation.title }} · 版本 {{ citation.version }}</summary><p>{{ citation.excerpt }}</p><SourceLink :source="citation.source" /><p class="muted">引用为回答时的资料快照；当前有效性请查看最新指南。{{ citation.source_current_status_label ? '记录状态：' + (labels[citation.source_current_status_label] || citation.source_current_status_label) : '' }}</p><RouterLink :to="'/knowledge/' + encodeURIComponent(citation.knowledge_id)">查看最新资料</RouterLink></details></div><div class="row answer-actions"><el-button text @click="openFeedback(message)">评价回答</el-button><el-button text @click="transfer(message, message.question)">仍未解决，转工单 →</el-button></div></div></article><div ref="thread"></div></div><div v-if="busy" class="thinking" role="status">正在查询资料，请稍候…</div><form class="composer" @submit.prevent="send"><el-input v-model="question" type="textarea" :rows="3" :maxlength="2000" resize="none" placeholder="输入你的校园事务问题…" aria-label="咨询问题" :disabled="busy" /><div class="composer-bottom"><span>{{ session.user ? '回答将保存到我的咨询历史' : '登录后即可提问；也可以先浏览知识库' }}</span><el-button type="primary" native-type="submit" :loading="busy" :disabled="!question.trim()">发送问题 ↑</el-button></div></form></section><el-dialog :model-value="!!feedbackTarget" title="这次回答有帮助吗？" width="min(480px, 92vw)" @close="feedbackTarget = null"><el-alert v-if="feedbackTask.error.value" :title="feedbackTask.error.value" type="error" :closable="false" /><el-radio-group v-model="helpful"><el-radio-button :value="true">有帮助</el-radio-button><el-radio-button :value="false">没解决问题</el-radio-button></el-radio-group><el-input v-model="comment" class="spaced" type="textarea" :rows="3" maxlength="500" placeholder="补充建议（选填）" /><template #footer><el-button @click="feedbackTarget = null">取消</el-button><el-button type="primary" :loading="feedbackTask.busy.value" @click="saveFeedback">提交反馈</el-button></template></el-dialog></template>
