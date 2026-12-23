<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, labels } from '../api'
import type { User, Role } from '../api/schema'
import { refreshSession, session } from '../session'
import { useTask, useAccountCleanup, privateGuard, afterWrite } from '../composables'
const { busy, error, run } = useTask(), write = useTask()
import { categories } from '../api/schema'
const handling = ref<string[]>([]), dispatch = ref<string[]>([])
const codes = Object.keys(categories)
const scopeNames = (items:string[] = []) => items.includes('*') ? '全部分类' :
  items.map(k=>categories[k as keyof typeof categories]).join('、') || '无'
function edit(user: User) {
  target.value = user
  roles.value = [...user.roles]
  handling.value = [...(user.handling ?? [])]
  dispatch.value = [...(user.dispatch ?? [])]
  write.error.value = ''
}
function toggle(code:string, kind:'handling'|'dispatch', enabled:boolean) {
  const field = kind === 'handling' ? handling : dispatch
  const set = new Set(field.value.includes('*') ? codes : field.value)
  if (enabled) set.add(code)
  else set.delete(code)
  field.value = [...set]
  if (kind === 'handling' && !enabled) toggle(code,'dispatch',false)
}
const route = useRoute(), router = useRouter()
const creating = ref(false)
const empty = () => ({student_number:'',display_name:'',username:'',password:''})
const form = ref(empty())
useAccountCleanup(() => { creating.value=false; form.value=empty() }, () => {})
function createUser() {
  write.run(async () => {
    const u = form.value, valid = privateGuard()
    if (!/^\d{9}$/.test(u.student_number) || !u.display_name.trim()) throw new Error('请填写 9 位学号和姓名。')
    if (!/^[a-z0-9][a-z0-9._-]{2,63}$/.test(u.username.trim())) throw new Error('账号至少 3 位，以小写字母或数字开头。')
    if (u.password.length < 8) throw new Error('密码至少 8 位。')
    await api.register(u.username.trim(), u.password, u.display_name.trim(), u.student_number)
    if (!valid()) return
    creating.value=false
    ElMessage.success('账号已创建，可在用户列表中分配角色。')
    page.value=1
    await afterWrite(load)
  })
}
const items = ref<User[]>([]), total = ref(0), page = ref(1), target = ref<User | null>(null), roles = ref<Role[]>([])
async function load() { const valid = privateGuard(), data = await api.users(page.value); if (valid()) { items.value = data.items; total.value = data.total } }
onMounted(() => run(load)); useAccountCleanup(() => { items.value = []; target.value = null; total.value = 0 }, () => { roles.value = [] })
function save() { write.run(async () => {
  if (!target.value || !roles.value.length) throw new Error('请至少保留一个角色。')
  const key = target.value.id
  const remaining = (codes:string[]) => roles.value.includes('staff') ? codes : []
  const summary = ['确认修改 ' + target.value.display_name + ' 的角色为 ' + roles.value.map(r=>labels[r]).join('、')]
  for (const [name, prior, next] of [
    ['处理',target.value.handling ?? [],remaining(handling.value)],
    ['分派',target.value.dispatch ?? [],remaining(dispatch.value)]
  ] as const) {
    const removed = (prior.includes('*') ? codes : prior).filter(k => !next.includes('*') && !next.includes(k))
    if (removed.length) summary.push('将撤销' + name + '权：' + scopeNames(removed))
  }
  try { await ElMessageBox.confirm(summary.join('。'), '修改权限', { confirmButtonText: '确认修改', cancelButtonText: '取消', type: 'warning' }) } catch { return }
  await api.roles(key, roles.value, roles.value.includes('staff') ? handling.value : [], roles.value.includes('staff') ? dispatch.value : []); target.value = null
  await afterWrite(async () => { if (key === session.user?.id) await refreshSession(); await load() })
}) }
</script>
<template>
<div class="page-heading">
<div>
<span class="eyebrow">ACCESS MANAGEMENT</span>
<h1>用户与权限</h1>
<p>管理用户账号，设置工单处理与分派权限。</p>
</div>
<div class="row"><el-button :loading="busy" @click="run(load)">刷新用户</el-button>
<el-button type="primary" @click="creating=true; write.error.value=''">新增用户</el-button></div>
<el-dialog v-model="creating" title="新增用户" width="min(440px,94vw)" :close-on-click-modal="false" @closed="form=empty()">
  <el-alert v-if="write.error.value" type="error" :title="write.error.value" :closable="false"/>
  <el-form label-position="top" @submit.prevent="createUser">
