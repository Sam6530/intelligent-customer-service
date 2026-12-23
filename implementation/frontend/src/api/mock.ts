// 仅由 VITE_DEMO=true 时加载。合成数据保存在内存，不连接模型或数据库。
import type { User, Knowledge as PublicKnowledge, AdminRow, Conversation, Ticket } from './schema'
const now = () => new Date().toISOString()
let counter = 0
const uid = () => `demo-${++counter}`
const users: User[] = [
  { id: 'demo-student', display_name: '林知远', roles: ['student'] },
  { id: 'demo-staff', display_name: '工作人员', roles: ['staff'] },
  { id: 'demo-admin', display_name: '管理员', roles: ['admin'] },
]
const accounts = new Map(users.map((u, i) => [['student', 'staff', 'admin'][i]!, { user: u, password: 'demo-only' }]))
let current: User | null = null
type Knowledge = PublicKnowledge & AdminRow
const knowledge: Knowledge[] = [
  { id: 'guide-card', title: '校园卡遗失与补办（演示）', content: '## 办理流程\n\n1. 在校园卡服务平台办理挂失。\n2. 携带有效证件前往校园卡服务窗口。\n3. 根据窗口提示完成补办。\n\n> 此内容为合成演示资料，不代表任何学校规定。', category:'GENERAL', summary:null,source_url:null,source_name: '合成校园办事指南 · 演示资料', version:1, current_version:1, publish_status: 'PUBLISHED', index_status: 'READY', visibility_scope: 'PUBLIC', updated_at: now() },
  { id: 'guide-library', title: '图书馆借阅与续借（演示）', content: '## 借阅与续借\n\n登录图书馆个人中心查看借阅记录，在到期前按页面提示申请续借。存在预约或超期时，请咨询图书馆服务台。\n\n> 此内容为合成演示资料，不代表任何学校规定。', category:'GENERAL', summary:null,source_url:null,source_name: '合成图书馆指南 · 演示资料', version:1, current_version:1, publish_status: 'PUBLISHED', index_status: 'READY', visibility_scope: 'PUBLIC', updated_at: now() },
]
type Owned<T> = T & { owner: string }
const conversations: Owned<Conversation>[] = []
const tickets: Owned<Ticket>[] = []
const cached = new Map<string, { body: string; result: unknown }>()
const feedback = new Map<string, unknown>()
function fail(status: number, code: string, message: string): never { throw { status, code, message } }
function auth() { if (!current) fail(401, 'UNAUTHENTICATED', '请先登录'); return current! }
function role(name: 'staff' | 'admin') { const u = auth(); if (!u.roles.includes(name)) fail(403, 'FORBIDDEN', '无权操作'); return u }
function visible(k:Knowledge) {
  if(k.publish_status !== 'PUBLISHED') return false
  if(k.visibility_scope === 'PUBLIC') return true
  if(!current) return false
  if(k.visibility_scope === 'ADMIN') return current.roles.includes('admin')
  if(k.visibility_scope === 'STAFF') return current.roles.some(r=>r==='staff'||r==='admin')
  return true
}
function own<T extends { owner: string }>(value: T | undefined, staff = false): T {
  const u = auth()
  if (!value || (!staff && value.owner !== u.id)) fail(404, 'NOT_FOUND', '记录不存在')
  return value!
}
function paged<T>(items: T[], url: URL) {
  const page = Math.max(1, Number(url.searchParams.get('page') || 1))
  const page_size = 8
  return { items: items.slice((page - 1) * page_size, page * page_size), total: items.length, page, page_size }
}
function once(key: string, body: any, fn: () => unknown) {
  const tag = `${auth().id}:${key}:${body.request_id}`
  const prev = cached.get(tag)
  if (prev) { if (prev.body !== JSON.stringify(body)) fail(409, 'REQUEST_CONFLICT', '请求内容已变更，请重新提交'); return prev.result }
  const result = fn()
  cached.set(tag, { body: JSON.stringify(body), result })
  return result
}
export async function mockFetch(path: string, init: RequestInit): Promise<Response> {
  await new Promise(resolve => setTimeout(resolve, 120))
  if (init.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  try {
    const url = new URL(path, 'https://demo.invalid')
    const p = url.pathname.split('/').filter(Boolean).map(decodeURIComponent)
    const method = init.method || 'GET'
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : {}
    const result = (() => {
      if (p[0] === 'auth') {
        if (p[1] === 'csrf') return { csrf_token: 'demo-csrf' }
        if (method === 'POST' && new Headers(init.headers).get('X-CSRF-Token') !== 'demo-csrf') fail(403, 'CSRF', '安全校验失败')
        if (p[1] === 'me') return auth()
        if (p[1] === 'logout') { current = null; return { ok: true } }
        if (p[1] === 'register') {
          if (accounts.has(body.username)) fail(409, 'ACCOUNT_EXISTS', '账号已存在')
          const user: User = { id: uid(), display_name: body.display_name, roles: ['student'] }
          users.push(user); accounts.set(body.username, { user, password: body.password }); return { ok: true }
        }
        if (p[1] === 'login') {
          const a = accounts.get(body.username)
          if (!a || a.password !== body.password) fail(401, 'INVALID_CREDENTIALS', '账号或密码不正确')
          current = a!.user; return current
        }
      }
      const admin = p[0] === 'admin'
      const staff = p[0] === 'staff'
      if (admin) role('admin')
      if (staff && !auth().roles.includes('admin')) role('staff')
      if (admin || staff) p.shift()
      if (p[0] === 'knowledge') {
        if (admin && method === 'POST' && p[1] === 'preview-url') return {title:'办事指南',source_name:'校园服务',source_url:body.url,content:'办事指南正文'}
        if (admin && method === 'POST' && p[1] === 'upload') {
          const form=init.body as FormData
          const file=form.get('file') as File
          const title=String(form.get('title') || ''), source_name=String(form.get('source_name') || '')
          if(!title || !source_name || !form.get('category')) fail(422,'INVALID_UPLOAD','缺少上传资料')
          const category=form.get('category') as Knowledge['category']
          const visibility_scope=form.get('visibility_scope') as Knowledge['visibility_scope']
          const item: Knowledge = { id: uid(), summary:null, source_url:form.get('source_url') as string|null,title,source_name,category,content:file.name, version:1, current_version:1, publish_status: 'DRAFT', index_status:'PENDING',visibility_scope, updated_at: now() }
          knowledge.unshift(item); return item
        }
        if (admin && method === 'POST' && p.length === 1) {
          const item: Knowledge = { summary:null, ...body, id: uid(), version:1, current_version:1, publish_status: 'DRAFT', index_status: 'PENDING', updated_at: now() }; knowledge.unshift(item); return item
        }
        const item = knowledge.find(k => k.id === p[1])
        if (p.length > 1) {
          if (!item || (!admin && !visible(item))) fail(404, 'NOT_FOUND', '资料不存在或不可见')
          if (admin && method === 'PATCH') Object.assign(item!, body, { version:item!.version+1,current_version:item!.version+1, index_status: 'READY', updated_at: now() })
          if (admin && method === 'POST') Object.assign(item!, p[2] === 'publish' ? {publish_status:'PUBLISHED',index_status:'READY'} : {publish_status:'DISABLED',index_status:'PENDING'})
          return item
        }
        const q = url.searchParams.get('q') || ''
        return paged(knowledge.filter(k => (admin || visible(k)) && (k.title + k.content).includes(q)), url)
      }
      if (p[0] === 'conversations') {
        const u = auth()
        if (p.length === 1) {
          if (method === 'GET') return paged(conversations.filter(c => c.owner === u.id), url)
          const c: Owned<Conversation> = { id: uid(), owner: u.id, title: '新的咨询', updated_at: now(), turns: [] }; conversations.unshift(c); return c
        }
        const c = own(conversations.find(c => c.id === p[1]))
        if (p[2] === 'messages') return once('question', body, () => {
          const question = String(body.question)
          const k = knowledge.find(k => visible(k) && k.index_status === 'READY' && (question.includes('校园卡') ? k.id === 'guide-card' : question.includes('图书') ? k.id === 'guide-library' : false))
          if(question.includes('超时')) fail(504,'AI_TIMEOUT','服务超时')
          const status = question.length < 5 ? 'NEED_CLARIFICATION' : k ? 'ANSWERED' : 'NO_EVIDENCE'
          const answer = { id: uid(), status, request_id: body.request_id, answer: status === 'ANSWERED' ? k!.content : status === 'NEED_CLARIFICATION' ? '请补充具体事项、遇到的问题或办理环节。' : '当前演示资料中没有足够依据。你可以补充信息，或提交工单。', citations: status === 'ANSWERED' ? [{ knowledge_id: k!.id, version: k!.version, chunk_id: `${k!.id}-1`, title: k!.title, source: k!.source_name, excerpt: k!.content.slice(0, 100), source_current_status:'ACTIVE', source_current_status_label:'来源当前有效' }] : [] }
          const message = { ...answer, question_id:uid(), answer_id:answer.id, question, question_created_at:now(), answer_created_at:now() }
          c.turns.push(message as Conversation['turns'][number]); c.title = question.slice(0, 28); c.updated_at = now(); return message
        })
        return c
      }
      if (p[0] === 'answers') {
        const u = auth()
        if (!conversations.some(c => c.owner === u.id && c.turns.some(m => m.answer_id === p[1]))) fail(404, 'NOT_FOUND', '回答不存在')
        const is_updated = feedback.has(p[1]!)
        feedback.set(p[1]!, body); return {id:p[1],answer_id:p[1],rating:body.rating,is_updated}
      }
      if (p[0] === 'tickets') {
        const u = auth()
        if(p[1]==='draft-summary'){
          const turn=own(conversations.find(c=>c.id===body.conversation_id)).turns.find(m=>m.answer_id===body.answer_id)
          if(!turn) fail(404,'NOT_FOUND','回答不存在')
          return {suggested_question:turn.question,suggested_title:turn.question.slice(0,100),suggested_category:'GENERAL',context_preview:[turn]}
        }
        if (p.length === 1) {
          if (method === 'GET') return paged(tickets.filter(t => staff || t.owner === u.id), url)
          return once('ticket', body, () => { const t: Owned<Ticket> = { id: uid(), owner: u.id, title: body.title, description: body.description || null, confirmed_question:body.confirmed_question, category:body.category, status: 'OPEN', assignee_id: null, created_at: now(), replies: [] }; tickets.unshift(t); return t })
        }
        const t = own(tickets.find(t => t.id === p[1]), staff)
        if (method === 'POST' && staff) {
          if (t.status === 'CLOSED') fail(409, 'TICKET_CLOSED', '工单已关闭')
          if ((p[2]==='reply' && t.status==='OPEN') || (p[2]==='close' && t.status!=='REPLIED')) fail(409,'INVALID_STATE_TRANSITION','操作顺序错误')
          if (p[2] === 'assign') { t.assignee_id = body.assignee_id || u.id; t.status = 'ASSIGNED' }
          if (p[2] === 'reply') { t.replies.push({ id: uid(), content: body.content, author_display_name: u.display_name, created_at: now() }); t.status = 'REPLIED' }
          if (p[2] === 'close') t.status = 'CLOSED'
        }
        return t
      }
      if (p[0] === 'users' && admin) {
        if (method === 'GET') return paged(users, url)
        const u = users.find(u => u.id === p[1])
        if (!u) fail(404, 'NOT_FOUND', '用户不存在')
        if(method!=='PUT') fail(405,'METHOD','请使用 PUT')
        u!.roles = body.roles; return undefined
      }
      fail(404, 'NOT_FOUND', '接口不存在')
    })()
    return result === undefined ? new Response(null,{status:204}) : Response.json(result)
  } catch (error: any) {
    return Response.json({ error: { code: error.code || 'DEMO_ERROR', message: error.message || '演示处理失败', request_id: 'demo-error' } }, { status: error.status || 500 })
  }
}
