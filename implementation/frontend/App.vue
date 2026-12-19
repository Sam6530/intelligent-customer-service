<script setup lang="ts">
import {ref} from 'vue'
import {ElInput,ElButton} from 'element-plus'
import {api,csrf,clearToken,Failure,type User,type Turn} from './api'

const user=ref<User>(), checked=ref(false), busy=ref(false), notice=ref('')
const username=ref(''), password=ref(''), question=ref(''), turns=ref<Turn[]>([])
const id=ref(location.hash.match(/^#\/chat\/([\w.-]+)$/)?.[1] || '')
const path=()=>'/conversations/'+encodeURIComponent(id.value)
let retry:{question:string;request_id:string}|undefined
let epoch=0
function route(key:string){
  id.value=key
  history.replaceState(null,'',location.pathname+(key?'#/chat/'+encodeURIComponent(key):''))
}
function clear(){
  epoch++
  user.value=undefined
  checked.value=true
  turns.value=[]
  username.value=password.value=question.value=''
  retry=undefined
  route('')
  clearToken()
}
async function run(action:()=>Promise<void>){
  if(busy.value) return
  busy.value=true
  notice.value=''
  try { await action() }
  catch(e){
    if(e instanceof Failure && e.status===401 && user.value) clear()
    notice.value=e instanceof Error?e.message:'操作失败'
  } finally { busy.value=false }
}
async function restore(){
  if(!id.value) return
  const session=epoch
  const detail=await api<{id:string;turns:Turn[]}>(path())
  if(session!==epoch) return
  if(detail.id!==id.value || !Array.isArray(detail.turns)) throw new Error('会话详情异常')
  turns.value=detail.turns
}
function init(){run(async()=>{
  try {user.value=await api<User>('/auth/me')}
  catch(e){
    if(e instanceof Failure && e.status===401){clear();return}
    throw e
  }
  checked.value=true
  await restore()
})}
function login(){run(async()=>{
  try {
    await csrf()
    user.value=await api<User>('/auth/login',{username:username.value.trim(),password:password.value})
    await csrf()
  } finally {password.value=''}
})}
function logout(){run(async()=>{
  await api('/auth/logout',{})
  clear()
})}
function send(){run(async()=>{
  const text=question.value.trim()
  if(!text || text.length>2000) return
  if(!retry || retry.question!==text) retry={question:text,request_id:crypto.randomUUID()}
  if(!id.value) route((await api<{id:string}>('/conversations',{})).id)
  const result=await api<Turn>(path()+'/messages',retry)
  retry=undefined
  question.value=''
  if(!turns.value.some(t=>t.answer_id===result.answer_id)) turns.value.push(result)
  try {await restore()}
  catch(e){
    if(e instanceof Failure && e.status===401) clear()
    notice.value='已发送，刷新失败'+(!user.value?'，请重新登录':'')
  }
})}
// 串行提交与退出，路由切换或从浏览器历史恢复时重新核验身份。
window.addEventListener('hashchange',()=>location.reload())
window.addEventListener('pageshow',e=>{if(e.persisted) location.reload()})
init()
</script>
<template>
<header><strong>校园事务问答</strong><span v-if="user">{{user.display_name}}　<ElButton :disabled="busy" @click="logout">退出</ElButton></span></header>
<main>
  <small>STUDENT SERVICES　 /　学生服务</small>
  <h1>{{user?'有什么想了解的校园事务？':'欢迎回来'}}</h1>
  <p role="alert" v-if="notice">{{notice}}</p>
  <div v-if="!checked"><ElButton :loading="busy" @click="init">重新检查身份</ElButton></div>
  <form v-else-if="!user" @submit.prevent="login">
    <label>学生账号<ElInput v-model="username" autocomplete="username" placeholder="输入账号" /></label>
    <label>密码<ElInput v-model="password" type="password" autocomplete="current-password" placeholder="输入密码" /></label>
    <ElButton type="primary" native-type="submit" :loading="busy" :disabled="!username.trim()||!password">登录</ElButton>
  </form>
  <template v-else>
    <article v-for="t in turns" :key="t.answer_id">
      <strong>{{t.question}}</strong><p>{{t.answer}}</p>
      <template v-if="t.status==='ANSWERED'">
        <aside v-for="c in t.citations" :key="c.chunk_id">来源 · {{c.title}}　v{{c.version}} · {{c.source}}<br>{{c.excerpt}}</aside>
      </template>
    </article>
    <form @submit.prevent="send">
      <ElInput v-model="question" type="textarea" :rows="4" :maxlength="2000" show-word-limit :disabled="busy" placeholder="例如，校园卡在哪里补办？"/>
      <ElButton type="primary" native-type="submit" :loading="busy" :disabled="!question.trim()">发送</ElButton>
    </form>
  </template>
</main>
</template>
<style>
body{background:#f3f7fa;color:#14324a;font:16px/1.65 system-ui;--el-color-primary:#096962}
header{display:flex;align-items:center;justify-content:space-between;background:white;padding:16px 6%;border-bottom:1px solid #dae5ec}
main{width:min(90%,710px);margin:8vh auto;overflow-wrap:anywhere}
small{color:#096962;letter-spacing:2px;font-weight:bold}
h1{font-size:clamp(24px,4vw,34px);margin:8px 0 24px}
form,article{background:white;border-radius:18px;padding:26px;box-shadow:0 8px 32px #14324a09;margin-bottom:18px}
form,label{display:grid;gap:10px}form{gap:20px}
aside{background:#edf7f5;border-left:3px solid #26877c;padding:12px;color:#245750;font-size:14px}
article{white-space:pre-wrap}
[role=alert]{color:#a63d24}
.el-button--primary,.el-input{height:44px}
</style>
