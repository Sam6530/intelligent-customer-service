<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, timeText } from '../api'
import type { Conversation } from '../api/schema'
import { useTask, useAccountCleanup, privateGuard } from '../composables'
const { busy, error, run } = useTask(), router = useRouter()
const items = ref<Omit<Conversation,'turns'>[]>([]), total = ref(0), page = ref(1)
async function load() { const valid = privateGuard(), data = await api.conversations(page.value); if (valid()) { items.value = data.items; total.value = data.total } }
onMounted(() => run(load)); useAccountCleanup(() => { items.value = []; total.value = 0 })
</script>
<template><div class="page-heading"><div><span class="eyebrow">MY CONVERSATIONS</span><h1>我的咨询历史</h1><p>回到上次的问题，继续寻找答案。</p></div><el-button :loading="busy" @click="run(load)">刷新记录</el-button></div><el-alert v-if="error" :title="error" type="error" :closable="false" /><section class="card" v-loading="busy"><el-table :data="items" empty-text="还没有咨询记录"><el-table-column label="咨询主题" min-width="200"><template #default="{ row }"><RouterLink :to="'/chat/' + encodeURIComponent(row.id)">{{ row.title }}</RouterLink></template></el-table-column><el-table-column label="更新时间" min-width="160"><template #default="{ row }">{{ timeText(row.updated_at) }}</template></el-table-column><el-table-column label="操作" width="110"><template #default="{ row }"><el-button text type="primary" @click="router.push('/chat/' + encodeURIComponent(row.id))">继续咨询</el-button></template></el-table-column></el-table><el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" /></section></template>
