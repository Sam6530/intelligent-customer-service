import type { z } from 'zod'

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public requestId?: string) { super(message) }
}
export const demoMode = import.meta.env.VITE_DEMO === 'true'
let csrf: string | undefined
let csrfPromise: Promise<string> | undefined
let generation = 0
const active = new Set<AbortController>()
export function resetSessionRequests() {
  generation++
  csrf = undefined
  csrfPromise = undefined
  for (const controller of active) controller.abort()
  active.clear()
}
async function transport(path: string, init: RequestInit): Promise<Response> {
  if (demoMode) return (await import('./mock')).mockFetch(path, init)
  return fetch(`/api${path}`, { ...init, credentials: 'same-origin' })
}
export async function readResponse(response: Response): Promise<unknown> {
  if (response.status === 204) return undefined
  let data: any
  try { data = await response.json() }
  catch { throw new ApiError(response.status, 'INVALID_JSON', '服务响应格式不正确，请稍后重试。') }
  if (!response.ok) {
    const error = data?.error
    throw new ApiError(response.status, error?.code || 'HTTP_ERROR', error?.message || '请求失败，请稍后重试。', error?.request_id)
  }
  return data
}
async function csrfToken(): Promise<string> {
  if (csrf) return csrf
  if (!csrfPromise) {
    const epoch = generation
    csrfPromise = (async () => {
      const data = await request('/auth/csrf') as { csrf_token?: string }
      if (epoch !== generation) throw new ApiError(0, 'SESSION_CHANGED', '登录状态已变化，请重试。')
      if (!data?.csrf_token || typeof data.csrf_token !== 'string') throw new ApiError(0, 'INVALID_RESPONSE', '未能取得安全校验信息。')
      csrf = data.csrf_token
      return csrf
    })().finally(() => { if (epoch === generation) csrfPromise = undefined })
  }
  return csrfPromise
}
export async function request(path: string, init: RequestInit = {}): Promise<unknown> {
  const epoch = generation
  const controller = new AbortController()
  active.add(controller)
  const timeoutValue = Number(import.meta.env.VITE_REQUEST_TIMEOUT_MS || 90000)
  const timer = setTimeout(() => controller.abort(), Number.isFinite(timeoutValue) && timeoutValue > 0 ? timeoutValue : 90000)
  try {
    const headers = new Headers(init.headers)
    if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
    if (init.method && !['GET', 'HEAD'].includes(init.method)) headers.set(import.meta.env.VITE_CSRF_HEADER || 'X-CSRF-Token', await csrfToken())
    if (epoch !== generation) throw new ApiError(0, 'SESSION_CHANGED', '登录状态已变化，请重试。')
    const result = await readResponse(await transport(path, { ...init, headers, signal: controller.signal }))
    if (epoch !== generation) throw new ApiError(0, 'SESSION_CHANGED', '登录状态已变化，请重试。')
    return result
  } catch (error) {
    // 旧账号的迟到错误同样不能使新账号退出。
    if (epoch !== generation) throw new ApiError(0, 'SESSION_CHANGED', '登录状态已变化，请重试。')
    if (error instanceof ApiError) {
      if (error.code === 'CSRF_INVALID') csrf = undefined
      if (error.status === 401 && path === '/auth/login' && error.code !== 'SESSION_INVALID') throw new ApiError(401, 'INVALID_CREDENTIALS', '账号或密码不正确')
      if (error.status === 401) window.dispatchEvent(new Event('session-expired'))
      throw error
    }
    if (epoch !== generation) throw new ApiError(0, 'SESSION_CHANGED', '登录状态已变化，请重试。')
    throw new ApiError(0, controller.signal.aborted ? 'TIMEOUT' : 'NETWORK', controller.signal.aborted ? '等待超时，操作可能已完成。请使用原请求重试或刷新确认。' : '无法连接服务，请检查网络或后端是否启动。')
  } finally { clearTimeout(timer); active.delete(controller) }
}
export async function decode<T extends z.ZodType>(schema: T, path: string, init?: RequestInit): Promise<z.infer<T>> {
  const parsed = schema.safeParse(await request(path, init))
  if (!parsed.success) throw new ApiError(0, 'INVALID_RESPONSE', '接口字段与约定不一致，请联系维护人员。')
  return parsed.data
}
export const json = (method: string, data?: unknown): RequestInit => ({ method, body: data === undefined ? undefined : JSON.stringify(data) })
export const newRequestId = () => globalThis.crypto?.randomUUID?.() || `web-${Date.now()}-${Math.random().toString(36).slice(2)}`
export function errorText(error: unknown) {
  if (error instanceof ApiError) {
    if (error.code === 'INVALID_CREDENTIALS') return '账号或密码不正确'
    if ([429,503,504].includes(error.status)) return ({429:'请求频繁',503:'服务暂不可用',504:'等待超时'} as Record<number,string>)[error.status] + '，请稍后重试。'
    if (error.status === 401) return '登录已失效，请重新登录。尚未提交的内容已保留。'
    if (error.status === 403) return '没有此操作权限，或安全校验已失效。请刷新身份后重试。'
    return `${error.message}${error.requestId ? `（请求：${error.requestId}）` : ''}`
  }
  return error instanceof Error ? error.message : '操作失败，请重试。'
}
