<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, labels } from './api'
import { demoMode } from './api/http'
import { session, setUser, refreshSession, hasRole } from './session'
import { useTask } from './composables'
const router = useRouter(), route = useRoute()
const { busy, error, run } = useTask()
const initial = computed(() => session.user?.display_name.slice(0, 1) || '访')
watch(() => session.user?.roles.join(','), () => {
  if (session.user && route.meta.role && !hasRole(String(route.meta.role))) router.replace('/chat')
})
async function logout() { await run(async () => { await api.logout(); setUser(null); window.dispatchEvent(new Event('account-changed')); await router.push('/chat'); ElMessage.success('已退出登录') }) }
</script>
<template>
  <div class="app-shell">
    <aside class="sidebar">
      <RouterLink class="brand" to="/chat"><span class="brand-icon">问</span><span>校园事务助手<small>智能客服或校园事务问答系统</small></span></RouterLink>
      <div class="nav-caption">服务中心</div>
      <nav aria-label="主导航">
        <RouterLink to="/chat"><span aria-hidden="true">◈</span> 智能问答</RouterLink>
        <RouterLink to="/knowledge"><span aria-hidden="true">▤</span> 办事知识库</RouterLink>
        <RouterLink to="/history"><span aria-hidden="true">◷</span> 我的咨询历史</RouterLink>
        <RouterLink to="/tickets"><span aria-hidden="true">▣</span> 我的工单</RouterLink>
      </nav>
      <template v-if="hasRole('staff') || hasRole('admin')"><div class="nav-caption">工作台</div><nav aria-label="管理导航">
        <RouterLink v-if="hasRole('staff')" to="/staff/tickets">工单处理</RouterLink>
        <RouterLink v-if="hasRole('admin')" to="/admin/knowledge">知识管理</RouterLink>
        <RouterLink v-if="hasRole('admin')" to="/admin/users">用户与权限</RouterLink>
      </nav></template>
      <div class="sidebar-note"><span class="status-dot"></span> 回答附带资料来源<p>遇到未解决的问题，可提交工单，由工作人员跟进。</p></div>
      <div class="identity"><div class="avatar">{{ initial }}</div><div class="identity-text"><strong>{{ session.user?.display_name || '访客' }}</strong><small>{{ session.user?.roles.map(r => labels[r]).join(' · ') || '登录后保存咨询记录' }}</small></div></div>
    </aside>
    <main class="main">
      <header class="topbar"><span>校园服务 <span class="muted">/</span> 让每一件事都有回应</span><div class="row"><el-button v-if="session.user" :loading="busy" @click="run(async () => { await refreshSession(); ElMessage.success('身份已刷新') })">刷新身份</el-button><el-button v-if="session.user" :loading="busy" @click="logout">退出</el-button><el-button v-else type="primary" @click="router.push({ path: '/login', query: { redirect: route.fullPath } })">登录 / 注册</el-button></div></header>
      <div class="content">
        <el-alert v-if="demoMode" title="演示模式：全部为合成资料，刷新页面会重置数据；不代表学校规定。" type="warning" :closable="false" show-icon />
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-alert v-if="session.expired" title="登录已失效，请重新登录。尚未提交的表单内容会保留。" type="warning" :closable="false" />
        <RouterView />
      </div>
      <footer>智能客服或校园事务问答系统 · 请以有效办事指南及工作人员确认为准</footer>
    </main>
  </div>
</template>

