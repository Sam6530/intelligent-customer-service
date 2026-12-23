import { reactive } from 'vue'
import { api } from './api'
import { ApiError, resetSessionRequests } from './api/http'
import type { User } from './api/schema'

export const session = reactive({ user: null as User | null, initialized: false, revision: 0, expired: false })
let lastOwner: string | null = null
export function setUser(user: User | null, expired = false) {
  // 失效时清空已加载的私有数据；保留表单。确认换账号后再清除草稿。
  const switched = !!user && lastOwner !== null && lastOwner !== user.id
  const rolesChanged = !!session.user && !!user && session.user.roles.join(',') !== user.roles.join(',')
  if (session.user?.id !== user?.id || switched || rolesChanged) {
    resetSessionRequests()
    session.revision++
    window.dispatchEvent(new Event('private-state-clear'))
  }
  if (switched) window.dispatchEvent(new Event('account-changed'))
  if (user) lastOwner = user.id
  session.user = user
  session.expired = expired
  session.initialized = true
}
export async function refreshSession() {
  try { setUser(await api.me()); return session.user }
  catch (error) {
    if (error instanceof ApiError && error.status === 401) { setUser(null); return null }
    throw error
  }
}
window.addEventListener('session-expired', () => setUser(null, true))
export const hasRole = (role: string) => session.user?.roles.some(r => r === role || (role === "staff" && r === "admin")) || false
