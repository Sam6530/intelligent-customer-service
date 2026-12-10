// @vitest-environment node
import { describe, it, expect, vi, afterEach } from 'vitest'
import { readResponse, ApiError, decode, request, resetSessionRequests, newRequestId } from '../src/api/http'
import { userSchema } from '../src/api/schema'
vi.stubGlobal('window', { dispatchEvent: vi.fn() })
afterEach(() => { vi.restoreAllMocks(); resetSessionRequests() })
describe('真实传输边界', () => {
  it('拒绝成功状态里的非法 JSON', async () => {
    await expect(readResponse(new Response('<html>proxy error</html>'))).rejects.toMatchObject({ code: 'INVALID_JSON' })
  })
  it('保留403与401的区别和请求标识', async () => {
    await expect(readResponse(Response.json({ error: { code: 'FORBIDDEN', message: '禁止访问', request_id: 'r1' } }, { status: 403 }))).rejects.toMatchObject({ status: 403, code: 'FORBIDDEN', requestId: 'r1' })
  })
  it('拒绝身份字段缺失和未知角色', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ id: '1', display_name: '同学', roles: ['superuser'] })))
    await expect(decode(userSchema, '/auth/me')).rejects.toBeInstanceOf(ApiError)
  })
  it('写操作先获取 CSRF，并发送 Cookie 与校验头', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ csrf_token: 'test-token' })).mockResolvedValueOnce(Response.json({ ok: true }))
    vi.stubGlobal('fetch', fetcher)
    await request('/tickets', { method: 'POST', body: JSON.stringify({ request_id: 'r1' }) })
    expect(fetcher.mock.calls[0]![0]).toBe('/api/auth/csrf')
    const init = fetcher.mock.calls[1]![1] as RequestInit
    expect(init.credentials).toBe('same-origin')
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('test-token')
  })
  it('身份更换后不接受旧请求结果', async () => {
    let resolve!: (value: Response) => void
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(r => { resolve = r })))
    const result = request('/conversations')
    resetSessionRequests(); resolve(Response.json({ items: [] }))
    await expect(result).rejects.toMatchObject({ code: 'SESSION_CHANGED' })
  })
  it('旧身份的迟到401不使新身份退出', async () => {
    const dispatch = vi.fn()
    vi.stubGlobal('window', { dispatchEvent: dispatch })
    let resolve!: (value: Response) => void
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(r => { resolve = r })))
    const result = request('/auth/me')
    resetSessionRequests()
    resolve(Response.json({ error: { code: 'UNAUTHENTICATED', message: '旧会话失效' } }, { status: 401 }))
    await expect(result).rejects.toMatchObject({ code: 'SESSION_CHANGED' })
    expect(dispatch).not.toHaveBeenCalled()
  })
  it('局域网非安全上下文没有crypto时仍能生成请求ID', () => {
    const original = globalThis.crypto
    vi.stubGlobal('crypto', undefined)
    expect(newRequestId()).toMatch(/^web-/)
    vi.stubGlobal('crypto', original)
  })
})
