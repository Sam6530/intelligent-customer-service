<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { api, labels } from '../api'
import type { User, Role } from '../api/schema'
import { refreshSession, session } from '../session'
import { useTask, useAccountCleanup, privateGuard, afterWrite } from '../composables'
const { busy, error, run } = useTask(), write = useTask()
const items = ref<User[]>([]), total = ref(0), page = ref(1), target = ref<User | null>(null), roles = ref<Role[]>([])
async function load() { const valid = privateGuard(), data = await api.users(page.value); if (valid()) { items.value = data.items; total.value = data.total } }
onMounted(() => run(load)); useAccountCleanup(() => { items.value = []; target.value = null; total.value = 0 }, () => { roles.value = [] })
function save() { write.run(async () => {
  if (!target.value || !roles.value.length) throw new Error('请至少保留一个角色。')
  const key = target.value.id
  try { await ElMessageBox.confirm(`确认修改 ${target.value.display_name} 的角色为：${roles.value.map(r => labels[r]).join('、')}？`, '修改权限', { confirmButtonText: '确认修改', cancelButtonText: '取消', type: 'warning' }) } catch { return }
  await api.roles(key, roles.value); target.value = null
  await afterWrite(async () => { if (key === session.user?.id) await refreshSession(); await load() })
}) }
</script>
<template><div class="page-heading"><div><span class="eyebrow">ACCESS MANAGEMENT</span><h1>用户与权限</h1><p>按职责分配角色，具体数据范围由后端授权控制。</p></div><el-button :loading="busy" @click="run(load)">刷新用户</el-button></div><el-alert v-if="error || write.error.value" :title="error || write.error.value" type="error" :closable="false" /><section class="card" v-loading="busy"><el-table :data="items" empty-text="暂无用户"><el-table-column prop="display_name" label="用户" min-width="150" /><el-table-column prop="id" label="用户 ID" min-width="150" /><el-table-column label="角色" min-width="180"><template #default="{ row }"><div class="tags"><el-tag v-for="r in row.roles" :key="r">{{ labels[r] }}</el-tag></div></template></el-table-column><el-table-column label="操作" width="120"><template #default="{ row }"><el-button text type="primary" @click="target = row; roles = [...row.roles]; write.error.value = ''">修改角色</el-button></template></el-table-column></el-table><el-pagination v-if="total > 8" v-model:current-page="page" :total="total" :page-size="8" layout="prev, pager, next" @current-change="run(load)" /></section><el-dialog :model-value="!!target" title="修改用户角色" width="min(480px, 92vw)" @close="target = null"><p>{{ target?.display_name }} · {{ target?.id }}</p><el-alert v-if="write.error.value" :title="write.error.value" type="error" :closable="false" /><el-checkbox-group v-model="roles"><el-checkbox value="student">学生</el-checkbox><el-checkbox value="staff">工作人员</el-checkbox><el-checkbox value="admin">管理员</el-checkbox></el-checkbox-group><template #footer><el-button :disabled="write.busy.value" @click="target = null">取消</el-button><el-button type="primary" :loading="write.busy.value" @click="save">保存权限</el-button></template></el-dialog></template>