<el-form-item label="学号"><el-input v-model="form.student_number" maxlength="9" inputmode="numeric" placeholder="请输入学号" /></el-form-item>
<el-form-item label="姓名"><el-input v-model="form.display_name" autocomplete="name" maxlength="64" placeholder="请输入学籍登记姓名" /></el-form-item>
    <el-form-item label="账号"><el-input v-model="form.username" maxlength="64" autocomplete="off"/></el-form-item>
    <el-form-item label="密码"><el-input v-model="form.password" type="password" autocomplete="new-password" show-password maxlength="128"/></el-form-item>
    <el-button type="primary" native-type="submit" :loading="write.busy.value">创建账号</el-button>
  </el-form>
</el-dialog>
</div>
<el-alert v-if="error || write.error.value" :title="error || write.error.value" type="error" :closable="false" />
<div class="row" v-if="route.query.ticket && route.query.category">
  <p>选择工作人员并在权限中勾选「{{ categories[String(route.query.category) as keyof typeof categories] }}」的处理权限，保存后返回工单分派。</p>
  <el-button @click="router.push('/staff/tickets/'+encodeURIComponent(String(route.query.ticket)))">返回工单</el-button>
</div>
<section class="card"  v-loading="busy">
<el-table :data="items" empty-text="暂无用户">
<el-table-column prop="display_name" label="用户" min-width="150" />
<el-table-column prop="id" label="用户 ID" min-width="150" />
<el-table-column label="角色" min-width="180">
<template #default="{ row }">
<div class="tags">
<el-tag v-for="r in row.roles" :key="r">{{ labels[r] }}</el-tag>
</div>
</template>
</el-table-column>
<el-table-column label="处理 / 分派" min-width="200">
<template #default="{row}">
  <span v-if="row.roles.includes('admin')">全部分类 / 全部分类</span>
  <template v-else-if="row.roles.includes('staff')">{{scopeNames(row.handling)}} / {{scopeNames(row.dispatch)}}</template>
  <span v-else>无</span>
</template>
</el-table-column>
<el-table-column label="操作" width="120">
<template #default="{ row }">
<el-button text type="primary" @click="edit(row)">修改角色</el-button>
</template>
</el-table-column>
</el-table>
<el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" />
</section>
<el-dialog :model-value="!!target" title="修改用户角色" width="min(480px, 92vw)" @close="target = null">
<p>{{ target?.display_name }} · {{ target?.id }}</p>
<el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" />
<el-checkbox-group v-model="roles">
<el-checkbox value="student">学生</el-checkbox>
<el-checkbox value="staff">工作人员</el-checkbox>
<el-checkbox value="admin">管理员</el-checkbox>
</el-checkbox-group>
<p v-if="roles.includes('admin')">管理员可处理和分派全部分类。</p>
<template v-if="roles.includes('staff')">
  <p>工作人员权限 · {{ handling.includes('*') ? '全部分类' : '按分类授权' }}</p>
  <div v-for="(name, code) in categories" :key="code" class="row">
    <span style="flex:1">{{ name }}</span>
    <el-checkbox :model-value="handling.includes('*') || handling.includes(code)" @change="(v: unknown) => toggle(code,'handling',!!v)">处理</el-checkbox>
    <el-checkbox :disabled="!handling.includes('*') && !handling.includes(code)" :model-value="dispatch.includes('*') || dispatch.includes(code)" @change="(v: unknown) => toggle(code,'dispatch',!!v)">分派</el-checkbox>
  </div>
</template>
<template #footer>
<el-button :disabled="write.busy.value" @click="target = null">取消</el-button>
<el-button type="primary" :loading="write.busy.value" @click="save">保存权限</el-button>
</template>
</el-dialog>
</template>
