import { z } from 'zod'
import { decode, json } from './http'
import { userSchema, knowledgeSchema, conversationSchema, messageSchema, ticketSchema, pageSchema, okSchema, type Role } from './schema'

const id = encodeURIComponent
const page = (n: number, q = '') => `page=${n}&page_size=8&q=${encodeURIComponent(q)}`
export const api = {
  me: () => decode(userSchema, '/auth/me'),
  login: (username: string, password: string) => decode(userSchema, '/auth/login', json('POST', { username, password })),
  register: (username: string, password: string, display_name: string) => decode(okSchema, '/auth/register', json('POST', { username, password, display_name })),
  logout: () => decode(okSchema, '/auth/logout', json('POST')),
  knowledge: (n = 1, q = '', admin = false) => decode(pageSchema(knowledgeSchema), `${admin ? '/admin' : ''}/knowledge?${page(n, q)}`),
  knowledgeDetail: (key: string) => decode(knowledgeSchema, `/knowledge/${id(key)}`),
  saveKnowledge: (key: string | null, data: unknown) => decode(knowledgeSchema, `/admin/knowledge${key ? '/' + id(key) : ''}`, json(key ? 'PATCH' : 'POST', data)),
  knowledgeAction: (key: string, action: 'publish' | 'disable') => decode(knowledgeSchema, `/admin/knowledge/${id(key)}/${action}`, json('POST')),
  upload: (file: File) => { const form = new FormData(); form.append('file', file); return decode(knowledgeSchema, '/admin/knowledge/upload', { method: 'POST', body: form }) },
  conversations: (n = 1) => decode(pageSchema(conversationSchema), `/conversations?${page(n)}`),
  conversation: (key: string) => decode(conversationSchema, `/conversations/${id(key)}`),
  createConversation: () => decode(conversationSchema, '/conversations', json('POST', {})),
  ask: (key: string, question: string, request_id: string) => decode(messageSchema, `/conversations/${id(key)}/messages`, json('POST', { question, request_id })),
  feedback: (key: string, helpful: boolean, comment: string) => decode(okSchema, `/answers/${id(key)}/feedback`, json('POST', { helpful, comment })),
  tickets: (n = 1, staff = false) => decode(pageSchema(ticketSchema), `${staff ? '/staff' : ''}/tickets?${page(n)}`),
  ticket: (key: string, staff = false) => decode(ticketSchema, `${staff ? '/staff' : ''}/tickets/${id(key)}`),
  createTicket: (data: unknown) => decode(ticketSchema, '/tickets', json('POST', data)),
  ticketAction: (key: string, action: 'assign' | 'reply' | 'close', data: unknown = {}) => decode(ticketSchema, `/staff/tickets/${id(key)}/${action}`, json('POST', data)),
  users: (n = 1) => decode(pageSchema(userSchema), `/admin/users?${page(n)}`),
  roles: (key: string, roles: Role[]) => decode(userSchema, `/admin/users/${id(key)}/roles`, json('PATCH', { roles })),
}
export const labels: Record<string, string> = { student: '学生', staff: '工作人员', admin: '管理员', ANSWERED: '有据可查', NEED_CLARIFICATION: '请补充信息', NO_EVIDENCE: '依据不足', UNAVAILABLE: '服务暂不可用', DRAFT: '草稿', PUBLISHED: '已发布', DISABLED: '已停用', PENDING: '等待处理', PROCESSING: '处理中', READY: '索引就绪', FAILED: '处理失败', OPEN: '待处理', ASSIGNED: '已分派', REPLIED: '已回复', CLOSED: '已关闭', PUBLIC: '公开', AUTHENTICATED: '登录可见' }
export const timeText = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
