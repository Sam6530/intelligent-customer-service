import { reactive } from 'vue'
import { z } from 'zod'
import { decode, demoMode } from './api/http'
import { session, hasRole } from './session'

const dots = z.record(z.string(), z.enum(['red','blue']))
const schema = z.object({ mine:dots, staff:dots, handling:z.array(z.string()), dispatch:z.array(z.string()) })
export const alerts = reactive<z.infer<typeof schema>>({ mine:{}, staff:{}, handling:[], dispatch:[] })
let version = 0
function clear() {
  version++
  Object.assign(alerts, { mine:{}, staff:{}, handling:[], dispatch:[] })
}
window.addEventListener('private-state-clear', clear)
export async function syncAlerts() {
  if (!session.user) return clear()
  if (demoMode) {
    alerts.handling = hasRole('staff') ? ['*'] : []
    alerts.dispatch = hasRole('admin') ? ['*'] : []
    return
  }
  const token = ++version
  try {
    const data = await decode(schema, '/tickets/alerts')
    if (version === token) Object.assign(alerts, data)
  } catch (e) {
    if (version === token) clear()
    throw e
  }
}
