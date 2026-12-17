<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, labels, timeText } from '../api'
import type { Knowledge, PublicRow } from '../api/schema'
import { useTask, useAccountCleanup } from '../composables'
import SafeMarkdown from '../components/SafeMarkdown.vue'
import SourceLink from '../components/SourceLink.vue'
const route = useRoute(), router = useRouter()
const { busy, error, run } = useTask()
const items = ref<PublicRow[]>([]), detail = ref<Knowledge | null>(null), total = ref(0), page = ref(1), q = ref('')
let loadVersion = 0
async function load() {
  const version = ++loadVersion
  detail.value = null
  if (route.params.id) { const data = await api.knowledgeDetail(String(route.params.id)); if (version === loadVersion) detail.value = data }
  else { const data = await api.knowledge(page.value, q.value); if (version === loadVersion) { items.value = data.items; total.value = data.total } }
}
watch(() => route.params.id, () => { page.value = 1; run(load, true) }, { immediate: true })
useAccountCleanup(() => { loadVersion++; items.value = []; detail.value = null }, () => run(load))
</script>
<template><div class="page-heading"><div><span class="eyebrow">KNOWLEDGE BASE</span><h1>办事知识库</h1><p>先找到指南，再把事情办好。</p></div><el-button v-if="detail" @click="router.push('/knowledge')">返回知识库</el-button></div><el-alert v-if="error" :title="error" type="error" :closable="false" /><div v-loading="busy" class="min-height"><article v-if="detail" class="card article"><el-tag>{{ labels[detail.index_status] }}</el-tag><h2>{{ detail.title }}</h2><p class="muted">版本 {{ detail.version }} · {{ timeText(detail.updated_at) }}</p><SafeMarkdown :text="detail.content" /><div class="source-box">资料来源：<SourceLink :source="detail.source_url || detail.source_name" /></div><el-button type="primary" @click="router.push('/chat')">继续向助手提问</el-button></article><template v-else><form class="searchbar" @submit.prevent="page = 1; run(load)"><el-input v-model="q" placeholder="搜索办事事项，例如校园卡、图书借阅" clearable aria-label="搜索知识" /><el-button type="primary" native-type="submit" :loading="busy">搜索指南</el-button></form><div class="knowledge-grid"><button v-for="item in items" :key="item.id" class="card knowledge-card" @click="router.push('/knowledge/' + encodeURIComponent(item.id))"><div class="row between"><span class="book-icon">▤</span><el-tag type="info" size="small">{{ labels[item.visibility_scope] }}</el-tag></div><h2>{{ item.title }}</h2><p>{{ (item.summary || item.source_name).replace(/[#>*]/g, '').slice(0, 95) }}</p><div class="card-bottom">版本 {{ item.version }} <span>查看指南 ↗</span></div></button></div><el-empty v-if="!busy && !items.length" description="暂时没有匹配的指南，请换个关键词。" /><el-pagination v-if="total > 8" v-model:current-page="page" :page-size="8" :total="total" layout="prev, pager, next" @current-change="run(load)" /></template></div></template>
