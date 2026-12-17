import { ref, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import { errorText } from './api/http'
import { session } from './session'

export function useTask() {
  const busy = ref(false)
  const error = ref('')
  let alive = true
  let running = 0
  onUnmounted(() => { alive = false })
  async function run(task: () => Promise<void>, concurrent = false) {
    if (busy.value && !concurrent) return
    running++
    busy.value = true; error.value = ''
    try { await task() } catch (e) { if (alive) error.value = errorText(e) }
    finally { running--; if (alive) busy.value = running > 0 }
  }
  return { busy, error, run }
}
export function useAccountCleanup(clearPrivate: () => void, clearDraft: () => void = () => {}) {
  window.addEventListener('private-state-clear', clearPrivate)
  window.addEventListener('account-changed', clearDraft)
  onUnmounted(() => {
    window.removeEventListener('private-state-clear', clearPrivate)
    window.removeEventListener('account-changed', clearDraft)
  })
}
export function privateGuard() {
  const revision = session.revision
  return () => revision === session.revision && !!session.user
}
export async function afterWrite(refresh: () => Promise<void>) {
  ElMessage.success('操作已成功。')
  try { await refresh() } catch (error) { ElMessage.warning(`操作已成功，但刷新失败：${errorText(error)}`) }
}
