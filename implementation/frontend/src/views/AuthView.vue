<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { demoMode } from '../api/http'
import { setUser } from '../session'
import { safeRedirect } from '../router'
import { useTask } from '../composables'
const route = useRoute(), router = useRouter()
const mode = ref<'login' | 'register'>('login')
watch(() => route.query.mode, val => { mode.value = val === 'register' ? 'register' : 'login' }, { immediate:true })
const form = reactive({ student_number:'', username: '', password: '', display_name: '' })
const { busy, error, run } = useTask()
function submit() { run(async () => {
  if (!form.username.trim() || !form.password || (mode.value === 'register' && !form.display_name.trim())) throw new Error('请填写完整信息。')
  if (mode.value === 'register') {
    if(!/^[a-z0-9][a-z0-9._-]{2,63}$/.test(form.username.trim())) throw new Error('账号需为 3 至 64 位，以小写字母或数字开头，可含点、下划线和短横线。')
    if(form.password.length < 8 || form.password.length > 128) throw new Error('密码长度需为 8 至 128 位。')
    if(form.display_name.trim().length > 64) throw new Error('显示名称最多 64 字。')
    if (!/^\d{9}$/.test(form.student_number.trim())) throw new Error('请填写 9 位学号。')
    await api.register(form.username.trim(), form.password, form.display_name.trim(), form.student_number.trim())
    if (route.query.mode) await router.replace({path:'/login',query:{redirect:route.query.redirect}})
    mode.value = 'login'; form.password = ''; ElMessage.success('注册成功，请登录。'); return
  }
  setUser(await api.login(form.username.trim(), form.password)); form.password = ''
  await router.replace(safeRedirect(route.query.redirect))
}) }
function fill(name: string) { form.username = name; form.password = 'demo-only' }
</script>
<template><section class="auth-layout"><div class="auth-intro"><span class="eyebrow">CAMPUS SERVICE</span><h1>校园里的问题，<br>在这里找到线索。</h1><p>从一份办事指南开始，让咨询、反馈和处理结果连成完整记录。</p><div class="intro-facts"><span>01 带来源的回答</span><span>02 只属于你的咨询历史</span><span>03 未解决事项转工单</span></div></div><section class="card auth-card"><h2>{{ mode === 'login' ? '欢迎回来' : '创建账号' }}</h2><p class="muted">{{ mode === 'login' ? '登录后开始咨询，保存你的办事记录。' : '学号和姓名核对通过后即可注册。' }}</p><el-alert v-if="error" :title="error" type="error" :closable="false" /><el-form label-position="top" @submit.prevent="submit"><template v-if="mode === 'register'"><el-form-item label="学号"><el-input v-model="form.student_number" maxlength="9" inputmode="numeric" placeholder="请输入学号" /></el-form-item>
<el-form-item label="姓名"><el-input v-model="form.display_name" autocomplete="name" maxlength="64" placeholder="请输入学籍登记姓名" /></el-form-item></template><el-form-item label="账号"><el-input v-model="form.username" autocomplete="username" maxlength="100" /></el-form-item><el-form-item label="密码"><el-input v-model="form.password" type="password" show-password :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" maxlength="128" :placeholder="mode === 'register' ? '至少 8 个字符' : '请输入密码'" /></el-form-item><el-button class="full" type="primary" native-type="submit" :loading="busy">{{ mode === 'login' ? '登录' : '确认注册' }}</el-button></el-form><el-button class="full switch-auth" text :disabled="busy" @click="mode = mode === 'login' ? 'register' : 'login'; error = ''">{{ mode === 'login' ? '还没有账号？去注册' : '已有账号？去登录' }}</el-button><div v-if="demoMode" class="demo-accounts"><small>快捷登录</small><div class="row"><el-button @click="fill('student')">学生</el-button><el-button @click="fill('staff')">工作人员</el-button><el-button @click="fill('admin')">管理员</el-button></div></div></section></section></template>

